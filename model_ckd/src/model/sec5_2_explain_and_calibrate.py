import os
import json
import numpy as np
import pandas as pd
import shap
from sklearn.ensemble import HistGradientBoostingRegressor, HistGradientBoostingClassifier
from sklearn.metrics import precision_score, recall_score, f1_score, confusion_matrix

os.makedirs("data/processed/models_5_2", exist_ok=True)

# 1. 데이터 로드 및 병합
mart = pd.read_csv("data/processed/stats_validation/mart_for_r.csv")
oof = pd.read_csv("data/processed/models_5_1/sec5_1_oof_predictions.csv")

features = [
    "delta_t_days", "baseline_egfr",
    "f1_glycemic_cv", "f2_glycemic_iauc", "f3_tir_out_rate",
    "f4_drug_pk_load", "f5_oct2_nsaid_score", "f6_sodium_excess",
    "f7_potassium_load", "f8_protein_phos_load", "f9_hemodynamic_load",
    "total_renal_burden_index"
]

df = pd.concat([mart[features + ["visit_window", "split_role"]], oof], axis=1)

# 2. PatchTST 예측 구조에 대한 Surrogate SHAP 설명기 (환자별/전역 기여도 산출)
X = df[features].fillna(0)
surrogate_cls = HistGradientBoostingClassifier(max_depth=4, random_state=42)
surrogate_cls.fit(X, df["pred_prob_PatchTST"] >= 0.5)

explainer = shap.TreeExplainer(surrogate_cls)
shap_vals = explainer.shap_values(X)
if isinstance(shap_vals, list):
    shap_vals = shap_vals[1]

global_shap = pd.DataFrame({
    "feature": features,
    "mean_abs_shap": np.abs(shap_vals).mean(axis=0),
    "mean_signed_shap": shap_vals.mean(axis=0)
}).sort_values("mean_abs_shap", ascending=False)
global_shap.to_csv("data/processed/models_5_2/sec5_2_global_shap.csv", index=False)

# 환자별 Top-2 위험 요인 추출
top_reasons = []
for i in range(len(X)):
    row_s = shap_vals[i]
    top_idx = np.argsort(row_s)[::-1][:2]
    reasons = [f"{features[idx]}(+{row_s[idx]:.3f})" for idx in top_idx if row_s[idx] > 0]
    top_reasons.append(", ".join(reasons) if reasons else "특이 위험요인 없음")
df["top_risk_factors_shap"] = top_reasons

# 3. 임상 예외 보정 (Safety Gate: 초기 혈역학/약물 일시 Dip vs 실제 대사성 악화 분리)
pred_drop_pct = (df["baseline_egfr"] - df["pred_egfr_PatchTST"]) / df["baseline_egfr"].clip(lower=1.0)
q75_f9 = df["f9_hemodynamic_load"].quantile(0.75)
q75_f5 = df["f5_oct2_nsaid_score"].quantile(0.75)
med_f1 = df["f1_glycemic_cv"].median()
med_f3 = df["f3_tir_out_rate"].median()
med_f6 = df["f6_sodium_excess"].median()

is_transient_dip_candidate = (
    (pred_drop_pct >= 0.08) & (pred_drop_pct <= 0.25) &
    ((df["f9_hemodynamic_load"] >= q75_f9) | (df["f5_oct2_nsaid_score"] >= q75_f5)) &
    (df["f1_glycemic_cv"] <= med_f1) &
    (df["f3_tir_out_rate"] <= med_f3) &
    (df["f6_sodium_excess"] <= med_f6)
)
df["transient_dip_flag"] = is_transient_dip_candidate.astype(int)

# 보정된 최종 위험 확률
df["calibrated_risk_prob"] = np.where(
    df["transient_dip_flag"] == 1,
    df["pred_prob_PatchTST"] * 0.75,
    df["pred_prob_PatchTST"]
)

# 4. 3단계 임상 의사결정 신호등 (Safe / Caution / Hold) 임계값 검증
def assign_tier(p):
    if p >= 0.65:
        return "Hold (내원 권고)"
    elif p >= 0.35:
        return "Caution (식단 개입)"
    else:
        return "Safe (정상 유지)"

df["decision_tier_raw"] = df["pred_prob_PatchTST"].apply(assign_tier)
df["decision_tier_calibrated"] = df["calibrated_risk_prob"].apply(assign_tier)

# 검증 지표 출력
y_true = df["target_rapid_decline"].values
y_pred_raw = (df["pred_prob_PatchTST"] >= 0.65).astype(int)
y_pred_cal = (df["calibrated_risk_prob"] >= 0.65).astype(int)

print("=" * 72)
print("[FIT-IF 5.2] SHAP 원인 분석 & 약물·혈역학 예외 보정 & 신호등 임계값 검증")
print("=" * 72)
print("\n1. 전역 SHAP 피처 기여도 TOP 6 (PatchTST 예측 설명):")
print(global_shap.head(6).to_string(index=False))

print(f"\n2. 일시적 혈역학/약물 Dip 예외 보정(Safety Gate) 탐지 건수: {df['transient_dip_flag'].sum()}건 / {len(df)}건")
print(f"   - 보정 전 Hold(>=0.65) Precision: {precision_score(y_true, y_pred_raw):.4f} | Recall: {recall_score(y_true, y_pred_raw):.4f} | F1: {f1_score(y_true, y_pred_raw):.4f}")
print(f"   - 보정 후 Hold(>=0.65) Precision: {precision_score(y_true, y_pred_cal):.4f} | Recall: {recall_score(y_true, y_pred_cal):.4f} | F1: {f1_score(y_true, y_pred_cal):.4f}")

print("\n3. 3단계 임상 신호등(Safe / Caution / Hold) 분포 및 실제 급락 발생률:")
summary = df.groupby("decision_tier_calibrated").agg(
    건수=("target_rapid_decline", "count"),
    비율_pct=("target_rapid_decline", lambda x: round(len(x) / len(df) * 100, 1)),
    실제_급락_발생률_pct=("target_rapid_decline", lambda x: round(x.mean() * 100, 1)),
    평균_추정_eGFR=("pred_egfr_PatchTST", lambda x: round(x.mean(), 1))
)
print(summary.to_string())

# 결과 저장
out_cols = [
    "dataset_source", "pseudo_code", "delta_t_days", "baseline_egfr",
    "target_next_egfr", "pred_egfr_PatchTST", "target_rapid_decline",
    "pred_prob_PatchTST", "transient_dip_flag", "calibrated_risk_prob",
    "decision_tier_calibrated", "top_risk_factors_shap"
]
df[out_cols].to_csv("data/processed/models_5_2/sec5_2_calibrated_decisions.csv", index=False)
print("\n[완료] 5.2 결과 저장 완료: data/processed/models_5_2/")