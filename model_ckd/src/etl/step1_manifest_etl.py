import os
import pandas as pd
from base_etl import BaseETL


class CohortManifestETL(BaseETL):
    """
    [FIT-IF 4.3 - Step 1]
    3부 EDA에서 확정한 누수 방지 분할표(split_manifest.csv, 62,473행)를 로드하여
    DB public.cohort_split_manifest 스키마 규격에 맞게 검증·정제 및 스테이징 적재
    """

    def __init__(
        self,
        manifest_csv_path: str = "data/processed/split_manifest.csv/split_manifest.csv",
        db_mode: str = "local",
    ):
        super().__init__(
            source_name="COHORT_MANIFEST",
            target_table="cohort_split_manifest",
            db_mode=db_mode,
        )
        self.manifest_csv_path = manifest_csv_path

    def extract(self) -> pd.DataFrame:
        target_path = self.manifest_csv_path
        if os.path.isdir(target_path):
            target_path = os.path.join(target_path, "split_manifest.csv")
        if not os.path.exists(target_path):
            raise FileNotFoundError(f"분할 기준표 파일을 찾을 수 없습니다: {target_path}")
        try:
            df = pd.read_csv(target_path, encoding="utf-8-sig", low_memory=False)
        except UnicodeDecodeError:
            df = pd.read_csv(target_path, encoding="cp949", low_memory=False)
        self.logger.info(f"원본 split_manifest.csv 로드 완료: {len(df):,}행 | 컬럼: {list(df.columns)}")
        return df

    def transform(self, df: pd.DataFrame) -> pd.DataFrame:
        out = df.copy()
        out.columns = [c.strip().lower() for c in out.columns]

        # 실제 컬럼 매핑: group_id -> pseudo_code, dataset -> dataset_source, split -> split_role
        out["pseudo_code"] = out["group_id"].astype(str).str.strip()
        out["dataset_source"] = out["dataset"].astype(str).str.strip().str.upper()
        out["split_role"] = out["split"].astype(str).str.strip().str.upper()
        out["domain"] = out["domain"].astype(str).str.strip().str.upper()
        out["id_column"] = out["id_column"].astype(str).str.strip()
        out["policy"] = out["policy"].astype(str).str.strip()
        out["cv_fold"] = pd.to_numeric(out["cv_fold"], errors="coerce").astype("Int64")

        return out


if __name__ == "__main__":
    etl = CohortManifestETL(db_mode="local")
    clean_manifest = etl.run(
        required_cols=["pseudo_code", "dataset_source", "split_role", "domain"],
        dedup_keys=["dataset_source", "pseudo_code"],
    )
    print("\n[분할 매니페스트 상위 5행 미리보기]")
    print(clean_manifest.head())
    print("\n[코호트 출처(dataset_source) × 분할 역할(split_role) 교차표]")
    print(pd.crosstab(clean_manifest["dataset_source"], clean_manifest["split_role"], margins=True))