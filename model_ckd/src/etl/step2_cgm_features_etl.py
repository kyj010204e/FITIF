import os
import glob
import numpy as np
import pandas as pd
from base_etl import BaseETL


class ShanghaiCGMFeaturesETL(BaseETL):
    """
    [FIT-IF 4.3 - Step 2]
    data/raw/Shanghai/Shanghai_T2DM 하위의 15분 연속혈당(CGM) 원천 파일들을 로드하여
    신장 9대 대사부하 피처 중 혈당 영역 3대 지표(f1_glycemic_cv, f2_glycemic_iauc, f3_tir_out_rate) 산출
    """

    def __init__(
        self,
        cgm_dir: str = "data/raw/Shanghai/Shanghai_T2DM",
        manifest_parquet: str = "data/processed/etl_stage/cohort_manifest_cohort_split_manifest.parquet",
        db_mode: str = "local",):
        super().__init__(
            source_name="SHANGHAI_CGM_F1_F3",
            target_table="renal_9_burden_mart",
            db_mode=db_mode,
        )
        self.cgm_dir = cgm_dir
        self.manifest_parquet = manifest_parquet

    def _parse_single_cgm_file(self, filepath: str) -> dict:
        fname = os.path.splitext(os.path.basename(filepath))[0]
        # 파일명에서 환자 ID 추출 (예: 2001_0_20201102 -> 2001 또는 파일명 전체)
        patient_id = fname.split("_")[0].strip()

        if filepath.lower().endswith((".xlsx", ".xls")):
            df = pd.read_excel(filepath)
        else:
            df = pd.read_csv(filepath)

        df.columns = [str(c).strip().lower() for c in df.columns]

        # 혈당 컬럼 탐색 (mg/dL 또는 mmol/L)
        bg_col = next((c for c in df.columns if "cgm" in c or "glucose" in c or "혈당" in c), None)
        if bg_col is None:
            # 2번째 컬럼이 수치형 혈당값인 경우 자동 선택
            num_cols = df.select_dtypes(include=[np.number]).columns.tolist()
            if not num_cols:
                return None
            bg_col = num_cols[0]

        bg = pd.to_numeric(df[bg_col], errors="coerce").dropna()
        if len(bg) < 10:
            return None

        # mmol/L 단위(중앙값 35 미만)일 경우 mg/dL로 환산 (x 18.0182)
        if bg.median() < 35.0:
            bg = bg * 18.0182

        # 이상치 1차 클리핑
        bg = bg[(bg >= 20.0) & (bg <= 1000.0)]
        if len(bg) < 10:
            return None

        mean_bg = float(bg.mean())
        std_bg = float(bg.std(ddof=1))

        # f1: 혈당 변동계수 (CV, %)
        f1_glycemic_cv = (std_bg / mean_bg) * 100.0 if mean_bg > 0 else np.nan

        # f2: 180 mg/dL 초과 구간 증분 곡선하면적 (iAUC, 15분=0.25시간 기준 일평균 mg·h/dL)
        excess_180 = np.maximum(bg.values - 180.0, 0.0)
        total_hours = len(bg) * 0.25
        total_days = max(total_hours / 24.0, 1.0)
        f2_glycemic_iauc = float(np.sum(excess_180) * 0.25 / total_days)

        # f3: 목표 혈당 범위(70~180 mg/dL) 이탈률 (TAR>180 + TBR<70, %)
        out_of_range = ((bg < 70.0) | (bg > 180.0)).mean() * 100.0
        f3_tir_out_rate = float(out_of_range)

        return {
            "raw_file_id": fname,
            "patient_prefix": patient_id,
            "cgm_points": int(len(bg)),
            "mean_glucose_mg_dl": round(mean_bg, 2),
            "f1_glycemic_cv": round(f1_glycemic_cv, 3),
            "f2_glycemic_iauc": round(f2_glycemic_iauc, 3),
            "f3_tir_out_rate": round(f3_tir_out_rate, 3),
        }

    def extract(self) -> pd.DataFrame:
        files = sorted(
            glob.glob(os.path.join(self.cgm_dir, "*.xlsx"))
            + glob.glob(os.path.join(self.cgm_dir, "*.xls"))
            + glob.glob(os.path.join(self.cgm_dir, "*.csv"))
        )
        if not files:
            raise FileNotFoundError(f"CGM 원천 파일을 찾을 수 없습니다: {self.cgm_dir}")

        records = []
        for fp in files:
            rec = self._parse_single_cgm_file(fp)
            if rec is not None:
                records.append(rec)

        df = pd.DataFrame(records)
        self.logger.info(f"Shanghai T2DM CGM 파일 파싱 완료: 총 {len(files)}개 중 {len(df)}건 유효 추출")
        return df

    def transform(self, df: pd.DataFrame) -> pd.DataFrame:
        out = df.copy()

        # 매니페스트(SHANGHAI_T2DM_CGM 128명)와 조인하여 누수 방지 split_role 부여
        if os.path.exists(self.manifest_parquet):
            manifest = pd.read_parquet(self.manifest_parquet)
            sh_man = manifest[manifest["dataset_source"] == "SHANGHAI_T2DM_CGM"].copy()
            sh_man["match_key"] = sh_man["pseudo_code"].astype(str).str.strip()

            # 파일명 전체(raw_file_id) 또는 앞자리(patient_prefix) 기준 매칭
            out["pseudo_code"] = np.where(
                out["raw_file_id"].isin(sh_man["match_key"]),
                out["raw_file_id"],
                out["patient_prefix"],
            )
            out = out.merge(
                sh_man[["match_key", "dataset_source", "split_role"]],
                left_on="pseudo_code",
                right_on="match_key",
                how="left",
            ).drop(columns=["match_key"])
        else:
            out["pseudo_code"] = out["raw_file_id"]
            out["dataset_source"] = "SHANGHAI_T2DM_CGM"
            out["split_role"] = "EDA_VAL"

        out["dataset_source"] = out["dataset_source"].fillna("SHANGHAI_T2DM_CGM")
        out["split_role"] = out["split_role"].fillna("EDA_VAL")
        out["glucose_mg_dl"] = out["mean_glucose_mg_dl"]
        return out


if __name__ == "__main__":
    etl = ShanghaiCGMFeaturesETL(db_mode="local")
    cgm_df = etl.run(
        required_cols=["pseudo_code", "f1_glycemic_cv", "f2_glycemic_iauc", "f3_tir_out_rate"],
        dedup_keys=["raw_file_id"],
    )
    print("\n[Shanghai T2DM 혈당 피처(f1~f3) 상위 5행]")
    print(cgm_df[["pseudo_code", "raw_file_id", "split_role", "cgm_points", "f1_glycemic_cv", "f2_glycemic_iauc", "f3_tir_out_rate"]].head())
    print("\n[f1 ~ f3 기초 통계 요약]")
    print(cgm_df[["f1_glycemic_cv", "f2_glycemic_iauc", "f3_tir_out_rate"]].describe().round(2))