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
        self.dur_pair_index = self._build_dur_index()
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

    def _build_dur_index(self) -> pd.DataFrame:
        df = self.dur_contra_pairs
        if df.empty:
            return pd.DataFrame()
        required = {"성분명A", "제품명A", "성분명B", "제품명B"}
        if not required.issubset(df.columns):
            return pd.DataFrame()
        reason_col = "금기사유" if "금기사유" in df.columns else df.columns[-1]
        work = df[["성분명A", "제품명A", "성분명B", "제품명B", reason_col]].fillna("").astype(str)
        grouped = work.groupby(["성분명A", "성분명B"], as_index=False).agg({
            "제품명A": lambda s: " | ".join(dict.fromkeys(s)),
            "제품명B": lambda s: " | ".join(dict.fromkeys(s)),
            reason_col: "first",
        })
        grouped["side_a"] = (grouped["성분명A"] + " " + grouped["제품명A"]).str.lower()
        grouped["side_b"] = (grouped["성분명B"] + " " + grouped["제품명B"]).str.lower()
        grouped["reason"] = grouped[reason_col].astype(str)
        return grouped[["성분명A", "성분명B", "side_a", "side_b", "reason"]]

    @staticmethod
    def _normalize_drug_token(tok: str) -> str:
        cleaned = re.sub(
            r"\b\d+(?:\.\d+)?\s*(?:mg|mcg|g|ml|iu|정|캡슐|밀리그램|그램|%)\b",
            "",
            tok,
            flags=re.IGNORECASE,
        )
        return re.sub(r"\s+", " ", cleaned).strip()

    def check_official_dur_pair_conflicts(self, tokens: List[str]) -> List[Dict[str, str]]:
        idx_df = getattr(self, "dur_pair_index", pd.DataFrame())
        if idx_df.empty or len(tokens) < 2:
            return []

        alerts = []
        seen_pairs = set()
        clean_tokens = []
        for t in tokens:
            norm = self._normalize_drug_token(t)
            if len(norm) >= 2:
                clean_tokens.append(norm)

        sa = idx_df["side_a"]
        sb = idx_df["side_b"]
        for i in range(len(clean_tokens)):
            for j in range(i + 1, len(clean_tokens)):
                t1, t2 = clean_tokens[i], clean_tokens[j]
                key = tuple(sorted([t1.lower(), t2.lower()]))
                if key in seen_pairs:
                    continue
                p1, p2 = re.escape(t1.lower()), re.escape(t2.lower())
                sub = idx_df[
                    (sa.str.contains(p1, na=False) & sb.str.contains(p2, na=False))
                    | (sa.str.contains(p2, na=False) & sb.str.contains(p1, na=False))
                ]
                if not sub.empty:
                    seen_pairs.add(key)
                    row = sub.iloc[0]
                    reason = str(row["reason"]).strip() or "식약처 고시 병용금기 조합"
                    alerts.append({
                        "pair": f"{t1} + {t2}",
                        "source": "한국의약품안전관리원_병용금기약물_20260731.csv",
                        "detail": reason[:180],
                    })
        return alerts
    def check_renal_combo_conflicts(self, all_tokens: List[str], effective_egfr: float) -> List[Dict[str, Any]]:
        joined = " ".join(all_tokens).lower()
        raas_kws = [
            "텔미사르탄", "telmisartan", "로사르탄", "losartan", "발사르탄", "valsartan",
            "올메사르탄", "olmesartan", "칸데사르탄", "candesartan", "이르베사르탄", "irbesartan",
            "라미프릴", "ramipril", "페린도프릴", "perindopril", "에날라프릴", "enalapril",
            "리시노프릴", "lisinopril", "arb", "acei",
        ]
        diuretic_kws = [
            "푸로세미드", "furosemide", "라식스", "토라세미드", "torasemide",
            "히드로클로로티아지드", "hydrochlorothiazide", "hctz", "인다파미드", "indapamide",
            "클로르탈리돈", "chlorthalidone", "스피로노락톤", "spironolactone", "알닥톤",
            "아밀로라이드", "amiloride", "이뇨제", "diuretic",
        ]
        k_sparing_kws = [
            "스피로노락톤", "spironolactone", "알닥톤", "아밀로라이드", "amiloride",
            "에플레레논", "eplerenone", "염화칼륨", "케이콘틴",
        ]
        nsaid_kws = [
            "이부프로펜", "ibuprofen", "나프록센", "naproxen", "세레콕시브", "celecoxib",
            "록소프로펜", "loxoprofen", "덱시부프로펜", "dexibuprofen", "아세클로페낙", "aceclofenac",
            "디클로페낙", "diclofenac", "메록시캄", "멜록시캄", "meloxicam", "케토프로펜", "ketoprofen",
            "nsaid", "소염진통",
        ]

        has_raas = any(k in joined for k in raas_kws)
        has_diuretic = any(k in joined for k in diuretic_kws)
        has_k_sparing = any(k in joined for k in k_sparing_kws)
        has_nsaid = any(k in joined for k in nsaid_kws)

        combo_alerts: List[Dict[str, Any]] = []
        if has_raas and has_diuretic and has_nsaid:
            combo_alerts.append({
                "severity": "CONTRAINDICATED (3제 병용 고위험)",
                "ingredient": "3제 병용 고위험 (혈압약 + 이뇨제 + 소염진통제)",
                "threshold_egfr": "전체 구간(Triple Whammy)",
                "current_effective_egfr": effective_egfr,
                "mechanism": "혈압약(ARB/ACEi) + 이뇨제 + 소염진통제 3제 병용은 사구체 여과압을 급격히 떨어뜨려 급성 신손상(AKI) 위험을 크게 높입니다.",
                "action": "소염진통제(이부프로펜 등) 복용을 즉시 중단하고, 통증 시 아세트아미노펜 등 대체약을 의사·약사와 상의하세요.",
            })
        elif has_raas and has_nsaid:
            combo_alerts.append({
                "severity": "CAUTION (2제 병용 주의)",
                "ingredient": "2제 병용 주의 (혈압약 + 소염진통제)",
                "threshold_egfr": "전체 구간",
                "current_effective_egfr": effective_egfr,
                "mechanism": "ARB/ACEi 혈압약과 소염진통제를 함께 복용하면 혈압 조절 효과가 떨어지고 콩팥 혈류가 줄어 신기능 저하 위험이 커집니다.",
                "action": "소염진통제 연속 복용을 피하고 대체 진통제를 약사·의사와 상의하세요.",
            })

        if has_raas and has_k_sparing:
            combo_alerts.append({
                "severity": "CONTRAINDICATED (고칼륨 병용 위험)" if effective_egfr < 60 else "CAUTION (고칼륨 병용 주의)",
                "ingredient": "고칼륨 병용 주의 (혈압약 + 칼륨보존 이뇨제/칼륨제)",
                "threshold_egfr": "< 60 고위험",
                "current_effective_egfr": effective_egfr,
                "mechanism": "ARB/ACEi 혈압약과 칼륨보존 이뇨제(스피로노락톤 등)·칼륨제 병용 시 혈청 칼륨이 급상승해 부정맥 위험이 커집니다.",
                "action": "병용 여부를 주치의와 즉시 확인하고 혈청 칼륨(K+) 검사를 받으세요.",
            })
        return combo_alerts

    def check_drug_supplement_interactions(
        self, drug_tokens: List[str], supp_tokens: List[str], effective_egfr: float
    ) -> List[Dict[str, Any]]:
        if not drug_tokens or not supp_tokens:
            return []
        d_text = " ".join(drug_tokens).lower()
        s_text = " ".join(supp_tokens).lower()

        rules = [
            {
                "drug_kws": [
                    "아스피린", "aspirin", "아스트릭스", "클로피도그렐", "clopidogrel", "플라빅스",
                    "와파린", "warfarin", "쿠마딘", "리바록사반", "자렐토", "아픽사반", "엘리퀴스",
                    "에독사반", "릭시아나", "다비가트란", "실로스타졸", "프레탈", "항혈전", "항응고",
                ],
                "supp_kws": [
                    "오메가3", "오메가-3", "오메가 3", "omega3", "omega-3", "epa", "dha", "크릴오일",
                    "은행잎", "징코", "ginkgo", "홍삼", "인삼", "비타민e", "비타민 e", "마늘추출",
                ],
                "severity": "CONTRAINDICATED (약·건기식 출혈 위험)" if any(k in d_text for k in ["와파린", "warfarin", "리바록사반", "아픽사반", "에독사반"]) else "CAUTION (약·건기식 병용 주의)",
                "title": "약·건기식 병용 주의 (항혈전제 + 오메가3·홍삼·은행잎 등)",
                "mechanism": "항혈전제·항응고제와 오메가3·홍삼·은행잎 등을 함께 복용하면 혈소판 응집 억제가 겹쳐 멍·잇몸출혈·위장관 출혈 위험이 커질 수 있습니다.",
                "action": "처방약은 임의로 중단하지 마시고, 해당 건기식 병용 여부와 수술·치과 시술 전 중단 필요성을 의사·약사와 상의하세요.",
            },
            {
                "drug_kws": ["와파린", "warfarin", "쿠마딘"],
                "supp_kws": ["비타민k", "비타민 k", "vitamin k", "클로렐라", "스피루리나", "녹즙", "청국장"],
                "severity": "CONTRAINDICATED (약·건기식 병용 금기)",
                "title": "약·건기식 병용 금기 (와파린 + 비타민K·클로렐라 등)",
                "mechanism": "비타민K 함유 건기식·클로렐라·스피루리나는 와파린의 항응고 작용을 상쇄시켜 혈전(피떡) 위험을 높입니다.",
                "action": "해당 건기식 섭취를 피하고, 이미 복용 중이라면 혈액응고(INR) 수치를 주치의와 확인하세요.",
            },
            {
                "drug_kws": [
                    "아토르바스타틴", "atorvastatin", "리피토", "로수바스타틴", "rosuvastatin", "크레스토",
                    "심바스타틴", "simvastatin", "피타바스타틴", "리바로", "프라바스타틴", "스타틴", "statin",
                ],
                "supp_kws": ["홍국", "모나콜린", "monacolin", "자몽", "grapefruit"],
                "severity": "CONTRAINDICATED (약·건기식 병용 금기)",
                "title": "약·건기식 병용 금기 (고지혈증 스타틴 + 홍국·자몽)",
                "mechanism": "홍국(모나콜린K)은 스타틴과 유사한 성분으로 약효가 중복되어 근육통·횡문근융해증·간수치 상승 위험이 커집니다.",
                "action": "홍국·자몽 함유 건기식 복용을 중단하고 주치의·약사와 상의하세요.",
            },
            {
                "drug_kws": [
                    "로사르탄", "losartan", "텔미사르탄", "telmisartan", "발사르탄", "valsartan",
                    "올메사르탄", "칸데사르탄", "라미프릴", "페린도프릴", "에날라프릴", "arb", "acei",
                ],
                "supp_kws": ["칼륨", "potassium", "노니", "noni", "다시마", "미역귀", "코코넛워터"],
                "severity": "CONTRAINDICATED (약·건기식 고칼륨 위험)" if effective_egfr < 60 else "CAUTION (약·건기식 병용 주의)",
                "title": "약·건기식 병용 주의 (혈압약 + 칼륨·노니·다시마)",
                "mechanism": "ARB/ACEi 혈압약은 칼륨 배출을 줄이므로 고칼륨 건기식과 병용 시 고칼륨혈증·부정맥 위험이 높아집니다.",
                "action": "고칼륨 건기식 섭취를 중단하고 혈청 칼륨(K+) 수치를 확인하세요.",
            },
            {
                "drug_kws": [
                    "글리메피리드", "glimepiride", "아마릴", "글리클라지드", "인슐린", "insulin",
                    "메트포르민", "metformin", "자누메트", "다이아벡스",
                ],
                "supp_kws": ["바나바", "코로솔산", "여주", "크롬", "알파리포산"],
                "severity": "CAUTION (약·건기식 저혈당 주의)",
                "title": "약·건기식 병용 주의 (혈당약 + 바나바잎·여주 등)",
                "mechanism": "혈당 강하 기능성 건기식을 당뇨 처방약과 함께 복용하면 혈당이 과도하게 떨어져 저혈당 위험이 생길 수 있습니다.",
                "action": "복용 초기에는 공복·식후 혈당을 자주 측정하고 저혈당 증상(식은땀·떨림)이 있으면 건기식을 중단하세요.",
            },
        ]

        dsi_alerts: List[Dict[str, Any]] = []
        for r in rules:
            if any(dk in d_text for dk in r["drug_kws"]) and any(sk in s_text for sk in r["supp_kws"]):
                dsi_alerts.append({
                    "severity": r["severity"],
                    "ingredient": r["title"],
                    "threshold_egfr": "약·건기식 교차",
                    "current_effective_egfr": effective_egfr,
                    "mechanism": r["mechanism"],
                    "action": r["action"],
                })
        return dsi_alerts

    def check_duplicate_class_conflicts(self, drug_tokens: List[str], effective_egfr: float) -> List[Dict[str, Any]]:
        if len(drug_tokens) < 2:
            return []
        joined = " ".join(drug_tokens).lower()
        class_groups = [
            {
                "label": "소염진통제 (NSAIDs)",
                "reason": "동일한 소염진통제 계열 약물을 2종 이상 중복 복용하면 위장관 출혈과 급성 신손상(AKI) 위험이 급격히 높아집니다.",
                "action": "중복된 소염진통제 중 1가지만 남기거나 복용을 중단하고 의사·약사와 상의하세요.",
                "members": [
                    ("이부프로펜", ["이부프로펜", "ibuprofen", "애드빌", "이지엔"]),
                    ("나프록센", ["나프록센", "naproxen", "탁센"]),
                    ("세레콕시브", ["세레콕시브", "celecoxib", "쎄레브렉스"]),
                    ("록소프로펜", ["록소프로펜", "loxoprofen", "록소닌"]),
                    ("덱시부프로펜", ["덱시부프로펜", "dexibuprofen"]),
                    ("아세클로페낙", ["아세클로페낙", "aceclofenac", "에어탈"]),
                    ("디클로페낙", ["디클로페낙", "diclofenac"]),
                    ("멜록시캄", ["멜록시캄", "메록시캄", "meloxicam"]),
                    ("케토프로펜", ["케토프로펜", "ketoprofen"]),
                ],
            },
            {
                "label": "혈압약 (ARB / ACEi)",
                "reason": "ARB·ACEi 계열 혈압약을 2종 이상 중복 병용하면 저혈압, 고칼륨혈증 및 신기능 급락 위험이 커져 병용이 권고되지 않습니다.",
                "action": "임의로 모두 중단하지 마시고, 중복 처방 여부를 주치의·약사에게 즉시 확인하세요.",
                "members": [
                    ("로사르탄", ["로사르탄", "losartan", "코자"]),
                    ("텔미사르탄", ["텔미사르탄", "telmisartan", "미카르디스", "트윈스타"]),
                    ("발사르탄", ["발사르탄", "valsartan", "디오반", "엑스포지"]),
                    ("올메사르탄", ["올메사르탄", "olmesartan", "올메텍"]),
                    ("칸데사르탄", ["칸데사르탄", "candesartan", "아타칸"]),
                    ("이르베사르탄", ["이르베사르탄", "irbesartan", "아프로벨"]),
                    ("피마사르탄", ["피마사르탄", "fimasartan", "카나브"]),
                    ("라미프릴", ["라미프릴", "ramipril"]),
                    ("페린도프릴", ["페린도프릴", "perindopril"]),
                    ("에날라프릴", ["에날라프릴", "enalapril"]),
                    ("리시노프릴", ["리시노프릴", "lisinopril"]),
                ],
            },
            {
                "label": "이뇨제",
                "reason": "이뇨제 계열을 중복 복용하면 탈수, 전해질 불균형(저칼륨/고칼륨), 신전성 신기능 저하 위험이 커집니다.",
                "action": "부종 조절 목적의 의도된 병용인지 주치의·약사와 확인하세요.",
                "members": [
                    ("푸로세미드", ["푸로세미드", "furosemide", "라식스"]),
                    ("토라세미드", ["토라세미드", "torasemide"]),
                    ("히드로클로로티아지드", ["히드로클로로티아지드", "hydrochlorothiazide", "hctz"]),
                    ("인다파미드", ["인다파미드", "indapamide"]),
                    ("클로르탈리돈", ["클로르탈리돈", "chlorthalidone"]),
                    ("스피로노락톤", ["스피로노락톤", "spironolactone", "알닥톤"]),
                ],
            },
            {
                "label": "고지혈증약 (스타틴)",
                "reason": "스타틴 계열 약물을 중복 복용하면 근육병증(근육통·횡문근융해증) 및 간수치 상승 위험이 크게 높아집니다.",
                "action": "중복 처방 여부를 의사·약사에게 즉시 확인하세요.",
                "members": [
                    ("아토르바스타틴", ["아토르바스타틴", "atorvastatin", "리피토"]),
                    ("로수바스타틴", ["로수바스타틴", "rosuvastatin", "크레스토"]),
                    ("심바스타틴", ["심바스타틴", "simvastatin"]),
                    ("피타바스타틴", ["피타바스타틴", "pitavastatin", "리바로"]),
                    ("프라바스타틴", ["프라바스타틴", "pravastatin"]),
                ],
            },
        ]

        dup_alerts: List[Dict[str, Any]] = []
        for grp in class_groups:
            matched = []
            for canonical, kws in grp["members"]:
                if any(k in joined for k in kws):
                    matched.append(canonical)
            if len(matched) >= 2:
                dup_alerts.append({
                    "severity": "CONTRAINDICATED (동일 계열 중복 병용)",
                    "ingredient": f"동일 계열 중복 ({grp['label']}: {' + '.join(matched)})",
                    "threshold_egfr": "전체 구간(중복 금기)",
                    "current_effective_egfr": effective_egfr,
                    "mechanism": grp["reason"],
                    "action": grp["action"],
                })
        return dup_alerts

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

        # 1-b) 신장 특화 3제(Triple Whammy) · 2제 병용금기 평가 (최상단 배치)
        combo_alerts = self.check_renal_combo_conflicts(all_tokens, effective_egfr)
        dup_alerts = self.check_duplicate_class_conflicts(drug_tokens, effective_egfr)
        dsi_alerts = self.check_drug_supplement_interactions(drug_tokens, supp_tokens, effective_egfr)
        if dsi_alerts:
            drug_alerts = dsi_alerts + drug_alerts
        if dup_alerts:
            drug_alerts = dup_alerts + drug_alerts
        if combo_alerts:
            drug_alerts = combo_alerts + drug_alerts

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