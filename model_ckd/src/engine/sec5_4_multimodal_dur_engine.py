import os
import re
import json
import pandas as pd
from typing import List, Dict, Any

# 5.3 통합 추론 엔진 연동 (수정 없이 그대로 호출)
from model_ckd.src.model.predictor import FitifKidneyPredictor


class MultimodalOCRNormalizer:
    """[FIT-IF 5.4 - Part A] 리브레2 CGM · 식단 영양표 · 건기식 뒷면 전체 라벨 · 검진표 OCR 정규화 파서"""

    @staticmethod
    def parse_lab_ocr(ocr_text: str) -> Dict[str, Any]:
        patterns = {
            "egfr": r"(?:eGFR|사구체여과율)[^\d]{0,10}(\d+(?:\.\d+)?)",
            "creatinine": r"(?:Creatinine|크레아티닌|Cr)[^\d]{0,10}(\d+(?:\.\d+)?)",
            "hba1c": r"(?:HbA1c|당화혈색소)[^\d\n]{0,10}?(?<!HbA)(\d+(?:\.\d+)?)",
            "uacr": r"(?:uACR|알부민뇨|ACR)[^\d]{0,10}(\d+(?:\.\d+)?)",
            "potassium_serum": r"(?:혈청\s*칼륨|Potassium|K\+)[^\d]{0,10}(\d+(?:\.\d+)?)",
        }
        parsed = {}
        for key, pat in patterns.items():
            m = re.search(pat, ocr_text, re.IGNORECASE)
            parsed[key] = float(m.group(1)) if m else None
        return parsed

    @staticmethod
    def parse_libre2_cgm_summary(ocr_text: str) -> Dict[str, Any]:
        patterns = {
            "avg_glucose_mgdl": r"(?:평균\s*혈당|Average\s*Glucose)[^\d]{0,10}(\d+(?:\.\d+)?)",
            "cv_pct": r"(?:변동성|CV|변이계수)[^\d]{0,10}(\d+(?:\.\d+)?)",
            "tir_pct": r"(?:목표\s*범위\s*내|TIR)[^\d]{0,10}(\d+(?:\.\d+)?)",
            "tar_pct": r"(?:목표\s*범위\s*초과|TAR|고혈당)[^\d]{0,10}(\d+(?:\.\d+)?)",
            "tbr_pct": r"(?:목표\s*범위\s*미만|TBR|저혈당)[^\d]{0,10}(\d+(?:\.\d+)?)",
        }
        parsed = {}
        for key, pat in patterns.items():
            m = re.search(pat, ocr_text, re.IGNORECASE)
            parsed[key] = float(m.group(1)) if m else None
        return parsed

    @staticmethod
    def parse_nutrition_label_ocr(ocr_text: str) -> Dict[str, float]:
        """일반 식단 영양표 및 건기식 뒷면 '영양·기능 정보' 함량(mg/g) 공통 추출"""
        patterns = {
            "kcal": r"(?:열량|칼로리|kcal)[^\d\n]{0,10}(\d+(?:\.\d+)?)",
            "sodium_mg": r"(?:나트륨|Sodium)[^\d\n]{0,10}(\d+(?:\.\d+)?)",
            "potassium_mg": r"(?:칼륨|Potassium)[^\d\n]{0,10}(\d+(?:\.\d+)?)",
            "phosphorus_mg": r"(?:인|Phosphorus)[^\d\n]{0,10}(\d+(?:\.\d+)?)",
            "protein_g": r"(?:단백질|Protein)[^\d\n]{0,10}(\d+(?:\.\d+)?)",
            "carb_g": r"(?:탄수화물|Carbohydrate)[^\d\n]{0,10}(\d+(?:\.\d+)?)",
            "sugar_g": r"(?:당류|Sugars?)[^\d\n]{0,10}(\d+(?:\.\d+)?)",
        }
        parsed = {}
        for key, pat in patterns.items():
            m = re.search(pat, ocr_text, re.IGNORECASE)
            parsed[key] = float(m.group(1)) if m else 0.0
        return parsed

    @staticmethod
    def parse_full_supplement_back_label(ocr_text: str) -> Dict[str, Any]:
        """건기식 뒷면 전체 OCR 텍스트에서 ① 영양/전해질 실제 함량 + ② 전체 원재료 토큰 동시 추출"""
        quantified_nutrients = MultimodalOCRNormalizer.parse_nutrition_label_ocr(ocr_text)
        # 괄호, 쉼표, 줄바꿈, 콜론 등으로 구분된 모든 배합 원재료 토큰 분리
        raw_tokens = re.split(r"[\n,;/:\[\]\(\)]+", ocr_text)
        ingredient_tokens = [t.strip() for t in raw_tokens if len(t.strip()) >= 2]
        return {
            "quantified_nutrients": quantified_nutrients,
            "ingredient_tokens": ingredient_tokens,
        }

    @staticmethod
    def parse_prescription_ocr(ocr_text: str) -> List[str]:
        return [t.strip() for t in re.split(r"[\n,;/]+", ocr_text) if len(t.strip()) >= 2]


class EGFRCompositeDUREngine:
    """[FIT-IF 5.4 - Part B] 식약처·심평원 DUR DB + 건기식 뒷면 원재료/함량 + eGFR 연동형 복합 룰 엔진"""

    RENAL_DRUG_RULES = [
        {
            "keywords": ["메트포르민", "metformin", "다이아벡스", "글루코파지", "자누메트", "트라젠타듀오"],
            "ingredient": "Metformin (메트포르민)",
            "contraindicated_egfr": 30.0,
            "caution_egfr": 45.0,
            "mechanism": "신장 배설 저하 시 젖산산증(Lactic Acidosis) 치명적 위험",
            "action_contra": "즉시 투약 보류 및 주치의 대체 혈당강하제 처방 상담 필수",
            "action_caution": "1일 최대 용량 1,000mg 이하 감량 권고 및 3개월 주기 eGFR 추적",
        },
        {
            "keywords": ["이부프로펜", "ibuprofen", "나프록센", "naproxen", "세레콕시브", "celecoxib", "록소프로펜", "덱시부프로펜", "아세클로페낙", "메록시캄", "nsaid"],
            "ingredient": "NSAIDs (비스테로이드성 소염진통제)",
            "contraindicated_egfr": 30.0,
            "caution_egfr": 60.0,
            "mechanism": "프로스타글란딘 합성 억제로 수입세동맥 수축 -> 급성 신손상(AKI) 유발",
            "action_contra": "복용 절대 금기 (신기능 급락 직접 유발)",
            "action_caution": "장기·연속 복용 자제 및 아세트아미노펜 등 대체 진통제 상의",
        },
        {
            "keywords": ["엠파글리플로진", "empagliflozin", "자디앙", "다파글리플로진", "dapagliflozin", "포시가", "sglt2"],
            "ingredient": "SGLT2 Inhibitor (SGLT2 억제제)",
            "contraindicated_egfr": 20.0,
            "caution_egfr": 45.0,
            "mechanism": "사구체 내압 감소(신보호 효과) — 초기 8~25% 일시적 eGFR Dip 정상 반응 동반 가능",
            "action_contra": "투석 전 중증 신부전(eGFR < 20) 신규 개시 제한 확인",
            "action_caution": "초기 수치 소폭 하락은 신장 보호 기전일 수 있으므로 임의 중단 금지(5.2 Safety Gate 연동)",
        },
        {
            "keywords": ["텔미사르탄", "telmisartan", "로사르탄", "losartan", "발사르탄", "valsartan", "라미프릴", "페린도프릴", "arb", "acei"],
            "ingredient": "RAAS Blockade (ARB / ACEi 혈압약)",
            "contraindicated_egfr": 15.0,
            "caution_egfr": 45.0,
            "mechanism": "수출세동맥 확장으로 단백뇨 감소 및 신보호 효과, 단 고칼륨혈증 모니터링 필요",
            "action_contra": "중증 고칼륨혈증(K+ > 5.5) 또는 크레아티닌 30% 이상 급등 시 감량/중단 평가",
            "action_caution": "고칼륨 식단·칼륨 보충제 병용 엄격 제한 필요",
        },
        {
            "keywords": ["알로푸리놀", "allopurinol", "파모티딘", "famotidine", "가바펜틴", "gabapentin", "프레가발린", "pregabalin"],
            "ingredient": "Renally Cleared Drugs (신배설 의존 약물군)",
            "contraindicated_egfr": 15.0,
            "caution_egfr": 50.0,
            "mechanism": "신장 여과율 저하 시 혈중 약물 농도 축적(f4_drug_pk_load 상승) 및 중추·피부 독성",
            "action_contra": "신기능 기반 표준 감량 프로토콜 필수 적용",
            "action_caution": "용량 25~50% 감량 필요 여부 약사/주치의 확인 권고",
        },
    ]

    SUPPLEMENT_RULES = [
        {
            "keywords": ["칼륨", "염화칼륨", "제이인산칼슘", "potassium", "바나나농축", "노니", "noni", "모링가", "코코넛워터", "다시마", "미역귀"],
            "category": "고칼륨(Hyperkalemia) 유발 원재료",
            "cutoff_egfr": 60.0,
            "risk": "eGFR 60 미만에서 칼륨 배설 장애로 부정맥·심정지 위험",
        },
        {
            "keywords": ["녹차추출물", "카테킨", "가르시니아", "밀크씨슬", "홍삼농축", "헛개나무", "상황버섯", "영지버섯", "한약"],
            "category": "고농축 식물성 추출물 (간·신장 대사 과부하)",
            "cutoff_egfr": 60.0,
            "risk": "복합 폴리페놀·미량원소 농축액의 세뇨관 부담 및 처방약(CYP450/OCT2) 상호작용",
        },
        {
            "keywords": ["크레아틴", "creatine", "단백질보충제", "유청단백", "분리유청", "whey", "bcaa", "아르기닌", "arginine"],
            "category": "고단백·질소노폐물(BUN/Cr) 가중 보충제",
            "cutoff_egfr": 60.0,
            "risk": "사구체 과여과(Hyperfiltration) 악화 및 혈청 크레아티닌 위양성 상승",
        },
        {
            "keywords": ["인산", "제이인산칼슘", "제삼인산칼슘", "레시틴", "스피루리나", "클로렐라", "맥주효모"],
            "category": "고인(Hyperphosphatemia) 함유 원재료",
            "cutoff_egfr": 45.0,
            "risk": "혈관 석회화 및 이차성 부갑상선기능항진증 촉진",
        },
    ]

    def __init__(self, dur_dir="data/raw/dur_korea", food_dir="data/raw/food_kr"):
        self.dur_dir = dur_dir
        self.food_dir = food_dir
        self.dur_contra_pairs = self._load_dur_contra_db()
        self.supp_db_df = self._load_supplement_db()

    def _load_dur_contra_db(self) -> pd.DataFrame:
        path = os.path.join(self.dur_dir, "한국의약품안전관리원_병용금기약물_20260731.csv")
        if not os.path.exists(path):
            return pd.DataFrame()
        for enc in ["cp949", "utf-8-sig", "euc-kr"]:
            try:
                return pd.read_csv(path, encoding=enc, low_memory=False)
            except Exception:
                continue
        return pd.DataFrame()

    def _load_supplement_db(self) -> pd.DataFrame:
        path = os.path.join(self.food_dir, "I0030건강기능식품 품목제조 신고사항 현황.csv")
        if not os.path.exists(path):
            return pd.DataFrame()
        for enc in ["utf-8-sig", "cp949", "euc-kr"]:
            try:
                return pd.read_csv(path, encoding=enc, low_memory=False)
            except Exception:
                continue
        return pd.DataFrame()

    def check_official_dur_pair_conflicts(self, tokens: List[str]) -> List[Dict[str, str]]:
        if self.dur_contra_pairs.empty or len(tokens) < 2:
            return []
        cols = self.dur_contra_pairs.columns.tolist()
        name_cols = [c for c in cols if any(k in c for k in ["성분", "제품", "명"])][:4]
        if len(name_cols) < 2:
            return []

        alerts = []
        clean_tokens = [t.strip() for t in tokens if len(t.strip()) >= 2]
        for i in range(len(clean_tokens)):
            for j in range(i + 1, len(clean_tokens)):
                t1, t2 = clean_tokens[i], clean_tokens[j]
                sub = self.dur_contra_pairs[
                    self.dur_contra_pairs[name_cols[0]].astype(str).str.contains(re.escape(t1), na=False)
                    & self.dur_contra_pairs[name_cols[1]].astype(str).str.contains(re.escape(t2), na=False)
                ]
                if not sub.empty:
                    reason = str(sub.iloc[0].get(cols[-1], "식약처 고시 병용금기 조합"))
                    alerts.append({
                        "pair": f"{t1} + {t2}",
                        "source": "한국의약품안전관리원_병용금기약물_20260731.csv",
                        "detail": reason[:120],
                    })
        return alerts

    def evaluate(
        self,
        effective_egfr: float,
        decision_tier: str,
        weight_kg: float,
        drug_tokens: List[str],
        supplement_parsed: Dict[str, Any],
        meal_nutrition: Dict[str, float],
    ) -> Dict[str, Any]:
        supp_tokens = supplement_parsed.get("ingredient_tokens", [])
        supp_nutrients = supplement_parsed.get("quantified_nutrients", {})
        all_tokens = drug_tokens + supp_tokens
        joined_text = " ".join(all_tokens).lower()

        drug_alerts = []
        supp_alerts = []

        # 1) eGFR 기반 약물 신독성/용량 룰 평가
        for rule in self.RENAL_DRUG_RULES:
            if any(kw.lower() in joined_text for kw in rule["keywords"]):
                if effective_egfr < rule["contraindicated_egfr"]:
                    drug_alerts.append({
                        "severity": "CONTRAINDICATED (금기)",
                        "ingredient": rule["ingredient"],
                        "threshold_egfr": f"< {rule['contraindicated_egfr']}",
                        "current_effective_egfr": effective_egfr,
                        "mechanism": rule["mechanism"],
                        "action": rule["action_contra"],
                    })
                elif effective_egfr < rule["caution_egfr"] or decision_tier in ["Caution", "Hold"]:
                    drug_alerts.append({
                        "severity": "CAUTION (감량/주의)",
                        "ingredient": rule["ingredient"],
                        "threshold_egfr": f"< {rule['caution_egfr']}",
                        "current_effective_egfr": effective_egfr,
                        "mechanism": rule["mechanism"],
                        "action": rule["action_caution"],
                    })

        # 2) 공식 심평원/안전관리원 병용금기 DB 매칭
        official_dur_alerts = self.check_official_dur_pair_conflicts(all_tokens)

        # 3) 건기식 뒷면 원재료 전수 스캔 기반 차단 경보
        for srule in self.SUPPLEMENT_RULES:
            matched_kws = [kw for kw in srule["keywords"] if kw.strip().lower() in joined_text]
            if matched_kws and (effective_egfr < srule["cutoff_egfr"] or decision_tier in ["Caution", "Hold"]):
                db_hits = 0
                if not self.supp_db_df.empty:
                    target_col = self.supp_db_df.columns[0]
                    for c in self.supp_db_df.columns:
                        if "품목명" in c or "제품" in c or "원재료" in c:
                            target_col = c
                            break
                    db_hits = int(
                        self.supp_db_df[target_col]
                        .astype(str)
                        .str.contains(re.escape(matched_kws[0].strip()), na=False)
                        .sum()
                    )
                supp_alerts.append({
                    "severity": "BLOCK (섭취 중단 권고)",
                    "matched_keywords": matched_kws,
                    "category": srule["category"],
                    "risk": srule["risk"],
                    "food_kr_matched_products": db_hits,
                })

        # 4) 식단 섭취량 + 건기식 뒷면 영양성분 함량 합산 후 당일 잔여 영양 예산(Budget) 차감
        if effective_egfr < 30 or decision_tier == "Hold":
            daily_limits = {
                "sodium_mg": 1500.0,
                "potassium_mg": 1500.0,
                "phosphorus_mg": 700.0,
                "protein_g": round(weight_kg * 0.6, 1),
            }
        elif effective_egfr < 60 or decision_tier == "Caution":
            daily_limits = {
                "sodium_mg": 2000.0,
                "potassium_mg": 2000.0,
                "phosphorus_mg": 800.0,
                "protein_g": round(weight_kg * 0.8, 1),
            }
        else:
            daily_limits = {
                "sodium_mg": 2300.0,
                "potassium_mg": 3000.0,
                "phosphorus_mg": 1000.0,
                "protein_g": round(weight_kg * 1.0, 1),
            }

        total_consumed = {}
        remaining_budget = {}
        over_limit_flags = []
        for nut, limit_val in daily_limits.items():
            meal_val = float(meal_nutrition.get(nut, 0.0))
            supp_val = float(supp_nutrients.get(nut, 0.0))
            used = round(meal_val + supp_val, 1)
            total_consumed[nut] = used
            rem = round(limit_val - used, 1)
            remaining_budget[nut] = max(rem, 0.0)
            if rem < 0:
                over_limit_flags.append(f"{nut} ({abs(rem)} 초과)")

        return {
            "db_status": {
                "dur_contra_rows_loaded": int(len(self.dur_contra_pairs)),
                "food_kr_supplement_rows_loaded": int(len(self.supp_db_df)),
            },
            "effective_egfr_used": effective_egfr,
            "decision_tier": decision_tier,
            "drug_renal_alerts": drug_alerts,
            "official_dur_pair_alerts": official_dur_alerts,
            "supplement_block_alerts": supp_alerts,
            "supplement_quantified_intake": {k: v for k, v in supp_nutrients.items() if v > 0},
            "daily_nutrition_limits": daily_limits,
            "consumed_breakdown": {
                "meal_only": {k: meal_nutrition.get(k, 0.0) for k in daily_limits},
                "supplement_only": {k: supp_nutrients.get(k, 0.0) for k in daily_limits},
                "total_consumed": total_consumed,
            },
            "remaining_nutrition_budget_for_milp": remaining_budget,
            "over_limit_warnings": over_limit_flags,
        }


def run_demo_validation():
    print("=" * 80)
    print(" [FIT-IF 5.4 v2] 건기식 뒷면 전체 라벨(원재료+함량) 반영 복합 DUR 룰 엔진 검증")
    print("=" * 80)

    predictor = FitifKidneyPredictor("data/processed/models_5_3/patchtst_deploy_bundle.pt")
    patient_state = {
        "baseline_egfr": 46.0, "delta_t_days": 90.0,
        "f1_glycemic_cv": 39.2, "f2_glycemic_iauc": 152.0, "f3_tir_out_rate": 0.36,
        "f4_drug_pk_load": 0.55, "f5_oct2_nsaid_score": 0.65, "f6_sodium_excess": 1.45,
        "f7_potassium_load": 0.80, "f8_protein_phos_load": 0.90, "f9_hemodynamic_load": 0.60,
        "total_renal_burden_index": 1.68,
    }
    pred_res = predictor.predict_patient(patient_state)
    eff_egfr = pred_res["predicted_next_egfr"]
    tier = pred_res["decision_tier"]
    print(f"[1단계: 5.3 추론 연동] 기저 eGFR: {pred_res['baseline_egfr']} -> 유효 예측 eGFR: {eff_egfr} | 판정 등급: {tier}")

    ocr_parser = MultimodalOCRNormalizer()
    lab_ocr = "검진결과: 사구체여과율(eGFR) 46.0 mL/min, 크레아티닌 1.48 mg/dL, 당화혈색소(HbA1c) 7.4%"
    meal_ocr = "점심 식단 영양표: 열량 680 kcal, 나트륨 1150 mg, 칼륨 820 mg, 인 390 mg, 단백질 32 g, 탄수화물 78 g"
    drug_ocr = "처방약: 메트포르민 1000mg, 텔미사르탄 40mg, 이부프로펜 400mg"

    # 실제 건기식 뒷면 전체 OCR 시뮬레이션 (배합비 미공개 원재료 나열 + 영양기능정보 수치 혼재)
    supp_back_label_ocr = """
    [영양·기능 정보] 1일 섭취량당 열량 45 kcal, 탄수화물 4 g, 당류 1 g, 단백질 3.5 g, 나트륨 45 mg, 칼륨 180 mg, 인 65 mg, 카테킨 300 mg
    [원재료명 및 함량] 녹차추출물분말(인도산), 분리유청단백분말(미국산), 염화칼륨, 제이인산칼슘, 결정셀룰로스, 이산화규소, 스테아린산마그네슘
    """

    parsed_lab = ocr_parser.parse_lab_ocr(lab_ocr)
    parsed_meal = ocr_parser.parse_nutrition_label_ocr(meal_ocr)
    parsed_drugs = ocr_parser.parse_prescription_ocr(drug_ocr)
    parsed_supp = ocr_parser.parse_full_supplement_back_label(supp_back_label_ocr)

    print(f"\n[2단계: 멀티모달 OCR 정규화 결과]")
    print(f"  - 검진표 파싱: {parsed_lab}")
    print(f"  - 건기식 뒷면에서 추출한 영양/전해질 함량: { {k: v for k, v in parsed_supp['quantified_nutrients'].items() if v > 0} }")
    print(f"  - 건기식 뒷면 원재료 전체 토큰({len(parsed_supp['ingredient_tokens'])}개): {parsed_supp['ingredient_tokens']}")

    dur_engine = EGFRCompositeDUREngine()
    dur_result = dur_engine.evaluate(
        effective_egfr=eff_egfr,
        decision_tier=tier,
        weight_kg=68.0,
        drug_tokens=parsed_drugs,
        supplement_parsed=parsed_supp,
        meal_nutrition=parsed_meal,
    )

    print(f"\n[3단계: 건기식 원재료 + 함량까지 반영된 최종 DUR & 5.5 잔여 예산]")
    print(f"  - 건기식 원재료 차단 경보 ({len(dur_result['supplement_block_alerts'])}건):")
    for s in dur_result["supplement_block_alerts"]:
        print(f"      * [{s['severity']}] 적발원재료={s['matched_keywords']} -> {s['category']}")
    print(f"  - 섭취량 합산 내역 (식단 + 건기식 뒷면 함량):")
    print(f"      * 식단만: {dur_result['consumed_breakdown']['meal_only']}")
    print(f"      * 건기식 추가분: {dur_result['consumed_breakdown']['supplement_only']}")
    print(f"      * 총 섭취량: {dur_result['consumed_breakdown']['total_consumed']}")
    print(f"  - 5.5 식단 최적화용 최종 잔여 예산: {dur_result['remaining_nutrition_budget_for_milp']}")

    out_path = "data/processed/engine_5_4/sec5_4_dur_validation_sample.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(dur_result, f, ensure_ascii=False, indent=2)
    print(f"\n[완료] 업그레이드된 5.4 검증 결과 저장 완료: {out_path}")


if __name__ == "__main__":
    run_demo_validation()