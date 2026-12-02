# [FIT-IF 4.5 - R] 신장 9대 대사부하 피처 통계적 타당성 교차 검증 (Windows WDAC 무충돌 내장 엔진 버전)
suppressPackageStartupMessages({
  library(nlme)
})

mart_path <- "data/processed/stats_validation/mart_for_r.csv"
out_dir   <- "data/processed/stats_validation"

df <- read.csv(mart_path, fileEncoding = "UTF-8-BOM")
cat("================================================================================\n")
cat(" [FIT-IF 4.5 - R] 신장 9대 대사부하 피처 통계적 타당성 교차 검증\n")
cat("================================================================================\n")
cat(sprintf("전체 마트 로드: %d행 | 종단 추적(target 보유) 샘플: %d행\n",
            nrow(df), sum(!is.na(df$target_next_egfr))))

features_9 <- c(
  "f1_glycemic_cv", "f2_glycemic_iauc", "f3_tir_out_rate",
  "f4_drug_pk_load", "f5_oct2_nsaid_score",
  "f6_sodium_excess", "f7_potassium_load", "f8_protein_phos_load",
  "f9_hemodynamic_load"
)

# 1) 코호트 집단 간 비모수 비교 (Kruskal-Wallis H-test)
kw_res <- do.call(rbind, lapply(c(features_9, "total_renal_burden_index"), function(col) {
  kt <- kruskal.test(as.formula(paste(col, "~ dataset_source")), data = df)
  data.frame(
    feature = col,
    kruskal_H = round(as.numeric(kt$statistic), 2),
    p_value = ifelse(kt$p.value < 0.001, formatC(kt$p.value, format = "e", digits = 2), round(kt$p.value, 4)),
    significant = ifelse(kt$p.value < 0.05, "Yes (p<0.05)", "No")
  )
}))

cat("\n[1] R 코호트별 분포 차이 검증 (Kruskal-Wallis):\n")
print(kw_res, row.names = FALSE)
write.csv(kw_res, file.path(out_dir, "R_1_kruskal_test.csv"), row.names = FALSE)

# 2) 종단 데이터 Spearman 상관분석
long_df <- subset(df, !is.na(target_next_egfr))
long_df$egfr_change <- long_df$target_next_egfr - long_df$baseline_egfr

corr_res <- do.call(rbind, lapply(c(features_9, "total_renal_burden_index", "delta_t_days"), function(col) {
  r_next <- cor.test(long_df[[col]], long_df$target_next_egfr, method = "spearman", exact = FALSE)
  r_chg  <- cor.test(long_df[[col]], long_df$egfr_change, method = "spearman", exact = FALSE)
  data.frame(
    feature = col,
    rho_next_egfr = round(as.numeric(r_next$estimate), 4),
    rho_egfr_change = round(as.numeric(r_chg$estimate), 4)
  )
}))

cat("\n[2] R 미래 신기능(eGFR) Spearman 상관성:\n")
print(corr_res, row.names = FALSE)
write.csv(corr_res, file.path(out_dir, "R_2_spearman_correlation.csv"), row.names = FALSE)

# 3) 독립 변수 다중공선성 검증 (VIF = 1 / (1 - R^2))
indep_cols <- c("baseline_egfr", "delta_t_days", "f4_drug_pk_load", "f5_oct2_nsaid_score", "f9_hemodynamic_load")
vif_df <- do.call(rbind, lapply(indep_cols, function(target_col) {
  others <- setdiff(indep_cols, target_col)
  r2 <- summary(lm(as.formula(paste(target_col, "~", paste(others, collapse = " + "))), data = long_df))$r.squared
  vif_val <- 1 / (1 - r2)
  data.frame(
    feature = target_col,
    VIF = round(vif_val, 3),
    status = ifelse(vif_val < 5.0, "PASS (< 5)", "HIGH (>= 5)")
  )
}))

cat("\n[3] R 독립 피처군 다중공선성 검증 (VIF < 5):\n")
print(vif_df, row.names = FALSE)
write.csv(vif_df, file.path(out_dir, "R_3_vif_check.csv"), row.names = FALSE)

# 4-A) 선형혼합효과모형 (nlme::lme, 환자 랜덤 절편)
model_df <- subset(long_df, !is.na(target_rapid_decline) & !is.na(baseline_egfr) & !is.na(delta_t_days))
model_df$total_renal_burden_index_z <- as.numeric(scale(model_df$total_renal_burden_index))
model_df$baseline_egfr_z            <- as.numeric(scale(model_df$baseline_egfr))
model_df$delta_t_days_z             <- as.numeric(scale(model_df$delta_t_days))
model_df$f4_drug_pk_load_z          <- as.numeric(scale(model_df$f4_drug_pk_load))
model_df$f5_oct2_nsaid_score_z      <- as.numeric(scale(model_df$f5_oct2_nsaid_score))
model_df$f7_potassium_load_z        <- as.numeric(scale(model_df$f7_potassium_load))
model_df$f9_hemodynamic_load_z      <- as.numeric(scale(model_df$f9_hemodynamic_load))

lmm_fit <- nlme::lme(
  fixed = target_next_egfr ~ baseline_egfr + delta_t_days + total_renal_burden_index_z,
  random = ~ 1 | pseudo_code,
  data = model_df,
  method = "ML"
)
tt <- summary(lmm_fit)$tTable
lmm_coef <- data.frame(
  term = rownames(tt),
  Estimate = round(tt[, "Value"], 4),
  Std_Error = round(tt[, "Std.Error"], 4),
  t_value = round(tt[, "t-value"], 4),
  p_value = ifelse(tt[, "p-value"] < 0.001, formatC(tt[, "p-value"], format = "e", digits = 2), round(tt[, "p-value"], 4))
)

cat("\n[4-A] R 선형혼합모형 (nlme::lme) 결과:\n")
print(lmm_coef, row.names = FALSE)
write.csv(lmm_coef, file.path(out_dir, "R_4a_lmm_result.csv"), row.names = FALSE)

# 4-B) 신기능 급락 위험비 (Odds Ratio, 95% CI)
glm_fit <- glm(
  target_rapid_decline ~ baseline_egfr_z + delta_t_days_z + f4_drug_pk_load_z + f5_oct2_nsaid_score_z + f7_potassium_load_z + f9_hemodynamic_load_z,
  data = model_df,
  family = binomial(link = "logit")
)
or_vals <- exp(coef(glm_fit))
ci_vals <- exp(confint.default(glm_fit))
or_df <- data.frame(
  term = names(or_vals),
  Odds_Ratio = round(or_vals, 3),
  CI_95_lower = round(ci_vals[, 1], 3),
  CI_95_upper = round(ci_vals[, 2], 3),
  p_value = ifelse(summary(glm_fit)$coefficients[, 4] < 0.001,
                   formatC(summary(glm_fit)$coefficients[, 4], format = "e", digits = 2),
                   round(summary(glm_fit)$coefficients[, 4], 4))
)

cat("\n[4-B] R 신기능 급락 위험비 (Odds Ratio, 1 SD 증가당):\n")
print(or_df, row.names = FALSE)
write.csv(or_df, file.path(out_dir, "R_4b_logistic_odds_ratio.csv"), row.names = FALSE)

cat("\n[완료] R 4.5 교차 검증 완료!\n")