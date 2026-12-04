import pandas as pd
from base_etl import BaseETL


class DummyCohortManifestETL(BaseETL):
    def extract(self) -> pd.DataFrame:
        # 의도적 중복 행 및 생리학적 범위 이탈(eGFR=999) 포함 검증 데이터
        return pd.DataFrame(
            [
                {"pseudo_code": "P001", "dataset_source": "CKD_ROUTE", "split_role": "TRAIN", "egfr": 42.5, "uacr": 310.0},
                {"pseudo_code": "P001", "dataset_source": "CKD_ROUTE", "split_role": "TRAIN", "egfr": 42.5, "uacr": 310.0},
                {"pseudo_code": "P002", "dataset_source": "NHANES", "split_role": "ISOLATED", "egfr": 999.0, "uacr": 45.0},
                {"pseudo_code": "P003", "dataset_source": "SHANGHAI_T2DM", "split_role": "VAL", "egfr": 68.2, "uacr": 18.5},
            ]
        )

    def transform(self, df: pd.DataFrame) -> pd.DataFrame:
        out = df.copy()
        out["kdigo_stage"] = pd.cut(
            out["egfr"],
            bins=[0, 15, 30, 45, 60, 90, 200],
            labels=["G5", "G4", "G3b", "G3a", "G2", "G1"],
        ).astype(str)
        return out


if __name__ == "__main__":
    etl = DummyCohortManifestETL(
        source_name="UNIT_TEST",
        target_table="cohort_split_manifest",
        db_mode="local",
    )
    res = etl.run(
        required_cols=["pseudo_code", "dataset_source", "split_role", "egfr"],
        dedup_keys=["pseudo_code"],
    )
    print("\n[검증 통과 결과 테이블]")
    print(res)
    print("\n[검증 리포트 요약]")
    print(etl.validation_report)