import os
import numpy as np
import pandas as pd
from base_etl import BaseETL


class HemodynamicCohortETL(BaseETL):
    """
    [FIT-IF 4.3 - Step 5]
    CKD-ROUTE 종단 임상 데이터(ROUTE_proteinuria_dataset.xlsx) 및 NHANES/KNHANES 기저 활력징후에서
    1) 9번째 대사부하 피처: 혈류역학·체액 압력 부하(f9_hemodynamic_load)
    2) 가변 외래 공백기(delta_t_days: 180일~1095일)
    3) 예측 정답 라벨(target_next_egfr, target_rapid_decline)
    을 산출하여 스테이징 Parquet에 적재
    """

    def __init__(
        self,
        ckd_route_path: str = "data/raw/ckd_route/ROUTE_proteinuria_dataset.xlsx",
        nhanes_csv_path: str = "data/raw/nhanes/CKD_NHANES_2021_2023.csv",
        knhanes_sas_path: str = "data/raw/knhanes/hn24_all.sas7bdat",
        manifest_parquet: str = "data/processed/etl_stage/cohort_manifest_cohort_split_manifest.parquet",
        db_mode: str = "local",):
        super().__init__(
            source_name="HEMO_F9_TARGET",
            target_table="hemodynamic_cohort_stage",
            db_mode=db_mode,
        )
        self.ckd_route_path = ckd_route_path
        self.nhanes_csv_path = nhanes_csv_path
        self.knhanes_sas_path = knhanes_sas_path
        self.manifest_parquet = manifest_parquet

    @staticmethod
    def calc_f9_hemodynamic(sbp: pd.Series, bmi: pd.Series, upcr: pd.Series = None) -> pd.Series:
        """
        f9_hemodynamic_load 계산 공식:
        - 수축기혈압(SBP) 120 mmHg 초과 압력 부하 + BMI 23.0 초과 체액·과여과 부하 + 단백뇨(UPCR) 가중
        """
        sbp_clean = pd.to_numeric(sbp, errors="coerce").fillna(125.0).clip(lower=70.0, upper=250.0)
        bmi_clean = pd.to_numeric(bmi, errors="coerce").fillna(24.0).clip(lower=13.0, upper=60.0)

        sbp_load = np.maximum(sbp_clean - 120.0, 0.0) / 20.0
        bmi_load = np.maximum(bmi_clean - 23.0, 0.0) / 5.0

        if upcr is not None:
            upcr_clean = pd.to_numeric(upcr, errors="coerce").fillna(0.5).clip(lower=0.0, upper=20.0)
            proteinuria_factor = 1.0 + np.log1p(upcr_clean) * 0.25
        else:
            proteinuria_factor = 1.0

        return ((0.65 * sbp_load + 0.35 * bmi_load) * proteinuria_factor).round(3)

    def extract(self) -> pd.DataFrame:
        rows = []

        # 1) CKD-ROUTE 종단 추적 데이터 (가변 외래 공백기 Δt 및 실측 추적 eGFR 추출)
        if os.path.exists(self.ckd_route_path):
            ckd = pd.read_excel(self.ckd_route_path)
            ckd.columns = [str(c).strip() for c in ckd.columns]
            self.logger.info(f"CKD-ROUTE 종단 데이터 로드 완료: {len(ckd):,}명")

            f9_series = self.calc_f9_hemodynamic(ckd.get("SBP"), ckd.get("BMI"), ckd.get("UPCR"))
            base_egfr = pd.to_numeric(ckd.get("eGFR(0M)", ckd.get("eGFR")), errors="coerce")
            rrt_flag = pd.to_numeric(ckd.get("RRT"), errors="coerce").fillna(0)
            prog_flag = pd.to_numeric(ckd.get("CKD progression"), errors="coerce").fillna(0)

            # 추적 방문 시점별(6M, 12M, 18M, 24M, 30M, 36M) 가변 공백기(Δt) 구간 생성
            visit_specs = [
                (6, 182.5, "eGFR(6M)", "50%eGFR_reached(6M)"),
                (12, 365.0, "eGFR(12M)", "50%eGFR_reached(12M)"),
                (18, 547.5, "eGFR(18M)", "50%eGFR1_reached(18M)"),
                (24, 730.0, "eGFR(24M)", "50%eGFR_reached(24M)"),
                (30, 912.5, "eGFR(30M)", "50%eGFR_reached(30M)"),
                (36, 1095.0, "eGFR(36M)", "50%eGFR_reached(36M)"),
            ]

            for idx, r in ckd.iterrows():
                pid = str(r["ID"]).strip()
                b_egfr = base_egfr.iloc[idx]
                f9_val = f9_series.iloc[idx]
                sbp_val = pd.to_numeric(r.get("SBP"), errors="coerce")
                bmi_val = pd.to_numeric(r.get("BMI"), errors="coerce")

                valid_visits = 0
                for months, days, egfr_col, reach_col in visit_specs:
                    if egfr_col in ckd.columns and pd.notna(r[egfr_col]):
                        next_egfr = float(pd.to_numeric(r[egfr_col], errors="coerce"))
                        reached_50 = int(pd.to_numeric(r.get(reach_col, 0), errors="coerce") or 0)
                        rapid = 1 if (reached_50 == 1 or rrt_flag.iloc[idx] == 1 or (pd.notna(b_egfr) and next_egfr <= b_egfr * 0.5)) else 0
                        rows.append({
                            "dataset_source": "DRYAD_CKD_ROUTE",
                            "pseudo_code": pid,
                            "visit_window": f"{months}M",
                            "delta_t_days": days,
                            "baseline_egfr": round(float(b_egfr), 2) if pd.notna(b_egfr) else np.nan,
                            "sbp": sbp_val,
                            "bmi": bmi_val,
                            "f9_hemodynamic_load": f9_val,
                            "target_next_egfr": round(next_egfr, 2),
                            "target_rapid_decline": rapid,
                        })
                        valid_visits += 1

                # 추적 구간 컬럼이 비어있지만 last visit / observational duration이 있는 환자 보완
                if valid_visits == 0 and pd.notna(r.get("eGFR(last visit)")):
                    obs_months = pd.to_numeric(r.get("observational duration"), errors="coerce")
                    days = round(float(obs_months) * 30.4, 1) if pd.notna(obs_months) and obs_months > 0 else 180.0
                    next_egfr = float(pd.to_numeric(r["eGFR(last visit)"], errors="coerce"))
                    rapid = 1 if (prog_flag.iloc[idx] == 1 or rrt_flag.iloc[idx] == 1) else 0
                    rows.append({
                        "dataset_source": "DRYAD_CKD_ROUTE",
                        "pseudo_code": pid,
                        "visit_window": "LAST",
                        "delta_t_days": days,
                        "baseline_egfr": round(float(b_egfr), 2) if pd.notna(b_egfr) else np.nan,
                        "sbp": sbp_val,
                        "bmi": bmi_val,
                        "f9_hemodynamic_load": f9_val,
                        "target_next_egfr": round(next_egfr, 2),
                        "target_rapid_decline": rapid,
                    })

        # 2) NHANES 기저 혈류역학 피처(f9) 추출 (횡단면 기준 delta_t_days = 0)
        if os.path.exists(self.nhanes_csv_path):
            nh = pd.read_csv(self.nhanes_csv_path, low_memory=False)
            id_c = "participant_id" if "participant_id" in nh.columns else nh.columns[0]
            f9_nh = self.calc_f9_hemodynamic(nh.get("bp_systolic"), nh.get("bmi"), nh.get("uacr"))
            egfr_nh = pd.to_numeric(nh.get("egfr"), errors="coerce")
            nh_sub = pd.DataFrame({
                "dataset_source": "CDC_NHANES_2021_2023",
                "pseudo_code": nh[id_c].astype(str).str.strip(),
                "visit_window": "BASE",
                "delta_t_days": 0.0,
                "baseline_egfr": egfr_nh.round(2),
                "sbp": pd.to_numeric(nh.get("bp_systolic"), errors="coerce"),
                "bmi": pd.to_numeric(nh.get("bmi"), errors="coerce"),
                "f9_hemodynamic_load": f9_nh,
                "target_next_egfr": np.nan,
                "target_rapid_decline": np.nan,
            })
            rows.append(nh_sub if isinstance(nh_sub, dict) else nh_sub)

        # 3) KNHANES 기저 혈류역학 피처(f9) 추출 (한국인 격리 검증셋 기준)
        if os.path.exists(self.knhanes_sas_path):
            kh = pd.read_sas(self.knhanes_sas_path, format="sas7bdat", encoding="latin1")
            id_c = "ID" if "ID" in kh.columns else kh.columns[0]
            sbp_c = next((c for c in kh.columns if c.upper() in ("HE_SBP", "HE_SBP1")), None)
            bmi_c = next((c for c in kh.columns if c.upper() == "HE_BMI"), None)
            f9_kh = self.calc_f9_hemodynamic(kh[sbp_c] if sbp_c else None, kh[bmi_c] if bmi_c else None, None)
            kh_sub = pd.DataFrame({
                "dataset_source": "KNHANES_HN24_ALL",
                "pseudo_code": kh[id_c].astype(str).str.strip(),
                "visit_window": "BASE",
                "delta_t_days": 0.0,
                "baseline_egfr": np.nan,
                "sbp": pd.to_numeric(kh[sbp_c], errors="coerce") if sbp_c else np.nan,
                "bmi": pd.to_numeric(kh[bmi_c], errors="coerce") if bmi_c else np.nan,
                "f9_hemodynamic_load": f9_kh,
                "target_next_egfr": np.nan,
                "target_rapid_decline": np.nan,
            })
            rows.append(kh_sub)

        # DataFrame과 dict 혼용 안전 병합
        df_list = [r if isinstance(r, pd.DataFrame) else pd.DataFrame([r]) for r in rows]
        return pd.concat(df_list, ignore_index=True)

    def transform(self, df: pd.DataFrame) -> pd.DataFrame:
        out = df.copy()

        # 분할 매니페스트 조인 (데이터 누수 원천 차단)
        if os.path.exists(self.manifest_parquet):
            man = pd.read_parquet(self.manifest_parquet)[["dataset_source", "pseudo_code", "split_role"]].drop_duplicates()
            out = out.merge(man, on=["dataset_source", "pseudo_code"], how="left")
        out["split_role"] = out.get("split_role", pd.Series(dtype=str)).fillna("TRAIN")

        return out


if __name__ == "__main__":
    etl = HemodynamicCohortETL(db_mode="local")
    hemo_df = etl.run(
        required_cols=["dataset_source", "pseudo_code", "visit_window", "delta_t_days", "f9_hemodynamic_load"],
        dedup_keys=["dataset_source", "pseudo_code", "visit_window"],
    )

    ckd_only = hemo_df[hemo_df["dataset_source"] == "DRYAD_CKD_ROUTE"]
    print(f"\n[CKD-ROUTE 종단 추적(Δt) 구간 전개 결과: 총 {len(ckd_only):,}건]")
    print(ckd_only[["pseudo_code", "split_role", "visit_window", "delta_t_days", "baseline_egfr", "f9_hemodynamic_load", "target_next_egfr", "target_rapid_decline"]].head(10))
    print("\n[방문 시점(visit_window)별 건수 및 악화율 요약]")
    print(ckd_only.groupby("visit_window")[["delta_t_days", "f9_hemodynamic_load", "target_next_egfr", "target_rapid_decline"]].agg(["count", "mean"]).round(2))