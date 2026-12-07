import logging
import math
import os
import re
from contextlib import closing
from functools import lru_cache
from importlib.util import find_spec
from pathlib import Path
from typing import Any

import psycopg2
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from ..database import cgm_relation, get_connection, get_write_connection
from .auth import get_current_member, owned_member_id


logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/kidney", tags=["Kidney CDSS"])
MODEL_DIR = Path(__file__).resolve().parents[2] / "model_ckd" / "data"
FOOD_MASTER = MODEL_DIR / "processed" / "engine_5_5" / "clean_food_master.csv"
DEFAULT_BUNDLE = MODEL_DIR / "processed" / "models_5_3" / "patchtst_deploy_bundle.pt"

DEFAULT_PATIENT_FEATURES: dict[str, float] = {
    "baseline_egfr": 90.0,
    "delta_t_days": 1.0,
    "f1_glycemic_cv": 16.0,
    "f2_glycemic_iauc": 30.0,
    "f3_tir_out_rate": 0.05,
    "f4_drug_pk_load": 0.0,
    "f5_oct2_nsaid_score": 0.0,
    "f6_sodium_excess": 0.0,
    "f7_potassium_load": 0.0,
    "f8_protein_phos_load": 0.0,
    "f9_hemodynamic_load": 0.25,
    "total_renal_burden_index": 0.15,
}

DEFAULT_MEAL_NUTRITION: dict[str, float] = {
    "protein_g": 0.0,
    "sodium_mg": 0.0,
    "potassium_mg": 0.0,
    "phosphorus_mg": 0.0,
}

_NSAID_KEYWORDS = ("이부프로펜", "ibuprofen", "나프록센", "naproxen", "세레콕시브", "celecoxib", "록소프로펜", "loxoprofen", "디클로페낙", "diclofenac", "아스피린", "aspirin", "nsaid")
_RENAL_PK_KEYWORDS = ("메트포르민", "metformin", "가바펜틴", "gabapentin", "프레가발린", "pregabalin", "알로푸리놀", "allopurinol", "반코마이신", "vancomycin", "리튬", "lithium", "디곡신", "digoxin", "시타글립틴", "sitagliptin", "엠파글리플로진", "empagliflozin", "다파글리플로진", "dapagliflozin")
_OCT2_KEYWORDS = ("메트포르민", "metformin", "시메티딘", "cimetidine", "돌루테그라비르", "dolutegravir", "트리메토프림", "trimethoprim")
_NEPHROTOXIC_SUPP_KEYWORDS = ("크레아틴", "creatine", "고함량 비타민c", "비타민c 1000", "비타민c 2000", "감초", "한약", "마황", "게르마늄", "노니")


def _ensure_supplement_table() -> None:
    try:
        conn = get_write_connection()
        try:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS public.member_supplement_profile (
                        supp_id SERIAL PRIMARY KEY,
                        member_id INTEGER NOT NULL,
                        product_name VARCHAR(120) NOT NULL DEFAULT 'OCR 등록 건기식',
                        potassium_mg NUMERIC(10, 2) NOT NULL DEFAULT 0,
                        phosphorus_mg NUMERIC(10, 2) NOT NULL DEFAULT 0,
                        sodium_mg NUMERIC(10, 2) NOT NULL DEFAULT 0,
                        magnesium_mg NUMERIC(10, 2) NOT NULL DEFAULT 0,
                        protein_g NUMERIC(10, 2) NOT NULL DEFAULT 0,
                        nephrotoxic_flags TEXT NOT NULL DEFAULT '',
                        raw_ocr_text TEXT NOT NULL DEFAULT '',
                        is_active BOOLEAN NOT NULL DEFAULT TRUE,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    )
                    """
                )
        finally:
            conn.close()
    except Exception as exc:
        logger.warning("Failed to ensure member_supplement_profile table: %s", exc)


def _demo_bundle() -> Path:
    if os.getenv("FITIF_ENV") != "development" or os.getenv("FITIF_KIDNEY_DEMO") != "1":
        raise HTTPException(503, "신장·식단 분석 데모 모드가 활성화되지 않았어요.")
    bundle = Path(os.getenv("FITIF_KIDNEY_BUNDLE", str(DEFAULT_BUNDLE)))
    if not bundle.is_file() or not FOOD_MASTER.is_file():
        raise HTTPException(503, "신장 예측 모델 또는 식품 마스터 파일이 서버에 없어요.")
    if any(find_spec(name) is None for name in ("torch", "numpy", "pandas", "scipy")):
        raise HTTPException(503, "신장 예측에 필요한 Python 패키지가 설치되지 않았어요.")
    return bundle


@lru_cache(maxsize=1)
def _load_engines(bundle: Path):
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
    if "food_name" in master_df.columns:
        master_df = master_df.copy()
        master_df["_prefix3"] = master_df["food_name"].astype(str).str.replace(r"\s+", "", regex=True).str[:3]
        master_df = master_df.drop_duplicates(subset=["_prefix3"], keep="first").drop(columns=["_prefix3"])
    reporter = DualClinicalReportGenerator(rag_engine=ClinicalGuidelineRAG())
    return predictor, dur_engine, DietMILPOptimizer(), master_df, reporter, MultimodalOCRNormalizer


def parse_supplement_structured(text: str) -> dict[str, Any]:
    def _extract(pattern: str, default_unit: str = "mg") -> float:
        total = 0.0
        for m in re.finditer(pattern, text, re.I):
            val = float(m.group(2))
            unit = (m.group(3) or default_unit).lower()
            if default_unit == "mg" and unit == "g":
                val *= 1000.0
            elif default_unit == "g" and unit == "mg":
                val /= 1000.0
            total += val
        return round(total, 2)

    potassium_mg = _extract(r"(칼륨|potassium)\s*[:：]?\s*([0-9]+(?:\.[0-9]+)?)\s*(mg|g)?", "mg")
    magnesium_mg = _extract(r"(마그네슘|magnesium)\s*[:：]?\s*([0-9]+(?:\.[0-9]+)?)\s*(mg|g)?", "mg")
    phosphorus_mg = _extract(r"(인|phosphorus)\s*[:：]?\s*([0-9]+(?:\.[0-9]+)?)\s*(mg|g)?", "mg")
    sodium_mg = _extract(r"(나트륨|sodium)\s*[:：]?\s*([0-9]+(?:\.[0-9]+)?)\s*(mg|g)?", "mg")
    protein_g = _extract(r"(단백질|protein)\s*[:：]?\s*([0-9]+(?:\.[0-9]+)?)\s*(g|mg)?", "g")

    lower_txt = text.lower()
    flags = [kw for kw in _NEPHROTOXIC_SUPP_KEYWORDS if kw in lower_txt]

    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    product_name = "OCR 등록 건기식"
    if lines:
        first = re.sub(r"[^가-힣a-zA-Z0-9\s\-_]", "", lines[0]).strip()
        if 2 <= len(first) <= 40 and not re.match(r"^(칼륨|마그네슘|나트륨|단백질|인)\s*[0-9]", first):
            product_name = first

    return {
        "product_name": product_name,
        "potassium_mg": potassium_mg,
        "phosphorus_mg": phosphorus_mg,
        "sodium_mg": sodium_mg,
        "magnesium_mg": magnesium_mg,
        "protein_g": protein_g,
        "nephrotoxic_flags": ", ".join(dict.fromkeys(flags)),
    }


def _recompute_total_burden(features: dict[str, float]) -> float:
    cv_norm = min(2.5, max(0.0, features["f1_glycemic_cv"] / 36.0))
    iauc_norm = min(2.5, max(0.0, features["f2_glycemic_iauc"] / 150.0))
    tir_norm = min(2.5, max(0.0, features["f3_tir_out_rate"] / 0.30))
    weighted = (
        0.12 * cv_norm
        + 0.12 * iauc_norm
        + 0.12 * tir_norm
        + 0.14 * features["f4_drug_pk_load"]
        + 0.14 * features["f5_oct2_nsaid_score"]
        + 0.10 * features["f6_sodium_excess"]
        + 0.10 * features["f7_potassium_load"]
        + 0.08 * features["f8_protein_phos_load"]
        + 0.08 * features["f9_hemodynamic_load"]
    )
    return round(weighted * 1.65, 3)


def _load_member_supplements(member_id: int) -> list[dict[str, Any]]:
    _ensure_supplement_table()
    items: list[dict[str, Any]] = []
    try:
        with closing(get_connection()) as conn, conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT supp_id, product_name, potassium_mg::float, phosphorus_mg::float,
                       sodium_mg::float, magnesium_mg::float, protein_g::float,
                       nephrotoxic_flags, raw_ocr_text, is_active, created_at
                FROM public.member_supplement_profile
                WHERE member_id = %s AND is_active = TRUE
                ORDER BY created_at DESC, supp_id DESC
                LIMIT 20
                """,
                (member_id,),
            )
            for row in cur.fetchall():
                items.append({
                    "supp_id": int(row[0]),
                    "product_name": str(row[1]),
                    "potassium_mg": float(row[2] or 0.0),
                    "phosphorus_mg": float(row[3] or 0.0),
                    "sodium_mg": float(row[4] or 0.0),
                    "magnesium_mg": float(row[5] or 0.0),
                    "protein_g": float(row[6] or 0.0),
                    "nephrotoxic_flags": str(row[7] or ""),
                    "raw_ocr_text": str(row[8] or ""),
                    "is_active": bool(row[9]),
                    "created_at": row[10].isoformat() if row[10] else None,
                })
    except Exception as exc:
        logger.warning("Failed to load member_supplement_profile: %s", exc)
    return items


def _load_member_db_context(member_id: int) -> dict[str, Any]:
    features = dict(DEFAULT_PATIENT_FEATURES)
    meal_nutrition = dict(DEFAULT_MEAL_NUTRITION)
    drug_tokens: list[str] = []
    sources: dict[str, str] = {
        "egfr": "default",
        "mart": "default",
        "cgm": "default",
        "diet": "default",
        "drugs": "default",
        "vitals": "default",
        "supplements": "default",
    }
    stats: dict[str, Any] = {}
    uacr_mg_g = 45.0

    saved_supplements = _load_member_supplements(member_id)
    if saved_supplements:
        sources["supplements"] = "member_supplement_profile"

    try:
        with closing(get_connection()) as conn, conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT test_value
                FROM public.lab_result
                WHERE member_id = %s
                  AND LOWER(test_code) LIKE '%%egfr%%'
                  AND test_value IS NOT NULL
                ORDER BY COALESCE(collected_at, created_at) DESC
                LIMIT 1
                """,
                (member_id,),
            )
            row = cur.fetchone()
            if row and row[0] is not None:
                features["baseline_egfr"] = float(row[0])
                sources["egfr"] = "lab_result"
            else:
                cur.execute(
                    """
                    SELECT baseline_egfr
                    FROM public.cohort_split_manifest
                    WHERE member_id = %s AND baseline_egfr IS NOT NULL
                    ORDER BY created_at DESC
                    LIMIT 1
                    """,
                    (member_id,),
                )
                row = cur.fetchone()
                if row and row[0] is not None:
                    features["baseline_egfr"] = float(row[0])
                    sources["egfr"] = "cohort_split_manifest"

            cur.execute(
                """
                SELECT test_value
                FROM public.lab_result
                WHERE member_id = %s
                  AND (LOWER(test_code) LIKE '%%acr%%' OR LOWER(test_code) LIKE '%%albumin%%')
                  AND test_value IS NOT NULL
                ORDER BY COALESCE(collected_at, created_at) DESC
                LIMIT 1
                """,
                (member_id,),
            )
            acr_row = cur.fetchone()
            if acr_row and acr_row[0] is not None:
                uacr_mg_g = float(acr_row[0])

            cur.execute(
                """
                SELECT
                    delta_t_days,
                    f1_glycemic_cv,
                    f2_glycemic_iauc,
                    f3_tir_below_range,
                    f4_drug_pk_load,
                    f5_oct2_nsaid_score,
                    f6_sodium_excess,
                    f7_potassium_load,
                    f8_protein_phos_load,
                    f9_hemodynamic_load
                FROM public.renal_9_burden_mart
                WHERE member_id = %s
                ORDER BY anchor_ts DESC, mart_id DESC
                LIMIT 1
                """,
                (member_id,),
            )
            mart_row = cur.fetchone()
            if mart_row:
                keys = (
                    "delta_t_days",
                    "f1_glycemic_cv",
                    "f2_glycemic_iauc",
                    "f3_tir_out_rate",
                    "f4_drug_pk_load",
                    "f5_oct2_nsaid_score",
                    "f6_sodium_excess",
                    "f7_potassium_load",
                    "f8_protein_phos_load",
                    "f9_hemodynamic_load",
                )
                for k, v in zip(keys, mart_row):
                    if v is not None:
                        features[k] = float(v)
                sources["mart"] = "renal_9_burden_mart"

            cgm_table = cgm_relation()
            cur.execute(
                f"""
                SELECT glucose_mg_dl::float
                FROM {cgm_table}
                WHERE member_id = %s
                  AND glucose_mg_dl IS NOT NULL
                  AND measured_at >= NOW() - INTERVAL '14 days'
                ORDER BY measured_at DESC
                LIMIT 2000
                """,
                (member_id,),
            )
            glucoses = [float(r[0]) for r in cur.fetchall() if r[0] is not None]
            if len(glucoses) < 5:
                cur.execute(
                    """
                    SELECT glucose_mg_dl::float
                    FROM public.glucose_reading_manual
                    WHERE member_id = %s
                      AND glucose_mg_dl IS NOT NULL
                      AND measured_at >= NOW() - INTERVAL '14 days'
                    ORDER BY measured_at DESC
                    LIMIT 500
                    """,
                    (member_id,),
                )
                glucoses.extend(float(r[0]) for r in cur.fetchall() if r[0] is not None)

            if len(glucoses) >= 3:
                stats["latest_glucose"] = round(float(glucoses[0]), 1)
                mean_g = sum(glucoses) / len(glucoses)
                std_g = math.sqrt(sum((g - mean_g) ** 2 for g in glucoses) / len(glucoses))
                cv_pct = (std_g / mean_g * 100.0) if mean_g > 0 else 24.0
                iauc_est = sum(max(0.0, g - 140.0) for g in glucoses) / len(glucoses) * 3.0
                out_rate = sum(1 for g in glucoses if g < 70.0 or g > 180.0) / len(glucoses)
                stats["glucose_count_14d"] = len(glucoses)
                stats["glucose_mean_14d"] = round(mean_g, 1)
                if sources["mart"] == "default":
                    features["f1_glycemic_cv"] = round(min(80.0, max(5.0, cv_pct)), 2)
                    features["f2_glycemic_iauc"] = round(min(400.0, max(0.0, iauc_est)), 2)
                    features["f3_tir_out_rate"] = round(min(1.0, max(0.0, out_rate)), 3)
                sources["cgm"] = "live_glucose_14d"

            cur.execute(
                """
                SELECT
                    AVG(protein_g)::float,
                    AVG(sodium_mg)::float,
                    AVG(potassium_mg)::float,
                    AVG(phosphorus_mg)::float,
                    COUNT(*)
                FROM public.diet_intake_log
                WHERE member_id = %s
                  AND recorded_date >= CURRENT_DATE - INTERVAL '7 days'
                """,
                (member_id,),
            )
            diet_row = cur.fetchone()
            if diet_row and diet_row[4] and int(diet_row[4]) > 0:
                avg_p, avg_na, avg_k, avg_phos, cnt = diet_row
                stats["diet_logs_7d"] = int(cnt)
                if avg_p is not None:
                    meal_nutrition["protein_g"] = round(max(5.0, float(avg_p) / 3.0), 1)
                if avg_na is not None:
                    meal_nutrition["sodium_mg"] = round(max(100.0, float(avg_na) / 3.0), 1)
                if avg_k is not None:
                    meal_nutrition["potassium_mg"] = round(max(100.0, float(avg_k) / 3.0), 1)
                if avg_phos is not None:
                    meal_nutrition["phosphorus_mg"] = round(max(50.0, float(avg_phos) / 3.0), 1)

                if sources["mart"] == "default":
                    if avg_na is not None:
                        features["f6_sodium_excess"] = round(min(2.5, max(0.2, float(avg_na) / 2000.0)), 3)
                    if avg_k is not None:
                        features["f7_potassium_load"] = round(min(2.5, max(0.1, float(avg_k) / 2000.0)), 3)
                    if avg_p is not None or avg_phos is not None:
                        p_ratio = (float(avg_p) / 55.0) if avg_p is not None else 0.65
                        phos_ratio = (float(avg_phos) / 800.0) if avg_phos is not None else 0.65
                        features["f8_protein_phos_load"] = round(min(2.5, max(0.2, 0.5 * (p_ratio + phos_ratio))), 3)
                sources["diet"] = "diet_intake_log_7d"

            cur.execute(
                """
                SELECT DISTINCT
                    COALESCE(NULLIF(d.ingredient, ''), d.drug_name) AS med_name,
                    pk.fe_renal::float,
                    pk.oct2_inhibitor,
                    pk.nephrotoxic_flag
                FROM public.prescription p
                JOIN public.encounter e ON e.encounter_id = p.encounter_id
                JOIN public.drug d ON d.drug_id = p.drug_id
                LEFT JOIN public.drug_pk_reference pk ON pk.drug_id = d.drug_id
                WHERE e.member_id = %s
                ORDER BY med_name
                LIMIT 20
                """,
                (member_id,),
            )
            drug_rows = cur.fetchall()
            if drug_rows:
                fe_vals: list[float] = []
                oct2_nsaid_hits = 0
                for med_name, fe_renal, oct2_flag, nephro_flag in drug_rows:
                    if med_name:
                        drug_tokens.append(str(med_name))
                    if fe_renal is not None:
                        fe_vals.append(float(fe_renal))
                    if oct2_flag:
                        oct2_nsaid_hits += 1
                    if nephro_flag:
                        oct2_nsaid_hits += 1
                if sources["mart"] == "default":
                    if fe_vals:
                        features["f4_drug_pk_load"] = round(min(2.0, max(0.1, sum(fe_vals) / len(fe_vals))), 3)
                    features["f5_oct2_nsaid_score"] = round(min(2.0, 0.15 + 0.35 * oct2_nsaid_hits), 3)
                sources["drugs"] = "prescription_db"

            cur.execute(
                """
                SELECT bp_systolic
                FROM public.vital_sign
                WHERE member_id = %s AND bp_systolic IS NOT NULL
                ORDER BY measured_at DESC
                LIMIT 1
                """,
                (member_id,),
            )
            vital_row = cur.fetchone()
            if vital_row and vital_row[0] is not None:
                sbp = float(vital_row[0])
                stats["latest_sbp"] = int(sbp)
                features["f9_hemodynamic_load"] = round(min(2.0, max(0.2, (sbp - 100.0) / 60.0)), 3)
                sources["vitals"] = "vital_sign"

    except (psycopg2.Error, RuntimeError, ValueError) as exc:
        logger.warning("Failed to load DB context for kidney CDSS: %s", exc)

    try:
        with closing(get_connection()) as conn, conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT name
                FROM public.member_medication_profile
                WHERE member_id = %s AND status = 'active'
                ORDER BY id DESC
                """,
                (member_id,),
            )
            profile_meds = [str(r[0]).strip() for r in cur.fetchall() if r and r[0]]
            if profile_meds:
                for pm in profile_meds:
                    if pm not in drug_tokens:
                        drug_tokens.append(pm)
                sources["drugs"] = "member_medication_profile"
    except psycopg2.Error:
        pass

    if not drug_tokens:
        drug_tokens = ["메트포르민", "이부프로펜"]

    features["total_renal_burden_index"] = _recompute_total_burden(features)
    return {
        "patient_features": features,
        "drug_tokens": drug_tokens,
        "meal_nutrition": meal_nutrition,
        "saved_supplements": saved_supplements,
        "uacr_mg_g": uacr_mg_g,
        "sources": sources,
        "stats": stats,
    }


def _apply_interactive_inputs(
    base_features: dict[str, float],
    drug_tokens: list[str],
    supplement_ocr_text: str,
    saved_supplements: list[dict[str, Any]],
    user_overrides: dict[str, float],
) -> tuple[dict[str, float], dict[str, Any]]:
    features = dict(base_features)

    for k, v in user_overrides.items():
        if k in features and v is not None and math.isfinite(float(v)):
            features[k] = float(v)

    normalized_drugs = [d.strip().lower() for d in drug_tokens if d.strip()]
    renal_hits = sum(1 for d in normalized_drugs if any(k in d for k in _RENAL_PK_KEYWORDS))
    nsaid_hits = sum(1 for d in normalized_drugs if any(k in d for k in _NSAID_KEYWORDS))
    oct2_hits = sum(1 for d in normalized_drugs if any(k in d for k in _OCT2_KEYWORDS))

    if normalized_drugs:
        pk_from_input = min(2.0, 0.15 + 0.25 * renal_hits + 0.35 * nsaid_hits)
        oct2_from_input = min(2.0, 0.10 + 0.25 * oct2_hits + 0.55 * nsaid_hits)
        features["f4_drug_pk_load"] = round(max(features["f4_drug_pk_load"] * 0.5, pk_from_input), 3)
        features["f5_oct2_nsaid_score"] = round(oct2_from_input, 3)
    else:
        features["f4_drug_pk_load"] = 0.10
        features["f5_oct2_nsaid_score"] = 0.05

    db_totals = {
        "potassium_mg": sum(float(s.get("potassium_mg", 0.0)) for s in saved_supplements),
        "phosphorus_mg": sum(float(s.get("phosphorus_mg", 0.0)) for s in saved_supplements),
        "sodium_mg": sum(float(s.get("sodium_mg", 0.0)) for s in saved_supplements),
        "magnesium_mg": sum(float(s.get("magnesium_mg", 0.0)) for s in saved_supplements),
        "protein_g": sum(float(s.get("protein_g", 0.0)) for s in saved_supplements),
    }
    inline_parsed = parse_supplement_structured(supplement_ocr_text) if supplement_ocr_text.strip() else {
        "potassium_mg": 0.0, "phosphorus_mg": 0.0, "sodium_mg": 0.0, "magnesium_mg": 0.0, "protein_g": 0.0, "nephrotoxic_flags": ""
    }

    combined_supp = {
        "potassium_mg": round(db_totals["potassium_mg"] + inline_parsed["potassium_mg"], 1),
        "phosphorus_mg": round(db_totals["phosphorus_mg"] + inline_parsed["phosphorus_mg"], 1),
        "sodium_mg": round(db_totals["sodium_mg"] + inline_parsed["sodium_mg"], 1),
        "magnesium_mg": round(db_totals["magnesium_mg"] + inline_parsed["magnesium_mg"], 1),
        "protein_g": round(db_totals["protein_g"] + inline_parsed["protein_g"], 1),
        "db_count": len(saved_supplements),
        "inline_parsed": inline_parsed,
    }

    if combined_supp["potassium_mg"] > 0:
        features["f7_potassium_load"] = round(features["f7_potassium_load"] + (combined_supp["potassium_mg"] / 1500.0), 3)
    if combined_supp["phosphorus_mg"] > 0 or combined_supp["protein_g"] > 0:
        phos_add = combined_supp["phosphorus_mg"] / 700.0
        prot_add = combined_supp["protein_g"] / 40.0
        features["f8_protein_phos_load"] = round(min(2.5, features["f8_protein_phos_load"] + phos_add + prot_add), 3)
    if combined_supp["sodium_mg"] > 0:
        features["f6_sodium_excess"] = round(min(2.5, features["f6_sodium_excess"] + (combined_supp["sodium_mg"] / 2000.0)), 3)

    features["total_renal_burden_index"] = _recompute_total_burden(features)
    return features, combined_supp


def _calibrate_same_day_egfr(
    raw_pred: dict[str, Any],
    features: dict[str, float],
    uacr_mg_g: float = 0.0,
    has_drugs: bool = False,
    has_supps: bool = False,
    intake_overload: float = 0.0,
) -> dict[str, Any]:
    base_egfr = float(features["baseline_egfr"])
    raw_model_egfr = float(raw_pred.get("predicted_next_egfr", base_egfr))
    burden = float(features["total_renal_burden_index"])
    excess_burden = max(0.0, burden - 0.75) + max(0.0, intake_overload)
    day_scale = min(1.0, max(0.15, float(features.get("delta_t_days", 90.0)) / 90.0))

    raw_delta = raw_model_egfr - base_egfr
    uacr_penalty = 2.5 if uacr_mg_g >= 300.0 else (1.0 if uacr_mg_g >= 30.0 else 0.0)

    if excess_burden <= 0.05 and uacr_mg_g < 30.0 and not has_drugs and not has_supps:
        # ??????? ?? ???: ??? ??? ??(?? ?? ??? ??) ?? (?? ?? +3.0)
        bounded_delta = max(0.0, min(3.0, raw_delta * day_scale))
        if abs(bounded_delta) < 0.15:
            bounded_delta = 0.2 if raw_delta >= 0 else -0.2
        calibrated_egfr = round(max(5.0, min(130.0, base_egfr + bounded_delta)), 2)
    else:
        # ??/???/??? ?? ?? ??? ?? ?: ?? ?? ?? ??
        model_down = max(0.0, -raw_delta) * day_scale * (0.25 + excess_burden)
        burden_drop = (excess_burden * 4.2) + uacr_penalty + model_down
        calibrated_egfr = round(max(5.0, min(130.0, base_egfr - burden_drop)), 2)

    drop_pct = round((base_egfr - calibrated_egfr) / max(base_egfr, 1.0) * 100.0, 1)
    if calibrated_egfr < 30.0 or (calibrated_egfr < 45.0 and drop_pct >= 20.0) or excess_burden >= 1.2:
        tier = "Hold"
    elif calibrated_egfr < 55.0 or drop_pct >= 10.0 or uacr_mg_g >= 30.0 or excess_burden >= 0.4:
        tier = "Caution"
    else:
        tier = "Safe"

    updated = dict(raw_pred)
    updated["raw_90d_model_egfr"] = round(raw_model_egfr, 2)
    updated["predicted_next_egfr"] = calibrated_egfr
    updated["predicted_drop_pct"] = drop_pct
    updated["decision_tier"] = tier
    return updated


class SupplementSaveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_name: str = Field(default="", max_length=120)
    raw_ocr_text: str = Field(default="", max_length=4096)


class KidneyEvaluateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    patient_features: dict[str, float] = Field(default_factory=dict, max_length=32)
    weight_kg: float = Field(default=68.0, gt=0, allow_inf_nan=False)
    uacr_mg_g: float = Field(default=45.0, ge=0, allow_inf_nan=False)
    drug_tokens: list[str] | None = Field(default=None, max_length=50)
    supplement_ocr_text: str = Field(default="", max_length=4096)
    save_supplement_to_db: bool = False
    meal_nutrition: dict[str, float] | None = None
    excluded_foods: list[str] = Field(default_factory=list)
    pinned_foods: list[str] = Field(default_factory=list)
    use_db_context: bool = True


@router.get("/health", dependencies=[Depends(get_current_member)])
def kidney_cdss_health():
    _demo_bundle()
    return {"status": "demo_ready"}


@router.get("/context")
def get_kidney_cdss_context(member: dict = Depends(get_current_member)):
    _demo_bundle()
    member_id = owned_member_id(member)
    return _load_member_db_context(member_id)


@router.get("/supplements")
def list_member_supplements(member: dict = Depends(get_current_member)):
    _ensure_supplement_table()
    member_id = owned_member_id(member)
    return {"items": _load_member_supplements(member_id)}


@router.post("/supplements")
def save_member_supplement(req: SupplementSaveRequest, member: dict = Depends(get_current_member)):
    _ensure_supplement_table()
    member_id = owned_member_id(member)
    raw_text = req.raw_ocr_text.strip()
    prod_input = req.product_name.strip()
    if not prod_input and not raw_text:
        raise HTTPException(422, "건기식 제품명 또는 영양 성분을 입력해 주세요.")
    parsed = parse_supplement_structured(f"{prod_input} {raw_text}".strip())
    prod_name = prod_input or parsed["product_name"]
    try:
        with closing(get_write_connection()) as conn, conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.member_supplement_profile
                    (member_id, product_name, potassium_mg, phosphorus_mg, sodium_mg, magnesium_mg, protein_g, nephrotoxic_flags, raw_ocr_text)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING supp_id
                """,
                (
                    member_id,
                    prod_name,
                    parsed["potassium_mg"],
                    parsed["phosphorus_mg"],
                    parsed["sodium_mg"],
                    parsed["magnesium_mg"],
                    parsed["protein_g"],
                    parsed["nephrotoxic_flags"],
                    req.raw_ocr_text.strip(),
                ),
            )
            supp_id = cur.fetchone()[0]
    except Exception as exc:
        logger.exception("Failed to save supplement profile")
        raise HTTPException(500, f"건기식 성분 저장 실패: {exc}") from None

    return {"supp_id": supp_id, "parsed": {**parsed, "product_name": prod_name}, "items": _load_member_supplements(member_id)}


@router.delete("/supplements/{supp_id}")
def delete_member_supplement(supp_id: int, member: dict = Depends(get_current_member)):
    _ensure_supplement_table()
    member_id = owned_member_id(member)
    try:
        with closing(get_write_connection()) as conn, conn, conn.cursor() as cur:
            cur.execute(
                "UPDATE public.member_supplement_profile SET is_active = FALSE WHERE member_id = %s AND supp_id = %s",
                (member_id, supp_id),
            )
    except Exception as exc:
        logger.warning("Failed to deactivate supplement: %s", exc)
    return {"items": _load_member_supplements(member_id)}


@router.post("/evaluate")
def evaluate_kidney_cdss(req: KidneyEvaluateRequest, member: dict = Depends(get_current_member)):
    bundle = _demo_bundle()
    member_id = owned_member_id(member)
    try:
        return _evaluate(req, bundle, member_id)
    except HTTPException:
        raise
    except Exception:
        logger.exception("Kidney CDSS demo pipeline failed")
        raise HTTPException(503, "신장·식단 분석을 처리할 수 없어요.") from None


def _evaluate(req: KidneyEvaluateRequest, bundle: Path, member_id: int):
    predictor, dur_engine, diet_optimizer, master_df, reporter, normalizer = _load_engines(bundle)

    if req.save_supplement_to_db and req.supplement_ocr_text.strip():
        save_member_supplement(SupplementSaveRequest(raw_ocr_text=req.supplement_ocr_text), {"member_id": member_id})

    if req.use_db_context:
        db_ctx = _load_member_db_context(member_id)
        base_features = db_ctx["patient_features"]
        effective_drugs = req.drug_tokens if req.drug_tokens is not None else db_ctx["drug_tokens"]
        _db_meal = db_ctx.get("meal_nutrition") or {}
        _req_meal = req.meal_nutrition or {}
        effective_meal = {
            k: round(float(_db_meal.get(k, 0.0)) + float(_req_meal.get(k, 0.0)), 1)
            for k in ("calories_kcal", "protein_g", "sodium_mg", "potassium_mg", "phosphorus_mg")
        }
        saved_supplements = db_ctx["saved_supplements"]
        data_sources = db_ctx["sources"]
    else:
        base_features = dict(DEFAULT_PATIENT_FEATURES)
        effective_drugs = req.drug_tokens if req.drug_tokens is not None else ["메트포르민"]
        effective_meal = req.meal_nutrition if req.meal_nutrition is not None else dict(DEFAULT_MEAL_NUTRITION)
        saved_supplements = []
        data_sources = {"mode": "manual_only"}

    merged_features, combined_supp = _apply_interactive_inputs(
        base_features=base_features,
        drug_tokens=effective_drugs,
        supplement_ocr_text="" if req.save_supplement_to_db else req.supplement_ocr_text,
        saved_supplements=saved_supplements,
        user_overrides=req.patient_features,
    )

    raw_pred = predictor.predict_patient(merged_features)
    _base_egfr_est = float(merged_features.get("baseline_egfr", 60.0))
    _pre_caps = {
        "protein_g": round(req.weight_kg * (0.8 if _base_egfr_est >= 45 else 0.65), 1),
        "sodium_mg": 2000.0,
        "potassium_mg": 2000.0 if _base_egfr_est >= 45 else 1600.0,
        "phosphorus_mg": 800.0 if _base_egfr_est >= 45 else 700.0,
    }
    _pre_consumed = {
        "protein_g": float(effective_meal.get("protein_g", 0.0)) + combined_supp["protein_g"],
        "sodium_mg": float(effective_meal.get("sodium_mg", 0.0)) + combined_supp["sodium_mg"],
        "potassium_mg": float(effective_meal.get("potassium_mg", 0.0)) + combined_supp["potassium_mg"],
        "phosphorus_mg": float(effective_meal.get("phosphorus_mg", 0.0)) + combined_supp["phosphorus_mg"],
    }
    _over_ratios = [
        max(0.0, (_pre_consumed[k] - _pre_caps[k]) / max(_pre_caps[k], 1.0))
        for k in _pre_caps
    ]
    _intake_overload = round(sum(_over_ratios) * 1.5, 3)
    pred = _calibrate_same_day_egfr(
        raw_pred,
        merged_features,
        uacr_mg_g=req.uacr_mg_g,
        has_drugs=len(effective_drugs) > 0,
        has_supps=len(saved_supplements) > 0,
        intake_overload=_intake_overload,
    )
    effective_egfr = float(pred["predicted_next_egfr"])
    decision_tier = str(pred["decision_tier"])

    combined_ocr_summary = (
        f"칼륨 {combined_supp['potassium_mg']}mg 인 {combined_supp['phosphorus_mg']}mg "
        f"나트륨 {combined_supp['sodium_mg']}mg 마그네슘 {combined_supp['magnesium_mg']}mg "
        f"단백질 {combined_supp['protein_g']}g"
    )
    supp_parsed = normalizer.parse_full_supplement_back_label(combined_ocr_summary)
    extra_supp_tokens: list[str] = []
    for s_item in saved_supplements:
        pname = str(s_item.get("product_name") or "").strip()
        rtext = str(s_item.get("raw_ocr_text") or "").strip()
        if pname:
            extra_supp_tokens.append(pname)
        if rtext:
            extra_supp_tokens.extend(
                normalizer.parse_full_supplement_back_label(rtext).get("ingredient_tokens", [])
            )
    if req.supplement_ocr_text.strip() and not req.save_supplement_to_db:
        extra_supp_tokens.extend(
            normalizer.parse_full_supplement_back_label(req.supplement_ocr_text).get("ingredient_tokens", [])
        )
    if extra_supp_tokens:
        supp_parsed["ingredient_tokens"] = list(
            dict.fromkeys(list(supp_parsed.get("ingredient_tokens", [])) + extra_supp_tokens)
        )
    dur_result = dur_engine.evaluate(
        effective_egfr=effective_egfr,
        decision_tier=decision_tier,
        weight_kg=req.weight_kg,
        drug_tokens=effective_drugs,
        supplement_parsed=supp_parsed,
        meal_nutrition=effective_meal,
    )

    alerts = list(dur_result.get("drug_renal_alerts") or [])
    for dur_pair in (dur_result.get("official_dur_pair_alerts") or []):
        alerts.insert(0, {
            "severity": "CONTRAINDICATED (식약처 병용금기)",
            "ingredient": f"식약처 병용금기 ({dur_pair.get('pair', '')})",
            "mechanism": dur_pair.get("detail") or "식약처 고시 병용금기 의약품 조합입니다.",
            "action": "임의로 함께 복용하지 마시고 즉시 의사·약사에게 처방 조정을 요청하세요.",
        })
    if combined_supp["potassium_mg"] >= 400.0:
        alerts.append({
            "severity": "CAUTION (고칼륨 주의)" if combined_supp["potassium_mg"] < 900.0 else "HOLD (고칼륨 위험)",
            "ingredient": f"누적 건기식 칼륨 ({int(combined_supp['potassium_mg'])}mg)",
            "mechanism": "신장 배설 저하 상태에서 건기식 칼륨 누적 시 고칼륨혈증 및 부정맥 위험 상승",
            "action": "칼륨 보충제 중단 권장 및 1일 식이 칼륨 잔여 예산 자동 차감 적용",
        })
    if combined_supp["phosphorus_mg"] >= 300.0:
        alerts.append({
            "severity": "CAUTION (고인산 주의)",
            "ingredient": f"누적 건기식 인 ({int(combined_supp['phosphorus_mg'])}mg)",
            "mechanism": "신장 기능 저하 시 무기인 축적으로 혈관 석회화 및 이차성 부갑상선항진증 위험 증가",
            "action": "인 함유 영양제 제한 및 식이 인 허용 잔량 차감 적용",
        })
    dur_result["drug_renal_alerts"] = alerts

    daily_caps = {
        "protein_g": round(req.weight_kg * (0.8 if effective_egfr >= 45 else 0.65), 1),
        "sodium_mg": 2000.0,
        "potassium_mg": 2000.0 if effective_egfr >= 45 else 1600.0,
        "phosphorus_mg": 800.0 if effective_egfr >= 45 else 700.0,
    }
    consumed_so_far = {
        "protein_g": round(float(effective_meal.get("protein_g", 0.0)) + combined_supp["protein_g"], 1),
        "sodium_mg": round(float(effective_meal.get("sodium_mg", 0.0)) + combined_supp["sodium_mg"], 1),
        "potassium_mg": round(float(effective_meal.get("potassium_mg", 0.0)) + combined_supp["potassium_mg"], 1),
        "phosphorus_mg": round(float(effective_meal.get("phosphorus_mg", 0.0)) + combined_supp["phosphorus_mg"], 1),
    }
    remaining_budget = {
        k: round(max(0.0, daily_caps[k] - consumed_so_far[k]), 1)
        for k in daily_caps
    }
    dur_result["remaining_nutrition_budget_for_milp"] = remaining_budget

    filtered_df = master_df.copy()
    name_col = next((c for c in ("food_name", "name", "???") if c in filtered_df.columns), None)
    if name_col:
        filtered_df = filtered_df[~filtered_df[name_col].astype(str).str.contains("????|??", na=False)]
    if "potassium_mg" in filtered_df.columns:
        filtered_df = filtered_df[filtered_df["potassium_mg"].fillna(0) <= 1000.0]
    if "sodium_mg" in filtered_df.columns:
        filtered_df = filtered_df[filtered_df["sodium_mg"].fillna(0) <= 1500.0]

    _logged_meals = int(db_ctx.get("meal_count", 0)) if req.use_db_context else 0
    _rem_meals = max(1, 3 - min(2, _logged_meals))
    _meal_ratio = round(1.0 / _rem_meals, 3)
    meal_remaining_budget = {
        k: round(remaining_budget[k] * _meal_ratio, 1)
        for k in remaining_budget
    }

    if name_col and "??" in filtered_df[name_col].astype(str).str.cat(sep=" "):
        # ???? ??? ?? ?? ?? 2?? ??? ?? ? ?? ? ?? ?? ?? ???
        _is_mush = filtered_df[name_col].astype(str).str.contains("??", na=False)
        _mush_keep = filtered_df[_is_mush].sort_values("potassium_mg").head(2).index if "potassium_mg" in filtered_df.columns else filtered_df[_is_mush].head(2).index
        filtered_df = filtered_df[(~_is_mush) | (filtered_df.index.isin(_mush_keep))]

    diet_result = diet_optimizer.optimize_meal_sets(
        master_df=filtered_df,
        remaining_budget=meal_remaining_budget,
        num_sets=3,
        excluded_foods=req.excluded_foods,
        pinned_foods=req.pinned_foods,
    )
    # ?? ?? ? ??(??)? 130g ???? ?????? ??? ?? ?? 130g ???? ?? ??
    for _mset in (diet_result.get("meal_sets") or []):
        for _item in (_mset.get("items") or []):
            _fname = str(_item.get("food_name") or _item.get("name") or "")
            _grams = float(_item.get("grams") or _item.get("serving_g") or 0)
            if "?" in _fname and 0 < _grams < 130:
                _scale = round(130.0 / _grams, 2)
                _item["grams"] = 130
                if "serving_g" in _item:
                    _item["serving_g"] = 130
                for _nk in ("calories_kcal", "kcal", "protein_g", "sodium_mg", "potassium_mg", "phosphorus_mg"):
                    if _nk in _item and _item[_nk] is not None:
                        _item[_nk] = round(float(_item[_nk]) * _scale, 1)

    report_result = reporter.generate_reports(
        dur_data=dur_result,
        diet_data=diet_result,
        enable_remote_llm=False,
    )

    retention_ratio = min(1.0, effective_egfr / max(float(merged_features["baseline_egfr"]), 1.0))
    burden_headroom = max(0.0, min(1.0, (1.8 - float(merged_features["total_renal_burden_index"])) / 1.8))
    daily_renal_reserve_pct = round((retention_ratio * 0.6 + burden_headroom * 0.4) * 100.0, 1)

    return {
        "prediction": pred,
        "dur": dur_result,
        "diet": diet_result,
        "reports": report_result,
        "applied_features": merged_features,
        "supplement_summary": combined_supp,
        "saved_supplements": saved_supplements,
        "daily_budget": {
            "caps": daily_caps,
            "consumed": consumed_so_far,
            "remaining": remaining_budget,
            "daily_renal_reserve_pct": daily_renal_reserve_pct,
        },
        "uacr_mg_g": req.uacr_mg_g,
        "data_sources": data_sources,
    }

class KidneyMealLogRequest(BaseModel):
    meal_label: str = Field(default="?? ?? ??")
    calories_kcal: float = 0.0
    protein_g: float = 0.0
    sodium_mg: float = 0.0
    potassium_mg: float = 0.0
    phosphorus_mg: float = 0.0
    meal_type: str = Field(default="dinner", max_length=24)


def _load_today_meals(member_id: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    try:
        with closing(get_connection()) as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, food_name, meal_type,
                       COALESCE(calories_kcal, 0)::float,
                       COALESCE(protein_g, 0)::float,
                       COALESCE(sodium_mg, 0)::float,
                       COALESCE(potassium_mg, 0)::float,
                       COALESCE(phosphorus_mg, 0)::float,
                       created_at
                FROM public.diet_intake_log
                WHERE member_id = %s AND intake_date = CURRENT_DATE
                ORDER BY created_at DESC, id DESC
                LIMIT 30
                """,
                (member_id,),
            )
            for r in cur.fetchall():
                rows.append({
                    "log_id": int(r[0]),
                    "food_name": str(r[1] or ""),
                    "meal_type": str(r[2] or "dinner"),
                    "calories_kcal": float(r[3] or 0.0),
                    "protein_g": float(r[4] or 0.0),
                    "sodium_mg": float(r[5] or 0.0),
                    "potassium_mg": float(r[6] or 0.0),
                    "phosphorus_mg": float(r[7] or 0.0),
                    "created_at": r[8].isoformat() if r[8] else None,
                })
    except Exception as exc:
        logger.warning("Failed to load today meals: %s", exc)
    return rows


@router.get("/meals/today")
def list_today_kidney_meals(current_member: dict[str, Any] = Depends(get_current_member)):
    member_id = owned_member_id(current_member)
    return {"items": _load_today_meals(member_id)}


@router.delete("/meals/{log_id}")
def delete_today_kidney_meal(log_id: int, current_member: dict[str, Any] = Depends(get_current_member)):
    member_id = owned_member_id(current_member)
    conn = get_write_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM public.diet_intake_log WHERE id = %s AND member_id = %s AND intake_date = CURRENT_DATE",
                (log_id, member_id),
            )
        conn.commit()
        return {"status": "ok", "items": _load_today_meals(member_id)}
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail=f"식단 기록 삭제 실패: {exc}") from None
    finally:
        conn.close()


@router.post("/meals/log")
def log_kidney_recommended_meal(
    req: KidneyMealLogRequest,
    current_member: dict[str, Any] = Depends(get_current_member),
):
    member_id = owned_member_id(current_member)
    raw_meal = str(getattr(req, "meal_type", "") or "").strip().lower()
    meal_map = {
        "breakfast": "breakfast",
        "아침": "breakfast",
        "lunch": "lunch",
        "점심": "lunch",
        "dinner": "dinner",
        "저녁": "dinner",
        "snack": "snack",
        "간식": "snack",
    }
    meal_type = meal_map.get(raw_meal, "dinner")
    conn = get_write_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO public.diet_intake_log
                    (member_id, food_name, meal_type, calories_kcal, protein_g, sodium_mg, potassium_mg, phosphorus_mg, intake_date, created_at)
                VALUES
                    (%s, %s, %s, %s, %s, %s, %s, %s, CURRENT_DATE, NOW())
                """,
                (
                    member_id,
                    req.meal_label,
                    meal_type,
                    req.calories_kcal,
                    req.protein_g,
                    req.sodium_mg,
                    req.potassium_mg,
                    req.phosphorus_mg,
                ),
            )
        conn.commit()
        return {"status": "ok", "logged": req.meal_label, "meal_type": meal_type, "items": _load_today_meals(member_id)}
    except Exception as exc:
        conn.rollback()
        raise HTTPException(status_code=500, detail=f"식단 DB 기록 실패: {exc}") from None
    finally:
        conn.close()
