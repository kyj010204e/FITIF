import os
import numpy as np
import pandas as pd
from base_etl import BaseETL


class DietFeaturesETL(BaseETL):
    """
    [FIT-IF 4.3 - Step 4]
    식약처 전국통합식품영양성분 DB 및 한국 KNHANES(hn24_all), 미국 NHANES(CKD_NHANES_2021_2023) 원천에서
    일일 나트륨·칼륨·단백질·인 섭취량을 추출하여
    신장 9대 대사부하 피처 중 식이 영역 3대 지표(f6_sodium_excess, f7_potassium_load, f8_protein_phos_load) 산출
    """

    def __init__(
        self,
        food_kr_path: str = "data/raw/food_kr/전국통합식품영양성분정보표준데이터.csv",
        knhanes_sas_path: str = "data/raw/knhanes/hn24_all.sas7bdat",
        knhanes_parquet_path: str = "data/processed/knhanes_filtered.parquet",
        nhanes_csv_path: str = "data/raw/nhanes/CKD_NHANES_2021_2023.csv",
        manifest_parquet: str = "data/processed/etl_stage/cohort_manifest_cohort_split_manifest.parquet",
        db_mode: str = "local",):
        super().__init__(
            source_name="DIET_F6_F8",
            target_table="diet_intake_log",
            db_mode=db_mode,
        )
        self.food_kr_path = food_kr_path
        self.knhanes_sas_path = knhanes_sas_path
        self.knhanes_parquet_path = knhanes_parquet_path
        self.nhanes_csv_path = nhanes_csv_path
        self.manifest_parquet = manifest_parquet

    def _read_csv_flexible(self, path: str) -> pd.DataFrame:
        for enc in ("utf-8-sig", "cp949", "euc-kr"):
            try:
                return pd.read_csv(path, encoding=enc, low_memory=False)
            except UnicodeDecodeError:
                continue
        return pd.read_csv(path, encoding="utf-8", errors="ignore", low_memory=False)

    @staticmethod
    def _find_col(df: pd.DataFrame, candidates: list[str]) -> str | None:
        lower_map = {c.lower(): c for c in df.columns}
        for cand in candidates:
            if cand.lower() in lower_map:
                return lower_map[cand.lower()]
        for cand in candidates:
            for c_low, c_orig in lower_map.items():
                if cand.lower() in c_low:
                    return c_orig
        return None

    def extract(self) -> pd.DataFrame:
        # 1) 식약처 전국통합식품영양성분정보표준데이터 기준치 검증 로그
        if os.path.exists(self.food_kr_path):
            food_df = self._read_csv_flexible(self.food_kr_path)
            self.logger.info(f"식약처 전국통합식품영양성분 DB 로드 완료: {len(food_df):,}개 식품 품목")

        records = []

        # 2) 미국 NHANES (CDC_NHANES_2021_2023) 식이·혈액 데이터 추출
        if os.path.exists(self.nhanes_csv_path):
            nh = self._read_csv_flexible(self.nhanes_csv_path)
            self.logger.info(f"NHANES 로드 완료: {len(nh):,}행 | 컬럼 샘플: {list(nh.columns[:12])}")

            id_c = self._find_col(nh, ["SEQN", "group_id", "pseudo_code", "id"]) or nh.columns[0]
            na_c = self._find_col(nh, ["DR1TSODI", "sodium_mg", "sodium", "na"])
            k_c = self._find_col(nh, ["DR1TPOTA", "potassium_mg", "potassium", "k_intake"])
            prot_c = self._find_col(nh, ["DR1TPROT", "protein_g", "protein"])
            phos_c = self._find_col(nh, ["DR1TPHOS", "phosphorus_mg", "phosphorus"])
            kcal_c = self._find_col(nh, ["DR1TKCAL", "energy_kcal", "kcal"])
            egfr_c = self._find_col(nh, ["egfr", "eGFR_CKD_EPI"])

            sub = pd.DataFrame({
                "pseudo_code": nh[id_c].astype(str).str.strip(),
                "dataset_source": "CDC_NHANES_2021_2023",
                "energy_kcal": pd.to_numeric(nh[kcal_c], errors="coerce") if kcal_c else np.nan,
                "sodium_mg": pd.to_numeric(nh[na_c], errors="coerce") if na_c else np.nan,
                "potassium_mg": pd.to_numeric(nh[k_c], errors="coerce") if k_c else np.nan,
                "protein_g": pd.to_numeric(nh[prot_c], errors="coerce") if prot_c else np.nan,
                "phosphorus_mg": pd.to_numeric(nh[phos_c], errors="coerce") if phos_c else np.nan,
                "egfr": pd.to_numeric(nh[egfr_c], errors="coerce") if egfr_c else np.nan,
            })
            records.append(sub)

        # 3) 한국 KNHANES (hn24_all.sas7bdat 또는 knhanes_filtered.parquet) 식이·혈액 데이터 추출
        kh = pd.DataFrame()
        if os.path.exists(self.knhanes_sas_path):
            kh = pd.read_sas(self.knhanes_sas_path, format="sas7bdat", encoding="latin1")
            self.logger.info(f"KNHANES 원천(hn24_all.sas7bdat) 로드 완료: {len(kh):,}행")
        elif os.path.exists(self.knhanes_parquet_path):
            kh = pd.read_parquet(self.knhanes_parquet_path)
            self.logger.info(f"KNHANES 정제본(parquet) 로드 완료: {len(kh):,}행")

        if not kh.empty:
            id_c = self._find_col(kh, ["ID", "group_id", "pseudo_code"]) or kh.columns[0]
            # 국건영 24시간 회상 영양조사 표준 변수명: N_EN(에너지), N_NA(나트륨), N_K(칼륨), N_PROT(단백질), N_PHOS(인)
            na_c = self._find_col(kh, ["N_NA", "sodium_mg", "sodium"])
            k_c = self._find_col(kh, ["N_K", "potassium_mg", "potassium"])
            prot_c = self._find_col(kh, ["N_PROT", "protein_g", "protein"])
            phos_c = self._find_col(kh, ["N_PHOS", "phosphorus_mg", "phosphorus"])
            kcal_c = self._find_col(kh, ["N_EN", "energy_kcal", "kcal"])
            egfr_c = self._find_col(kh, ["egfr", "HE_eGFR"])

            sub_k = pd.DataFrame({
                "pseudo_code": kh[id_c].astype(str).str.strip(),
                "dataset_source": "KNHANES_HN24_ALL",
                "energy_kcal": pd.to_numeric(kh[kcal_c], errors="coerce") if kcal_c else np.nan,
                "sodium_mg": pd.to_numeric(kh[na_c], errors="coerce") if na_c else np.nan,
                "potassium_mg": pd.to_numeric(kh[k_c], errors="coerce") if k_c else np.nan,
                "protein_g": pd.to_numeric(kh[prot_c], errors="coerce") if prot_c else np.nan,
                "phosphorus_mg": pd.to_numeric(kh[phos_c], errors="coerce") if phos_c else np.nan,
                "egfr": pd.to_numeric(kh[egfr_c], errors="coerce") if egfr_c else np.nan,
            })
            records.append(sub_k)

        if not records:
            raise FileNotFoundError("NHANES 및 KNHANES 식단 원천 파일을 찾을 수 없습니다.")

        return pd.concat(records, ignore_index=True)

    def transform(self, df: pd.DataFrame) -> pd.DataFrame:
        out = df.copy()

        # 영양소 생리학적 범위 정제 및 결측 보완 (코호트 중앙값 기반 안전 대치)
        for col, low, high in [
            ("sodium_mg", 50.0, 25000.0),
            ("potassium_mg", 50.0, 15000.0),
            ("protein_g", 1.0, 500.0),
            ("phosphorus_mg", 50.0, 8000.0),
        ]:
            s = pd.to_numeric(out[col], errors="coerce")
            s = s.where((s >= low) & (s <= high), np.nan)
            out[col] = s.fillna(s.median())

        # 인(phosphorus_mg) 컬럼이 원천에 부재한 경우 단백질 1g당 평균 14.5mg 생화학적 비율로 추정 보완
        if out["phosphorus_mg"].isna().all():
            out["phosphorus_mg"] = out["protein_g"] * 14.5

        egfr_safe = out["egfr"].fillna(75.0).clip(lower=10.0, upper=130.0)
        renal_sensitivity = 90.0 / egfr_safe  # 신기능 저하 환자일수록 동일 섭취량에 대한 체내 부하 가중

        # f6: KDIGO 권장 상한(2,000 mg/일) 초과 나트륨 섭취 부하 (g 단위 초과량 × 신장 감수성)
        out["f6_sodium_excess"] = (
            np.maximum(out["sodium_mg"] - 2000.0, 0.0) / 1000.0 * np.sqrt(renal_sensitivity)
        ).round(3)

        # f7: 칼륨 섭취 및 고칼륨혈증 유발 부하 (KDIGO 주의선 2,000 mg 대비 비율 × 신기능 저하 가중)
        out["f7_potassium_load"] = (
            (out["potassium_mg"] / 2000.0) * renal_sensitivity
        ).round(3)

        # f8: 단백질(0.8 g/kg 표준 55g 기준)·인(800 mg 기준) 동반 사구체 과여과·석회화 부하
        prot_ratio = out["protein_g"] / 55.0
        phos_ratio = out["phosphorus_mg"] / 800.0
        out["f8_protein_phos_load"] = (
            (0.6 * prot_ratio + 0.4 * phos_ratio) * np.sqrt(renal_sensitivity)
        ).round(3)

        # 분할 매니페스트 조인 (데이터 누수 원천 차단)
        if os.path.exists(self.manifest_parquet):
            man = pd.read_parquet(self.manifest_parquet)[["dataset_source", "pseudo_code", "split_role"]].drop_duplicates()
            out = out.merge(man, on=["dataset_source", "pseudo_code"], how="left")
        out["split_role"] = out.get("split_role", pd.Series(dtype=str)).fillna("TRAIN")

        return out


if __name__ == "__main__":
    etl = DietFeaturesETL(db_mode="local")
    diet_df = etl.run(
        required_cols=["pseudo_code", "dataset_source", "f6_sodium_excess", "f7_potassium_load", "f8_protein_phos_load"],
        dedup_keys=["dataset_source", "pseudo_code"],
    )
    print("\n[식이 대사부하 피처(f6~f8) 상위 8행 샘플]")
    print(diet_df[["dataset_source", "pseudo_code", "split_role", "sodium_mg", "potassium_mg", "protein_g", "f6_sodium_excess", "f7_potassium_load", "f8_protein_phos_load"]].head(8))
    print("\n[코호트별 f6 ~ f8 기초 통계 요약]")
    print(diet_df.groupby("dataset_source")[["f6_sodium_excess", "f7_potassium_load", "f8_protein_phos_load"]].describe().round(2))