import os
import warnings
import numpy as np
import pandas as pd
from scipy import stats
import statsmodels.api as sm
import statsmodels.formula.api as smf
from statsmodels.stats.outliers_influence import variance_inflation_factor
import matplotlib.pyplot as plt

warnings.filterwarnings("ignore")

FEATURES_9 = [
    "f1_glycemic_cv",
    "f2_glycemic_iauc",
    "f3_tir_out_rate",
    "f4_drug_pk_load",
    "f5_oct2_nsaid_score",
    "f6_sodium_excess",
    "f7_potassium_load",
    "f8_protein_phos_load",
    "f9_hemodynamic_load",
]


def run_statistical_validation(
    mart_path: str = "data/processed/renal_9_burden_mart.parquet",
    out_dir: str = "data/processed/stats_validation",
):
    os.makedirs(out_dir, exist_ok=True)
    df = pd.read_parquet(mart_path)

    # R 교차 검증용 CSV 브릿지 파일 저장
    r_csv_path = os.path.join(out_dir, "mart_for_r.csv")
    df.to_csv(r_csv_path, index=False, encoding="utf-8-sig")

    print("=" * 80)
    print(" [FIT-IF 4.5 - Python] 신장 9대 대사부하 피처 통계적 타당성 및 영향력 검증")
    print("=" * 80)
    print(f"전체 마트 로드: {len(df):,}행 | 종단 추적(target 보유) 샘플: {df['target_next_egfr'].notna().sum():,}행")

    # 1) 코호트 집단 간 비모수 비교 (Kruskal-Wallis H-test)
    kw_rows = []
    cohorts = df["dataset_source"].unique()
    for col in FEATURES_9 + ["total_renal_burden_index"]:
        groups = [df.loc[df["dataset_source"] == c, col].dropna().values for c in cohorts]
        h_stat, p_val = stats.kruskal(*groups)
        medians = {c: round(float(np.median(g)), 3) for c, g in zip(cohorts, groups)}
        kw_rows.append({
            "feature": col,
            **{f"median_{c}": medians[c] for c in cohorts},
            "kruskal_H": round(float(h_stat), 2),
            "p_value": f"{p_val:.2e}" if p_val < 0.001 else round(float(p_val), 4),
            "significant": "Yes (p<0.05)" if p_val < 0.05 else "No",
        })
    kw_df = pd.DataFrame(kw_rows)
    kw_df.to_csv(os.path.join(out_dir, "1_kruskal_cohort_comparison.csv"), index=False, encoding="utf-8-sig")
    print("\n[1] 코호트별 분포 차이 검증 (Kruskal-Wallis 비모수 검정):")
    print(kw_df.to_string(index=False))

    # 2) 종단 추적 데이터 대상 Spearman 순위 상관분석
    long_df = df[df["target_next_egfr"].notna()].copy()
    long_df["egfr_change"] = long_df["target_next_egfr"] - long_df["baseline_egfr"]

    corr_rows = []
    for col in FEATURES_9 + ["total_renal_burden_index", "delta_t_days"]:
        sub = long_df[[col, "target_next_egfr", "egfr_change"]].dropna()
        rho_next, p_next = stats.spearmanr(sub[col], sub["target_next_egfr"])
        rho_chg, p_chg = stats.spearmanr(sub[col], sub["egfr_change"])
        corr_rows.append({
            "feature": col,
            "rho_next_egfr": round(float(rho_next), 4),
            "p_next_egfr": f"{p_next:.2e}" if p_next < 0.001 else round(float(p_next), 4),
            "rho_egfr_change": round(float(rho_chg), 4),
            "p_egfr_change": f"{p_chg:.2e}" if p_chg < 0.001 else round(float(p_chg), 4),
        })
    corr_df = pd.DataFrame(corr_rows)
    corr_df.to_csv(os.path.join(out_dir, "2_spearman_correlation.csv"), index=False, encoding="utf-8-sig")
    print("\n[2] 실제 신기능(eGFR) 변화와의 비모수 상관성 (Spearman rho):")
    print(corr_df.to_string(index=False))

    # 3) 다중공선성(VIF < 5) 스크리닝
    X_raw = long_df[FEATURES_9].dropna()
    varying_cols = [c for c in FEATURES_9 if X_raw[c].std() > 1e-8]
    X_vif = sm.add_constant(X_raw[varying_cols])

    vif_rows = []
    for idx, col in enumerate(X_vif.columns):
        if col == "const":
            continue
        vif_val = float(variance_inflation_factor(X_vif.values, idx))
        vif_rows.append({
            "feature": col,
            "VIF": round(vif_val, 3),
            "status": "PASS (< 5)" if vif_val < 5.0 else ("MODERATE (5~10)" if vif_val < 10.0 else "HIGH (>= 10)"),
        })
    vif_df = pd.DataFrame(vif_rows)
    vif_df.to_csv(os.path.join(out_dir, "3_vif_multicollinearity.csv"), index=False, encoding="utf-8-sig")
    print("\n[3] 독립 변수 간 다중공선성 검증 (VIF < 5 기준):")
    print(vif_df.to_string(index=False))

    # 4) 교란변수 보정 종단 선형혼합모형(LMM) & 급락 위험 Odds Ratio
    model_df = long_df.dropna(
        subset=["target_next_egfr", "target_rapid_decline", "baseline_egfr", "delta_t_days", "total_renal_burden_index"]
    ).copy()

    z_target_cols = [
        "total_renal_burden_index",
        "baseline_egfr",
        "delta_t_days",
        "f4_drug_pk_load",
        "f5_oct2_nsaid_score",
        "f7_potassium_load",
        "f9_hemodynamic_load",
    ]
    for c in z_target_cols:
        s = model_df[c].std()
        model_df[f"{c}_z"] = (model_df[c] - model_df[c].mean()) / (s if s > 1e-8 else 1.0)

    lmm = smf.mixedlm(
        "target_next_egfr ~ baseline_egfr + delta_t_days + total_renal_burden_index_z",
        data=model_df,
        groups=model_df["pseudo_code"],
    ).fit(reml=False)

    lmm_summary = pd.DataFrame({
        "term": lmm.params.index,
        "coef_beta": lmm.params.values.round(4),
        "std_err": lmm.bse.values.round(4),
        "z_value": lmm.tvalues.values.round(3),
        "p_value": [f"{p:.2e}" if p < 0.001 else round(float(p), 4) for p in lmm.pvalues.values],
    })
    lmm_summary.to_csv(os.path.join(out_dir, "4a_lmm_longitudinal_result.csv"), index=False, encoding="utf-8-sig")
    print("\n[4-A] 종단 선형혼합모형(LMM, 환자 반복측정 보정) 회귀 결과:")
    print(lmm_summary.to_string(index=False))

    logit_cols = [
        "baseline_egfr_z",
        "delta_t_days_z",
        "f4_drug_pk_load_z",
        "f5_oct2_nsaid_score_z",
        "f7_potassium_load_z",
        "f9_hemodynamic_load_z",
    ]
    X_logit = sm.add_constant(model_df[logit_cols])
    y_logit = model_df["target_rapid_decline"].astype(int)
    logit_res = sm.Logit(y_logit, X_logit).fit(disp=False)

    conf = logit_res.conf_int()
    or_df = pd.DataFrame({
        "term": logit_res.params.index,
        "Odds_Ratio": np.exp(logit_res.params).round(3),
        "CI_95_lower": np.exp(conf[0]).round(3),
        "CI_95_upper": np.exp(conf[1]).round(3),
        "p_value": [f"{p:.2e}" if p < 0.001 else round(float(p), 4) for p in logit_res.pvalues],
    })
    or_df.to_csv(os.path.join(out_dir, "4b_logistic_odds_ratio.csv"), index=False, encoding="utf-8-sig")
    print("\n[4-B] 교란변수 보정 신기능 급락 위험비 (Odds Ratio, 1 SD 증가당):")
    print(or_df.to_string(index=False))

    # 5) 발표 PPT용 차트 저장
    fig, axes = plt.subplots(1, 2, figsize=(13, 5))
    plot_corr = corr_df[corr_df["feature"] != "delta_t_days"].copy()
    colors = ["#d9534f" if v < 0 else "#2b5c8f" for v in plot_corr["rho_next_egfr"]]
    axes[0].barh(plot_corr["feature"], plot_corr["rho_next_egfr"], color=colors)
    axes[0].axvline(0, color="black", linewidth=0.8)
    axes[0].set_title("Spearman Correlation with Future eGFR")
    axes[0].set_xlabel("Spearman rho (negative = eGFR decline)")
    axes[0].invert_yaxis()

    plot_or = or_df[or_df["term"] != "const"].copy()
    y_pos = np.arange(len(plot_or))
    axes[1].errorbar(
        plot_or["Odds_Ratio"],
        y_pos,
        xerr=[plot_or["Odds_Ratio"] - plot_or["CI_95_lower"], plot_or["CI_95_upper"] - plot_or["Odds_Ratio"]],
        fmt="o",
        color="#1f77b4",
        ecolor="#1f77b4",
        capsize=4,
    )
    axes[1].axvline(1.0, color="red", linestyle="--", linewidth=1)
    axes[1].set_yticks(y_pos)
    axes[1].set_yticklabels(plot_or["term"])
    axes[1].set_title("Adjusted Odds Ratio for Rapid eGFR Decline (95% CI)")
    axes[1].set_xlabel("Odds Ratio (per 1 SD increase)")
    axes[1].invert_yaxis()

    plt.tight_layout()
    fig_path = os.path.join(out_dir, "fig_4_5_statistical_validation.png")
    plt.savefig(fig_path, dpi=200)
    plt.close()
    print(f"\n[완료] Python 결과표 + R 연동용 CSV({r_csv_path}) 저장 완료!")


if __name__ == "__main__":
    run_statistical_validation()