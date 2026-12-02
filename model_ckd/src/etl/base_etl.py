import os
import logging
from abc import ABC, abstractmethod
from datetime import datetime
from typing import Dict, List, Optional, Tuple
import pandas as pd
import numpy as np
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
)


class BaseETL(ABC):
    """
    [FIT-IF 4.2] 4대 영역 통합 ETL 공통 부모 클래스
    - 기능 1: 원천 데이터 추출(Extract) 및 스키마 검증(Validate)
    - 기능 2: 임상 생리학적 범위 필터링 및 누수 방지(split_role) 매핑
    - 기능 3: 로컬 Parquet 캐싱 및 PostgreSQL(team_project) 트랜잭션 적재(Load)
    - 기능 4: 공용 서버 ingestion_log 테이블 실행 이력 자동 기록
    """

    # 임상 생리학적 허용 범위 (범위 이탈 이상치 자동 탐지 및 격리 기준)
    CLINICAL_BOUNDS: Dict[str, Tuple[float, float]] = {
        "egfr": (1.0, 200.0),
        "creatinine": (0.1, 25.0),
        "glucose_mg_dl": (20.0, 1000.0),
        "hba1c": (3.0, 20.0),
        "uacr": (0.0, 20000.0),
        "potassium": (1.5, 9.0),
        "sodium_mg": (0.0, 25000.0),
        "protein_g": (0.0, 500.0),
        "sbp": (50.0, 300.0),
        "dbp": (30.0, 200.0),
        "bmi": (10.0, 80.0),
    }

    def __init__(
        self,
        source_name: str,
        target_table: str,
        stage_dir: str = "data/processed/etl_stage",
        db_mode: Optional[str] = None,):
        self.source_name = source_name
        self.target_table = target_table
        self.stage_dir = stage_dir
        os.makedirs(self.stage_dir, exist_ok=True)
        # db_mode: 'server' (PostgreSQL + Parquet 동시 적재) | 'local' (Parquet 단독 적재)
        self.db_mode = (db_mode or os.getenv("ETL_DB_MODE", "local")).lower()
        self.logger = logging.getLogger(f"ETL.{source_name}")
        self.validation_report: Dict[str, object] = {}

    def _get_pg_engine(self):
        """SQLAlchemy PostgreSQL 엔진 생성 (공용 서버 SSH 터널 또는 로컬 DB 연결)"""
        from sqlalchemy import create_engine

        host = os.getenv("PGHOST", "192.168.0.19")
        port = os.getenv("PGPORT", "55432")
        db = os.getenv("PGDATABASE", "team_project")
        user = os.getenv("PGUSER", "postgres")
        pw = os.getenv("PGPASSWORD", "")
        url = f"postgresql+psycopg2://{user}:{pw}@{host}:{port}/{db}"
        return create_engine(url, pool_pre_ping=True)

    @abstractmethod
    def extract(self) -> pd.DataFrame:
        """원천 파일 로드"""
        raise NotImplementedError

    @abstractmethod
    def transform(self, df: pd.DataFrame) -> pd.DataFrame:
        """도메인별 컬럼 매핑 및 단위 표준화"""
        raise NotImplementedError

    def validate(
        self,
        df: pd.DataFrame,
        required_cols: List[str],
        numeric_bounds: Optional[Dict[str, Tuple[float, float]]] = None,
        dedup_keys: Optional[List[str]] = None,) -> pd.DataFrame:
        """
        표준 데이터 품질 검증 단계:
        1) 필수 컬럼 존재 여부 확인
        2) 중복 키 제거(멱등성 보장)
        3) 임상 생리학적 허용 범위 이탈값 결측(NaN) 치환 및 카운트 기록
        """
        missing_cols = [c for c in required_cols if c not in df.columns]
        if missing_cols:
            raise ValueError(f"[{self.source_name}] 필수 컬럼 누락: {missing_cols}")

        total_in = len(df)
        clean_df = df.copy()

        # 1. 중복 레코드 제거
        dup_removed = 0
        if dedup_keys:
            before = len(clean_df)
            clean_df = clean_df.drop_duplicates(subset=dedup_keys, keep="last")
            dup_removed = before - len(clean_df)

        # 2. 임상 수치 범위 검증
        bounds = {**self.CLINICAL_BOUNDS, **(numeric_bounds or {})}
        outlier_counts: Dict[str, int] = {}
        for col, (low, high) in bounds.items():
            if col not in clean_df.columns:
                continue
            s = pd.to_numeric(clean_df[col], errors="coerce")
            invalid_mask = s.notna() & ((s < low) | (s > high))
            n_invalid = int(invalid_mask.sum())
            if n_invalid > 0:
                outlier_counts[col] = n_invalid
                s = s.mask(invalid_mask, np.nan)
            clean_df[col] = s

        self.validation_report = {
            "source_name": self.source_name,
            "target_table": self.target_table,
            "input_rows": total_in,
            "duplicates_removed": dup_removed,
            "output_rows": len(clean_df),
            "outliers_nullified": outlier_counts,
            "validated_at": datetime.now().isoformat(timespec="seconds"),
        }
        self.logger.info(
            f"검증 완료 -> 입력 {total_in:,}건 | 중복제거 {dup_removed:,}건 | 유효 {len(clean_df):,}건 | 이상치정제 {outlier_counts}"
        )
        return clean_df

    def _write_ingestion_log(self, engine, status: str, total_rows: int, success_rows: int, err_msg: str = ""):
        """기존 공용 서버 public.ingestion_log 테이블에 ETL 실행 결과 기록"""
        from sqlalchemy import text

        sql = text(
            """
            INSERT INTO public.ingestion_log
                (source_type, file_name, status, total_rows, success_rows, error_message, ingested_at)
            VALUES
                (:source_type, :file_name, :status, :total_rows, :success_rows, :error_message, NOW())
            """
        )
        with engine.begin() as conn:
            conn.execute(
                sql,
                {
                    "source_type": self.source_name[:20],
                    "file_name": f"{self.target_table}.parquet",
                    "status": status[:10],
                    "total_rows": int(total_rows),
                    "success_rows": int(success_rows),
                    "error_message": err_msg[:500] if err_msg else None,
                },
            )

    def load(self, df: pd.DataFrame) -> str:
        """
        이중 적재(Dual-Sink Load):
        1) 로컬 Parquet 스테이징 파일 저장 (오프라인·주말 작업 100% 보장)
        2) db_mode == 'server' 일 경우 PostgreSQL 대상 테이블 적재 및 ingestion_log 기록
        """
        parquet_path = os.path.join(self.stage_dir, f"{self.source_name.lower()}_{self.target_table}.parquet")
        df.to_parquet(parquet_path, index=False)
        self.logger.info(f"로컬 Parquet 스테이징 저장 완료: {parquet_path} ({len(df):,}행)")

        if self.db_mode == "server":
            engine = self._get_pg_engine()
            try:
                df.to_sql(
                    name=self.target_table,
                    con=engine,
                    schema="public",
                    if_exists="append",
                    index=False,
                    method="multi",
                    chunksize=2000,
                )
                self._write_ingestion_log(
                    engine=engine,
                    status="SUCCESS",
                    total_rows=self.validation_report.get("input_rows", len(df)),
                    success_rows=len(df),
                )
                self.logger.info(f"PostgreSQL(public.{self.target_table}) DB 적재 및 ingestion_log 기록 완료")
            except Exception as exc:
                self._write_ingestion_log(
                    engine=engine,
                    status="FAILED",
                    total_rows=self.validation_report.get("input_rows", len(df)),
                    success_rows=0,
                    err_msg=str(exc),
                )
                raise

        return parquet_path

    def run(self, required_cols: List[str], dedup_keys: Optional[List[str]] = None) -> pd.DataFrame:
        """표준 E -> T -> V -> L 파이프라인 일괄 실행"""
        self.logger.info(f"=== [{self.source_name}] ETL 파이프라인 시작 (mode={self.db_mode}) ===")
        raw_df = self.extract()
        trans_df = self.transform(raw_df)
        clean_df = self.validate(trans_df, required_cols=required_cols, dedup_keys=dedup_keys)
        self.load(clean_df)
        return clean_df