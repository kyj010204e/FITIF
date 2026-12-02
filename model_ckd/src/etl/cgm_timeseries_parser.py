import os
import glob
from io import StringIO
import numpy as np
import pandas as pd


class CGMTimeSeriesParser:
    """
    [FIT-IF 4.4 - 연속혈당(CGM) 공용 시계열 파서 & 리브레 2 어댑터]
    1) Shanghai_T2DM (연구용 15분 간격 코호트 포맷)
    2) Abbott FreeStyle Libre 2 실제 파일럿 데이터 (data/raw/pilot/pilot_subject_01, 02)
    두 포맷을 모두 동일한 15분 정시 타임스탬프 시계열로 표준화한 뒤
    신장 대사부하 혈당 피처 3종(f1_glycemic_cv, f2_glycemic_iauc, f3_tir_out_rate)을 산출합니다.
    """

    def __init__(self, target_freq: str = "15min", max_interp_steps: int = 4):
        self.target_freq = target_freq
        # 최대 1시간(15분 × 4구간) 이내의 센서 일시 누락만 선형 보간 허용
        self.max_interp_steps = max_interp_steps

    @staticmethod
    def _clean_glucose_series(s: pd.Series) -> pd.Series:
        """생리학적 유효 혈당 범위(20 ~ 600 mg/dL) 정제"""
        vals = pd.to_numeric(s, errors="coerce")
        return vals.where((vals >= 20.0) & (vals <= 600.0), np.nan)

    def parse_libre2_csv(self, file_path: str, patient_id: str = None) -> pd.DataFrame:
        """
        FreeStyle Libre 2 실제 CSV 파싱 및 15분 정시 리샘플링
        - 한글/영문 리브레뷰(LibreView) 상단 메타데이터 줄 자동 스킵
        - 자동 기록(Record Type 0) 우선 사용, 누락 시 수동 스캔(Record Type 1) 보완
        """
        if patient_id is None:
            patient_id = os.path.basename(os.path.dirname(file_path)) or os.path.splitext(os.path.basename(file_path))[0]

        raw_text = None
        for enc in ("utf-8-sig", "cp949", "euc-kr", "utf-8"):
            try:
                with open(file_path, "r", encoding=enc) as f:
                    raw_text = f.read()
                break
            except UnicodeDecodeError:
                continue
        if raw_text is None:
            with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                raw_text = f.read()

        lines = raw_text.splitlines()
        header_idx = 0
        for i, line in enumerate(lines[:15]):
            compact = line.replace(" ", "")
            if ("타임스탬프" in compact or "Timestamp" in line or "일시" in compact) and (
                "혈당" in compact or "Glucose" in line
            ):
                header_idx = i
                break

        df = pd.read_csv(StringIO("\n".join(lines[header_idx:])), low_memory=False)
        df.columns = [str(c).strip() for c in df.columns]

        ts_col = next((c for c in df.columns if any(k in c.replace(" ", "") for k in ("타임스탬프", "Timestamp", "일시", "시간"))), None)
        type_col = next((c for c in df.columns if any(k in c.replace(" ", "") for k in ("기록유형", "RecordType", "유형"))), None)
        hist_col = next((c for c in df.columns if any(k in c.replace(" ", "") for k in ("과거혈당", "HistoricGlucose", "자동혈당"))), None)
        scan_col = next((c for c in df.columns if any(k in c.replace(" ", "") for k in ("스캔혈당", "ScanGlucose"))), None)

        if ts_col is None or (hist_col is None and scan_col is None):
            raise ValueError(f"FreeStyle Libre 2 필수 컬럼을 찾을 수 없습니다. 감지된 컬럼: {list(df.columns)}")

        df["timestamp"] = pd.to_datetime(df[ts_col], errors="coerce")
        df = df.dropna(subset=["timestamp"]).sort_values("timestamp")

        if hist_col and scan_col:
            df["glucose_mgdl"] = self._clean_glucose_series(df[hist_col]).fillna(self._clean_glucose_series(df[scan_col]))
        elif hist_col:
            df["glucose_mgdl"] = self._clean_glucose_series(df[hist_col])
        else:
            df["glucose_mgdl"] = self._clean_glucose_series(df[scan_col])

        if type_col and type_col in df.columns:
            df["record_type"] = pd.to_numeric(df[type_col], errors="coerce")
            df = df[df["record_type"].isin([0, 1]) | df["record_type"].isna()]

        df = df.dropna(subset=["glucose_mgdl"])
        if df.empty:
            raise ValueError(f"유효한 혈당 수치 레코드가 없습니다: {file_path}")

        ts_df = (
            df.set_index("timestamp")[["glucose_mgdl"]]
            .resample(self.target_freq)
            .mean()
        )
        ts_df["glucose_mgdl"] = ts_df["glucose_mgdl"].interpolate(
            method="linear", limit=self.max_interp_steps
        )
        ts_df = ts_df.dropna().reset_index()
        ts_df["patient_id"] = patient_id
        ts_df["source_format"] = "FREESTYLE_LIBRE_2"
        return ts_df[["patient_id", "source_format", "timestamp", "glucose_mgdl"]]

    def parse_shanghai_excel(self, file_path: str) -> pd.DataFrame:
        """Shanghai_T2DM 연구용 Excel/CSV 시계열 표준 포맷 변환"""
        patient_id = os.path.splitext(os.path.basename(file_path))[0]
        df = pd.read_excel(file_path) if file_path.endswith((".xls", ".xlsx")) else pd.read_csv(file_path)
        df.columns = [str(c).strip() for c in df.columns]

        ts_col = next((c for c in df.columns if "date" in c.lower() or "time" in c.lower()), df.columns[0])
        g_col = next((c for c in df.columns if "cgm" in c.lower() or "glucose" in c.lower()), df.columns[1])

        df["timestamp"] = pd.to_datetime(df[ts_col], errors="coerce")
        df["glucose_mgdl"] = self._clean_glucose_series(df[g_col])
        df = df.dropna(subset=["timestamp", "glucose_mgdl"]).sort_values("timestamp")

        ts_df = (
            df.set_index("timestamp")[["glucose_mgdl"]]
            .resample(self.target_freq)
            .mean()
            .interpolate(method="linear", limit=self.max_interp_steps)
            .dropna()
            .reset_index()
        )
        ts_df["patient_id"] = patient_id
        ts_df["source_format"] = "SHANGHAI_T2DM"
        return ts_df[["patient_id", "source_format", "timestamp", "glucose_mgdl"]]

    @staticmethod
    def compute_f1_f3_features(ts_df: pd.DataFrame) -> dict:
        """표준화된 15분 시계열에서 혈당 대사부하 피처 3종(f1, f2, f3) 산출"""
        g = ts_df["glucose_mgdl"].to_numpy(dtype=float)
        if len(g) < 4:
            raise ValueError("피처 계산을 위해 최소 1시간(4포인트) 이상의 시계열이 필요합니다.")

        mean_g = float(np.mean(g))
        std_g = float(np.std(g, ddof=1)) if len(g) > 1 else 0.0
        f1_cv = round((std_g / mean_g) * 100.0, 2) if mean_g > 0 else 0.0

        excess_180 = np.maximum(g - 180.0, 0.0)
        total_hours = len(g) * 0.25
        iauc_per_day = (np.sum(excess_180) * 0.25) / max(total_hours / 24.0, 1e-6)
        f2_iauc = round(float(iauc_per_day), 2)

        out_of_range = np.sum((g < 70.0) | (g > 180.0))
        f3_tir_out = round(float(out_of_range / len(g) * 100.0), 2)

        return {
            "patient_id": str(ts_df["patient_id"].iloc[0]),
            "source_format": str(ts_df["source_format"].iloc[0]),
            "n_points_15m": int(len(g)),
            "duration_days": round(total_hours / 24.0, 1),
            "mean_glucose_mgdl": round(mean_g, 1),
            "f1_glycemic_cv": f1_cv,
            "f2_glycemic_iauc": f2_iauc,
            "f3_tir_out_rate": f3_tir_out,
        }


if __name__ == "__main__":
    parser = CGMTimeSeriesParser()

    print("=" * 75)
    print(" [FIT-IF 4.4 검증] 공용 CGM 시계열 파서 (Shanghai 벤치마크 & 실제 Pilot 리브레2)")
    print("=" * 75)

    # 1) Shanghai_T2DM 실제 원천 파일 1건 벤치마크
    sh_files = sorted(glob.glob("data/raw/shanghai_t2dm/**/*.*", recursive=True))
    sh_data_files = [f for f in sh_files if f.endswith((".xls", ".xlsx", ".csv"))]
    if sh_data_files:
        sh_ts = parser.parse_shanghai_excel(sh_data_files[0])
        print("\n[1] Shanghai_T2DM 벤치마크 샘플 파싱 결과:")
        print(parser.compute_f1_f3_features(sh_ts))

    # 2) 실제 Pilot 리브레2 파일 전수 파싱 (pilot_subject_01, pilot_subject_02)
    pilot_files = sorted(glob.glob("data/raw/pilot/**/*glucose*.csv", recursive=True))
    print(f"\n[2] 실제 Pilot 리브레2 CSV 감지: 총 {len(pilot_files)}개 파일")
    for pf in pilot_files:
        ts_df = parser.parse_libre2_csv(pf)
        feat = parser.compute_f1_f3_features(ts_df)
        feat["file_name"] = os.path.basename(pf)
        print(" ->", feat)