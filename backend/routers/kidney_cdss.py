"""
FITIF 신장·대사 위험도 예측 및 식단·DUR 통합 CDSS 라우터 (5.3 ~ 5.6 End-to-End)
"""
from functools import lru_cache
import os
from pathlib import Path
import sys
from typing import Any

from contextlib import closing
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from .auth import get_current_member
from ..database import get_connection
from ..patient_context import load_measurement_history

ROOT_DIR = Path(__file__).resolve().parents[2]
MODEL_CKD_DIR = ROOT_DIR / "model_ckd"
if str(MODEL_CKD_DIR) not in sys.path:
    sys.path.insert(0, str(MODEL_CKD_DIR))

from src.model.predictor import FitifKidneyPredictor
from src.engine.sec5_4_multimodal_dur_engine import EGFRCompositeDUREngine, MultimodalOCRNormalizer
from src.engine.sec5_5_milp_diet_optimizer import DietMILPOptimizer, PublicKoreanFoodMasterBuilder
from src.engine.sec5_6_clinical_rag_reporter import ClinicalGuidelineRAG, DualClinicalReportGenerator

router = APIRouter(prefix="/api/kidney", tags=["Kidney CDSS"])


@lru_cache(maxsize=1)
def _load_engines():
    prev_cwd = os.getcwd()
    try:
        os.chdir(MODEL_CKD_DIR)
        bundle_path = MODEL_CKD_DIR / "data" / "processed" / "models_5_3" / "patchtst_deploy_bundle.pt"
        dur_dir = MODEL_CKD_DIR / "data" / "raw" / "dur_korea"
        food_dir = MODEL_CKD_DIR / "data" / "raw" / "food_kr"
        master_csv = MODEL_CKD_DIR / "data" / "processed" / "engine_5_5" / "clean_food_master.csv"

        predictor = FitifKidneyPredictor(bundle_path=str(bundle_path))
        dur_engine = EGFRCompositeDUREngine(dur_dir=str(dur_dir), food_dir=str(food_dir))
        master_builder = PublicKoreanFoodMasterBuilder(master_csv_path=str(master_csv))
        master_df = master_builder.build_or_load_master(force_rebuild=False)
        diet_optimizer = DietMILPOptimizer()
        reporter = DualClinicalReportGenerator(rag_engine=ClinicalGuidelineRAG())
        return predictor, dur_engine, diet_optimizer, master_df, reporter
    finally:
        os.chdir(prev_cwd)


class KidneyEvaluateRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "patient_features": {
                    "baseline_egfr": 38.0,
                    "delta_t_days": 90.0,
                    "f1_glycemic_cv": 36.0,
                    "f2_glycemic_iauc": 135.0,
                    "f3_tir_out_rate": 0.32,
                    "f4_drug_pk_load": 0.55,
                    "f5_oct2_nsaid_score": 0.45,
                    "f6_sodium_excess": 1.30,
                    "f7_potassium_load": 0.65,
                    "f8_protein_phos_load": 0.85,
                    "f9_hemodynamic_load": 0.50,
                    "total_renal_burden_index": 1.48,
                },
                "weight_kg": 68.0,
                "drug_tokens": ["메트포르민", "이부프로펜"],
                "supplement_ocr_text": "칼륨 500mg 마그네슘 200mg",
                "meal_nutrition": {
                    "protein_g": 22.0,
                    "sodium_mg": 650.0,
                    "potassium_mg": 520.0,
                    "phosphorus_mg": 240.0,
                },
                "excluded_foods": [],
                "pinned_foods": [],
                "enable_remote_llm": False,
            }
        }
    )

    patient_features: dict[str, float] = Field(default_factory=dict)
    weight_kg: float = 68.0
    drug_tokens: list[str] = Field(default_factory=lambda: ["메트포르민", "이부프로펜"])
    supplement_ocr_text: str = "칼륨 500mg 마그네슘 200mg"
    meal_nutrition: dict[str, float] = Field(
        default_factory=lambda: {"protein_g": 22.0, "sodium_mg": 650.0, "potassium_mg": 520.0, "phosphorus_mg": 240.0}
    )
    excluded_foods: list[str] = Field(default_factory=list)
    pinned_foods: list[str] = Field(default_factory=list)
    enable_remote_llm: bool = False


@router.get("/health")
def kidney_cdss_health():
    predictor, _, _, master_df, _ = _load_engines()
    return {
        "status": "ok",
        "bundle_loaded": predictor is not None,
        "food_master_rows": int(len(master_df)),
    }


@router.post("/evaluate")
def evaluate_kidney_cdss(req: KidneyEvaluateRequest):
    prev_cwd = os.getcwd()
    try:
        os.chdir(MODEL_CKD_DIR)
        predictor, dur_engine, diet_optimizer, master_df, reporter = _load_engines()

        # 1) 5.3 PatchTST 추론 + KDIGO G4 하드 안전 게이트
        pred = predictor.predict_patient(req.patient_features)
        effective_egfr = float(pred.get("predicted_next_egfr", req.patient_features.get("baseline_egfr", 45.0)))
        decision_tier = str(pred.get("decision_tier", "Caution"))

        # 2) 5.4 약물·건기식·식사 복합 DUR 평가
        supp_parsed = MultimodalOCRNormalizer.parse_full_supplement_back_label(req.supplement_ocr_text)
        dur_result = dur_engine.evaluate(
            effective_egfr=effective_egfr,
            decision_tier=decision_tier,
            weight_kg=req.weight_kg,
            drug_tokens=req.drug_tokens,
            supplement_parsed=supp_parsed,
            meal_nutrition=req.meal_nutrition,
        )

        # 3) 5.5 남은 일일 영양 예산 기반 MILP 맞춤 식단 3세트 역설계
        remaining_budget = dur_result.get(
            "remaining_nutrition_budget_for_milp",
            {"protein_g": 35.0, "sodium_mg": 1350.0, "potassium_mg": 1400.0, "phosphorus_mg": 550.0},
        )
        diet_result = diet_optimizer.optimize_meal_sets(
            master_df=master_df,
            remaining_budget=remaining_budget,
            num_sets=3,
            excluded_foods=req.excluded_foods,
            pinned_foods=req.pinned_foods,
        )

        # 4) 5.6 근거 기반 임상 요약서(환자용/의료진용) 생성
        report_result = reporter.generate_reports(
            dur_data=dur_result,
            diet_data=diet_result,
            enable_remote_llm=req.enable_remote_llm,
        )

        return {
            "prediction": pred,
            "dur": dur_result,
            "diet": diet_result,
            "reports": report_result,
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Kidney CDSS pipeline error: {exc}") from exc
    finally:
        os.chdir(prev_cwd)




@router.get("/me-context")
def get_my_kidney_context(member: dict = Depends(get_current_member)):
    member_id = int(member["member_id"])
    history = load_measurement_history(member_id, limit=50)
    cgm_vals = [float(r["value"]) for r in history["series"]["cgm"]["readings"] if r.get("value") is not None]
    man_vals = [float(r["value"]) for r in history["series"]["manual_glucose"]["readings"] if r.get("value") is not None]
    vals = cgm_vals if len(cgm_vals) >= 3 else (cgm_vals + man_vals)

    if len(vals) >= 2:
        mean_g = sum(vals) / len(vals)
        std_g = (sum((v - mean_g) ** 2 for v in vals) / len(vals)) ** 0.5
        cv = round((std_g / mean_g) * 100.0, 2) if mean_g > 0 else 36.0
        out_cnt = sum(1 for v in vals if v < 70.0 or v > 180.0)
        tir_out = round(out_cnt / len(vals), 3)
        glucose_source = f"DB 실측({len(vals)}건)"
    else:
        cv = 36.0
        tir_out = 0.32
        glucose_source = "기본 프리셋(혈당 미등록)"

    drugs = []
    try:
        with closing(get_connection()) as conn, conn.cursor() as cur:
            cur.execute(
                '''
                SELECT DISTINCT COALESCE(d.ingredient_name, d.product_name, d.drug_code)
                FROM public.prescription p
                JOIN public.encounter e ON p.encounter_id = e.encounter_id
                JOIN public.drug d ON p.drug_id = d.drug_id
                WHERE e.member_id = %s
                LIMIT 10
                ''',
                (member_id,),
            )
            drugs = [str(r[0]) for r in cur.fetchall() if r and r[0]]
    except Exception:
        drugs = []

    return {
        "member_id": member_id,
        "glucose_source": glucose_source,
        "f1_glycemic_cv": cv,
        "f3_tir_out_rate": tir_out,
        "drug_tokens": drugs if drugs else ["메트포르민", "이부프로펜"],
        "drugs_from_db": len(drugs) > 0,
    }
