import logging
import os
from functools import lru_cache
from importlib.util import find_spec
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .auth import get_current_member


logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/kidney", tags=["Kidney CDSS"])
MODEL_DIR = Path(__file__).resolve().parents[2] / "model_ckd" / "data"
FOOD_MASTER = MODEL_DIR / "processed" / "engine_5_5" / "clean_food_master.csv"
DEFAULT_BUNDLE = MODEL_DIR / "processed" / "models_5_3" / "patchtst_deploy_bundle.pt"


def _demo_bundle() -> Path:
    if os.getenv("FITIF_ENV") != "development" or os.getenv("FITIF_KIDNEY_DEMO") != "1":
        raise HTTPException(503, "신장·식단 분석은 검증 환경에서만 사용할 수 있어요.")
    bundle = Path(os.getenv("FITIF_KIDNEY_BUNDLE", str(DEFAULT_BUNDLE)))
    if not bundle.is_file() or not FOOD_MASTER.is_file():
        raise HTTPException(503, "검증용 모델 또는 식품 데이터가 준비되지 않았어요.")
    if any(find_spec(name) is None for name in ("torch", "numpy", "pandas", "scipy")):
        raise HTTPException(503, "신장 분석에 필요한 Python 패키지가 준비되지 않았어요.")
    return bundle


@lru_cache(maxsize=1)
def _load_engines(bundle: Path):
    # 모델이 없는 배포 환경에서도 기존 FastAPI 기능을 시작할 수 있다.
    from model_ckd.src.model.predictor import FitifKidneyPredictor
    from model_ckd.src.engine.sec5_4_multimodal_dur_engine import EGFRCompositeDUREngine, MultimodalOCRNormalizer
    from model_ckd.src.engine.sec5_5_milp_diet_optimizer import DietMILPOptimizer, PublicKoreanFoodMasterBuilder
    from model_ckd.src.engine.sec5_6_clinical_rag_reporter import ClinicalGuidelineRAG, DualClinicalReportGenerator

    predictor = FitifKidneyPredictor(bundle_path=str(bundle))
    dur_engine = EGFRCompositeDUREngine(
        dur_dir=str(MODEL_DIR / "raw" / "dur_korea"), food_dir=str(MODEL_DIR / "raw" / "food_kr"),
    )
    master = PublicKoreanFoodMasterBuilder(master_csv_path=str(FOOD_MASTER))
    master_df = master.build_or_load_master(force_rebuild=False)
    reporter = DualClinicalReportGenerator(rag_engine=ClinicalGuidelineRAG())
    return predictor, dur_engine, DietMILPOptimizer(), master_df, reporter, MultimodalOCRNormalizer


class KidneyEvaluateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    patient_features: dict[str, float] = Field(default_factory=dict, max_length=32)
    weight_kg: float = Field(default=68.0, gt=0, allow_inf_nan=False)
    drug_tokens: list[str] = Field(default_factory=lambda: ["메트포르민", "이부프로펜"], max_length=50)
    supplement_ocr_text: str = Field(default="칼륨 500mg 마그네슘 200mg", max_length=4096)
    meal_nutrition: dict[str, float] = Field(
        default_factory=lambda: {"protein_g": 22.0, "sodium_mg": 650.0, "potassium_mg": 520.0, "phosphorus_mg": 240.0}
    )
    excluded_foods: list[str] = Field(default_factory=list)
    pinned_foods: list[str] = Field(default_factory=list)


@router.get("/health", dependencies=[Depends(get_current_member)])
def kidney_cdss_health():
    _demo_bundle()
    return {"status": "demo_ready"}


@router.post("/evaluate", dependencies=[Depends(get_current_member)])
def evaluate_kidney_cdss(req: KidneyEvaluateRequest):
    bundle = _demo_bundle()
    try:
        return _evaluate(req, bundle)
    except Exception:
        logger.warning("Kidney CDSS demo pipeline failed")
        raise HTTPException(503, "지금은 검증용 분석을 실행할 수 없어요.") from None


def _evaluate(req: KidneyEvaluateRequest, bundle: Path):
    predictor, dur_engine, diet_optimizer, master_df, reporter, normalizer = _load_engines(bundle)
    # 1) 5.3 PatchTST 추론 + KDIGO G4 하드 안전 게이트
    pred = predictor.predict_patient(req.patient_features)
    effective_egfr = float(pred.get("predicted_next_egfr", req.patient_features.get("baseline_egfr", 45.0)))
    decision_tier = str(pred.get("decision_tier", "Caution"))

    # 2) 5.4 약물·건기식·식사 복합 DUR 평가
    supp_parsed = normalizer.parse_full_supplement_back_label(req.supplement_ocr_text)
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
        enable_remote_llm=False,
    )

    return {
        "prediction": pred,
        "dur": dur_result,
        "diet": diet_result,
        "reports": report_result,
    }
