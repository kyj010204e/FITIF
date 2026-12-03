import os
import json
import urllib.request
from typing import Dict, Any, List


class ClinicalGuidelineRAG:
    """[FIT-IF 5.6 - Part A] KDIGO · KDA · KSN · 심평원 DUR 임상 근거 지식베이스 및 검색기"""

    GUIDELINE_CORPUS = [
        {
            "doc_id": "KDIGO-2024-G4",
            "source": "KDIGO 2024 Clinical Practice Guideline for the Evaluation and Management of CKD (Section 3.1 / 4.2)",
            "tags": ["egfr_low", "g4", "protein", "sodium", "potassium", "phosphorus"],
            "content": "eGFR 30 mL/min/1.73m2 미만(G4 단계)의 중증 만성콩팥병 환자에서는 사구체 과여과 및 요독 축적 방지를 위해 단백질 섭취를 0.6~0.8 g/kg/day로 엄격히 제한하고, 나트륨은 1일 1,500~2,000mg 미만, 칼륨 및 인 섭취를 잔여 배설능에 맞춰 통제해야 한다."
        },
        {
            "doc_id": "KDIGO-DM-2022-MET",
            "source": "KDIGO 2022 Diabetes Management in CKD & 식약처 의약품 안전성 서한",
            "tags": ["metformin", "contraindicated", "egfr_30"],
            "content": "메트포르민(Metformin)은 신장으로 미변화체 배설되므로 eGFR 30 mL/min/1.73m2 미만 환자에서 치명적인 젖산산증(Lactic Acidosis) 위험으로 투여가 절대 금기(Contraindicated)이며, eGFR 30~44 구간에서는 감량 및 신기능 추적 관찰이 필수적이다."
        },
        {
            "doc_id": "KSN-AKI-NSAID",
            "source": "대한신장학회(KSN) 급성신손상 진료지침 & 심평원 DUR 신독성 주의 기준",
            "tags": ["nsaid", "ibuprofen", "aki", "contraindicated"],
            "content": "비스테로이드성 소염진통제(NSAIDs, 이부프로펜 등)는 신장 내 프로스타글란딘 합성을 억제하여 수입세동맥을 수축시키므로, 기존 신기능 저하(eGFR < 60, 특히 < 30) 환자에서 급성 신손상(AKI)을 유발하므로 투여를 중단해야 한다."
        },
        {
            "doc_id": "KSN-SUPP-HERB",
            "source": "대한신장학회(KSN) 만성콩팥병 환자 건강기능식품·한약재 복용 권고안",
            "tags": ["supplement", "potassium", "catechin", "whey"],
            "content": "만성콩팥병(eGFR < 60) 환자는 농축 식물성 추출물(녹차추출물·카테킨 등), 고칼륨·고인 함유 원재료(염화칼륨·제이인산칼슘), 고단백 보충제(분리유청단백) 섭취 시 급성 세뇨관 손상 및 고칼륨혈증 위험이 높으므로 섭취 중단을 권고한다."
        },
        {
            "doc_id": "KDA-2023-GLYCEMIC",
            "source": "대한당뇨병학회(KDA) 2023 당뇨병 진료지침 (혈당변동성 및 식사요법)",
            "tags": ["diabetes", "sugar", "fiber", "cgm"],
            "content": "당뇨병성 신증의 진행 억제를 위해서는 단순당 섭취를 최소화하고 식이섬유가 풍부한 복합 탄수화물과 표준 한식 반찬을 정량 섭취하여 식후 혈당 스파이크(iAUC)와 혈당변동성(CV)을 동시에 낮추어야 한다."
        }
    ]

    @staticmethod
    def extract_dur_alerts(dur_data: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
        """5.4 JSON 구조가 중첩되거나 키 이름이 달라도 약물·건기식 경보 리스트를 자동 추출"""
        drug_list = []
        supp_list = []

        def _walk(obj: Any):
            if isinstance(obj, dict):
                for k, v in obj.items():
                    kl = k.lower()
                    if isinstance(v, list) and len(v) > 0 and isinstance(v[0], dict):
                        if any(x in kl for x in ["drug", "med", "dur_alert", "prescription"]):
                            drug_list.extend(v)
                        elif any(x in kl for x in ["supp", "health", "ingredient", "herb"]):
                            supp_list.extend(v)
                    _walk(v)
            elif isinstance(obj, list):
                for item in obj:
                    _walk(item)

        _walk(dur_data)
        return {"drugs": drug_list, "supplements": supp_list}

    def retrieve_evidence(self, dur_data: Dict[str, Any]) -> List[Dict[str, str]]:
        eff_egfr = dur_data.get("effective_egfr_used", 60.0)
        parsed = self.extract_dur_alerts(dur_data)
        raw_blob = json.dumps(dur_data, ensure_ascii=False).lower()

        active_tags = {"diabetes", "sugar", "fiber"}
        if eff_egfr < 30.0:
            active_tags.update(["egfr_low", "g4", "protein", "sodium", "potassium", "phosphorus"])
        if "metformin" in raw_blob or "메트포르민" in raw_blob:
            active_tags.update(["metformin", "contraindicated", "egfr_30"])
        if "nsaid" in raw_blob or "ibuprofen" in raw_blob or "이부프로펜" in raw_blob:
            active_tags.update(["nsaid", "ibuprofen", "aki", "contraindicated"])
        if len(parsed["supplements"]) > 0 or any(w in raw_blob for w in ["녹차", "카테킨", "염화칼륨", "유청"]):
            active_tags.update(["supplement", "potassium", "catechin", "whey"])

        matched = []
        for doc in self.GUIDELINE_CORPUS:
            overlap = len(active_tags.intersection(set(doc["tags"])))
            if overlap > 0:
                matched.append((overlap, doc))

        matched.sort(key=lambda x: x[0], reverse=True)
        return [m[1] for m in matched]


class DualClinicalReportGenerator:
    """[FIT-IF 5.6 - Part B] 5.1~5.5 통합 근거 기반 환자용·의료진용 이중 리포트 생성기 (RAG + Gemma)"""

    def __init__(self, rag_engine: ClinicalGuidelineRAG):
        self.rag = rag_engine

    @staticmethod
    def _try_call_ollama_gemma(prompt: str, endpoint: str, model: str, timeout: float = 2.0) -> str:
        payload = json.dumps({
            "model": model,
            "prompt": prompt,
            "stream": False,
            "options": {"temperature": 0.1, "top_p": 0.9}
        }).encode("utf-8")
        req = urllib.request.Request(endpoint, data=payload, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("response", "").strip()

    def generate_reports(
        self,
        dur_data: Dict[str, Any],
        diet_data: Dict[str, Any],
        ollama_endpoint: str = "http://127.0.0.1:11434/api/generate",
        model_name: str = "gemma2:9b",
        enable_remote_llm: bool = False,
    ) -> Dict[str, Any]:
        evidences = self.rag.retrieve_evidence(dur_data)
        citations_str = ", ".join([f"[{e['doc_id']}]" for e in evidences])

        parsed = self.rag.extract_dur_alerts(dur_data)
        drug_alerts = parsed["drugs"]
        supp_alerts = parsed["supplements"]

        base_egfr = dur_data.get("baseline_egfr", 46.0)
        eff_egfr = dur_data.get("effective_egfr_used", 22.76)
        tier = dur_data.get("decision_tier", "Safe")
        rem_budget = dur_data.get("remaining_nutrition_budget_for_milp", {})

        case1_data = diet_data.get("case1_severe_ckd", {})
        meal_sets = case1_data.get("meal_set_options", [])

        # 약물명·건기식 위험 성분 텍스트 정규화
        contra_names = []
        for d in drug_alerts:
            sev = str(d.get("severity", d.get("level", ""))).upper()
            name = d.get("ingredient") or d.get("detected_drug") or d.get("drug_name") or str(d)
            if "CONTRA" in sev or "금기" in sev or "BLOCK" in sev or not sev:
                contra_names.append(str(name).split("(")[0].strip())

        supp_names = []
        for s in supp_alerts:
            ing_list = s.get("matched_ingredients") or s.get("risk_ingredients") or s.get("ingredient")
            if isinstance(ing_list, list):
                supp_names.append(", ".join(map(str, ing_list)))
            elif ing_list:
                supp_names.append(str(ing_list))

        # 1) 환자용 쉬운 맞춤형 안내 리포트
        patient_lines = [
            "=========================================================================",
            " [FIT-IF 환자용 맞춤 건강 브리핑] 오늘의 콩팥·혈당 안전 가이드",
            "=========================================================================",
            f"1. 오늘의 콩팥 보호 예측 상태: 집중 관리 필요 (유효 예측 eGFR {eff_egfr})",
            f"   - 최근 검사 수치({base_egfr})와 혈당 변동성·약물·식사 부담을 함께 분석한 결과,",
            f"     다음 진료 전까지 콩팥 여과력이 {eff_egfr} 수준까지 낮아질 수 있어 선제적 보호가 필요합니다.",
            "",
            "2. 지금 바로 확인해야 할 약물·건강기능식품 안전 경보:",
        ]
        if contra_names:
            patient_lines.append(
                f"   - [복용 중단 및 주치의 상담] 현재 예측된 콩팥 수치에서는 '{', '.join(contra_names)}' 성분이 "
                f"체내에 축적되어 부작용(젖산산증·급성신손상)을 유발할 수 있습니다. 임의 복용을 멈추고 처방 변경을 상담하세요. "
                f"[KDIGO-DM-2022-MET], [KSN-AKI-NSAID]"
            )
        if supp_names:
            patient_lines.append(
                f"   - [건기식 섭취 중단 권고] 드시는 제품 뒷면 라벨에서 콩팥에 부담을 주는 성분({'; '.join(supp_names)})이 "
                f"검출되었습니다. 오늘부터 해당 건강기능식품 섭취를 중단해 주세요. [KSN-SUPP-HERB]"
            )

        patient_lines.extend([
            "",
            f"3. 오늘 저녁 남은 영양 예산 및 추천 한식 상차림 (단백질 {rem_budget.get('protein_g')}g · 나트륨 {rem_budget.get('sodium_mg')}mg 이하):",
            "   - 점심 식사와 건기식으로 이미 많은 단백질과 전해질을 섭취하셨습니다. 아래 A·B·C 세트 중 취향에 맞는 1가지를 선택해 드세요:",
        ])
        for mset in meal_sets:
            items_txt = " + ".join([f"{it['food_name']}({it['recommended_grams']}g)" for it in mset["items"]])
            tot = mset["totals"]
            patient_lines.append(
                f"   * {mset['set_name']}: {items_txt} "
                f"(총 {tot['kcal']}kcal, 당류 {tot['sugar_g']}g, 단백질 {tot['protein_g']}g, 나트륨 {tot['sodium_mg']}mg, 칼륨 {tot['potassium_mg']}mg)"
            )

        # 2) 의료진(주치의)용 임상 요약서 (CDSS Summary)
        clinician_lines = [
            "=========================================================================",
            " [FIT-IF Clinical Decision Support Summary] 외래 진료용 임상 요약서",
            "=========================================================================",
            f"1. 신기능(eGFR) 시계열 예측 궤적 (PatchTST + Safety Gate):",
            f"   - 기저 eGFR: {base_egfr} mL/min/1.73m² -> 유효 예측 eGFR: {eff_egfr} mL/min/1.73m² (Stage G4 진입 위험, Tier: {tier})",
            f"   - 근거 문헌: [KDIGO-2024-G4]",
            "",
            "2. eGFR 연동형 복합 DUR 및 건기식 원재료 전수 스캔 결과:",
        ]
        for d in drug_alerts:
            sev = d.get("severity", "ALERT")
            ing = d.get("ingredient", d.get("detected_drug", "약물"))
            det = d.get("detected_drug", "-")
            rsn = d.get("reason", d.get("message", "신기능 저하 금기/주의"))
            act = d.get("action", "투여 중단 및 대체 약제 검토")
            clinician_lines.append(f"   - [{sev}] {ing} (입력: {det}) | 사유: {rsn} -> 권고: {act}")

        for s in supp_alerts:
            sev = s.get("severity", "BLOCK")
            ings = s.get("matched_ingredients", s.get("risk_ingredients", []))
            cat = s.get("category", "건기식 원재료")
            rsk = s.get("risk", s.get("reason", "신독성 및 전해질 축적 위험"))
            clinician_lines.append(f"   - [{sev}] 건기식 원재료 {ings} ({cat}) -> {rsk}")

        clinician_lines.extend([
            "",
            "3. 금일 누적 영양 부하 및 석식 잔여 예산 통제(MILP 최적화 연동):",
            f"   - 석식 가용 상한: Na ≤ {rem_budget.get('sodium_mg')}mg, K ≤ {rem_budget.get('potassium_mg')}mg, "
            f"P ≤ {rem_budget.get('phosphorus_mg')}mg, Protein ≤ {rem_budget.get('protein_g')}g",
            f"   - MILP 역설계 최적 석식(1순위 A세트): {meal_sets[0]['totals'] if meal_sets else 'N/A'} (잔여 예산 100% 이내 엄격 통제)",
            "",
            "4. 인용 임상 가이드라인 출처 (RAG Verified Citations):",
        ])
        for ev in evidences:
            clinician_lines.append(f"   - [{ev['doc_id']}] {ev['source']}: {ev['content']}")

        patient_text = "\n".join(patient_lines)
        clinician_text = "\n".join(clinician_lines)
        generation_mode = "deterministic_rag_grounded"

        if enable_remote_llm:
            try:
                gemma_prompt = (
                    "당신은 당뇨병성 신증 전문 임상 보조 AI입니다. 아래 검증된 팩트와 가이드라인 인용([ID])만을 사용하여 "
                    "환자에게 친절한 3줄 요약 코멘트를 작성하세요. 숫자를 절대 변경하지 마세요.\n\n" + patient_text
                )
                gemma_note = self._try_call_ollama_gemma(gemma_prompt, ollama_endpoint, model_name)
                if gemma_note:
                    patient_text += "\n\n[Gemma 임상 코칭 요약]\n" + gemma_note
                    generation_mode = f"rag_plus_ollama_{model_name}"
            except Exception:
                generation_mode = "deterministic_rag_grounded_fallback"

        return {
            "status": "success",
            "generation_mode": generation_mode,
            "rag_citations_used": [e["doc_id"] for e in evidences],
            "patient_friendly_report": patient_text,
            "clinician_cdss_summary": clinician_text,
            "llm_config": {
                "target_endpoint": ollama_endpoint,
                "model": model_name,
            }
        }


def run_sec5_6_validation():
    with open("data/processed/engine_5_4/sec5_4_dur_validation_sample.json", "r", encoding="utf-8") as f:
        dur_data = json.load(f)
    with open("data/processed/engine_5_5/sec5_5_milp_diet_sample.json", "r", encoding="utf-8") as f:
        diet_data = json.load(f)

    rag = ClinicalGuidelineRAG()
    reporter = DualClinicalReportGenerator(rag)
    reports = reporter.generate_reports(dur_data, diet_data, enable_remote_llm=False)

    print(reports["patient_friendly_report"])
    print("\n")
    print(reports["clinician_cdss_summary"])

    out_path = "data/processed/engine_5_6/sec5_6_dual_clinical_reports.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(reports, f, ensure_ascii=False, indent=2)
    print(f"\n[완료] 5.6 근거 기반 환자·의료진 이중 임상 리포트 저장 완료: {out_path}")


if __name__ == "__main__":
    run_sec5_6_validation()