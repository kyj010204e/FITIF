import os
import glob
import numpy as np
import pandas as pd
from base_etl import BaseETL


class DrugPKFeaturesETL(BaseETL):
    """
    [FIT-IF 4.3 - Step 3 (당뇨 특화 보완판)]
    식약처(nedrug_products_clean.csv) 및 심평원·의약품안전관리원 DUR 병용금기 마스터와
    환자 코호트(CKD-ROUTE, Shanghai T2DM Summary)의 투약·기저 eGFR 정보를 결합하여
    1) Rowland-Tozer 반감기 보정 약물 부하(f4_drug_pk_load)
    2) 병용금기·신독성·스테로이드 대사교란·Triple Whammy 점수(f5_oct2_nsaid_score)
    3) 인슐린 및 스테로이드 투약 플래그(is_insulin_user, is_steroid_user) 산출
    """

    # 당뇨·신장 주요 약물군별 신장 배설 분율(fe_renal), 정상 반감기(hr), OCT2 억제/신독성 가중치 참조 사전
    DRUG_PK_KB = {
        "metformin": {"fe": 0.95, "t_half": 5.0, "oct2": 1, "nephro": 0, "dur_egfr": 30.0},
        "sitagliptin": {"fe": 0.79, "t_half": 12.4, "oct2": 0, "nephro": 0, "dur_egfr": 45.0},
        "vildagliptin": {"fe": 0.23, "t_half": 2.5, "oct2": 0, "nephro": 0, "dur_egfr": 50.0},
        "linagliptin": {"fe": 0.05, "t_half": 12.0, "oct2": 0, "nephro": 0, "dur_egfr": 15.0},
        "empagliflozin": {"fe": 0.54, "t_half": 12.4, "oct2": 0, "nephro": 0, "dur_egfr": 20.0},
        "dapagliflozin": {"fe": 0.75, "t_half": 12.9, "oct2": 0, "nephro": 0, "dur_egfr": 25.0},
        "glimepiride": {"fe": 0.60, "t_half": 9.0, "oct2": 0, "nephro": 0, "dur_egfr": 30.0},
        "gliclazide": {"fe": 0.65, "t_half": 10.4, "oct2": 0, "nephro": 0, "dur_egfr": 30.0},
        # [추가 보완] 신장 청소율 저하 시 체내 잔류로 인한 중증 저혈당 위험 반영 (fe: 0.30 -> 0.45 상향)
        "insulin": {"fe": 0.45, "t_half": 1.5, "oct2": 0, "nephro": 0, "dur_egfr": 15.0},
        "acarbose": {"fe": 0.02, "t_half": 2.0, "oct2": 0, "nephro": 0, "dur_egfr": 25.0},
        "losartan": {"fe": 0.35, "t_half": 6.0, "oct2": 0, "nephro": 1, "dur_egfr": 30.0},
        "telmisartan": {"fe": 0.01, "t_half": 24.0, "oct2": 0, "nephro": 1, "dur_egfr": 30.0},
        "amlodipine": {"fe": 0.10, "t_half": 40.0, "oct2": 0, "nephro": 0, "dur_egfr": 15.0},
        "atorvastatin": {"fe": 0.02, "t_half": 14.0, "oct2": 0, "nephro": 0, "dur_egfr": 15.0},
        # [추가 보완] 이뇨제(용적 고갈·급성 신손상) 및 전신 스테로이드(인슐린 저항성 폭증·고혈당 스파이크) 등록
        "diuretic": {"fe": 0.65, "t_half": 6.0, "oct2": 0, "nephro": 1, "dur_egfr": 30.0},
        "nsaid": {"fe": 0.15, "t_half": 4.0, "oct2": 1, "nephro": 2, "dur_egfr": 60.0},
        "steroid": {"fe": 0.20, "t_half": 3.5, "oct2": 0, "nephro": 2, "dur_egfr": 45.0},
    }

    def __init__(
        self,
        dur_dir: str = "data/raw/dur_korea",
        ckd_route_path: str = "data/raw/ckd_route/ROUTE_proteinuria_dataset.xlsx",
        shanghai_dir: str = "data/raw/Shanghai",
        manifest_parquet: str = "data/processed/etl_stage/cohort_manifest_cohort_split_manifest.parquet",
        db_mode: str = "local",
    ):
        super().__init__(
            source_name="DRUG_PK_F4_F5",
            target_table="drug_pk_reference",
            db_mode=db_mode,
        )
        self.dur_dir = dur_dir
        self.ckd_route_path = ckd_route_path
        self.shanghai_dir = shanghai_dir
        self.manifest_parquet = manifest_parquet

    def _read_csv_flexible(self, path: str) -> pd.DataFrame:
        for enc in ("utf-8-sig", "cp949", "euc-kr"):
            try:
                return pd.read_csv(path, encoding=enc, low_memory=False)
            except UnicodeDecodeError:
                continue
        return pd.read_csv(path, encoding="utf-8", errors="ignore", low_memory=False)

    @staticmethod
    def rowland_tozer_factor(fe_renal: float, egfr: float, egfr_normal: float = 100.0) -> float:
        """
        Rowland-Tozer 신장 배설 반감기 연장 배수 공식:
        Factor = 1 / [1 - fe * (1 - min(eGFR, 100) / 100)]
        """
        if pd.isna(egfr) or egfr <= 0:
            return 1.0
        rf = min(float(egfr) / egfr_normal, 1.0)
        denom = max(1.0 - float(fe_renal) * (1.0 - rf), 0.05)
        return 1.0 / denom

    def extract(self) -> pd.DataFrame:
        # 1) 식약처 정제 의약품 마스터(nedrug_products_clean.csv) 및 병용금기(20260731.csv) 로드
        nedrug_path = os.path.join(self.dur_dir, "nedrug", "nedrug_products_clean.csv")
        contra_path = os.path.join(self.dur_dir, "한국의약품안전관리원_병용금기약물_20260731.csv")

        nedrug_df = self._read_csv_flexible(nedrug_path) if os.path.exists(nedrug_path) else pd.DataFrame()
        contra_df = self._read_csv_flexible(contra_path) if os.path.exists(contra_path) else pd.DataFrame()
        self.logger.info(
            f"DUR/식약처 마스터 로드 -> nedrug: {len(nedrug_df):,}건 | 병용금기: {len(contra_df):,}건"
        )

        # 병용금기 성분 키워드 세트 구축 (소문자 영문 성분명 추출)
        contra_tokens = set()
        if not contra_df.empty:
            text_cols = contra_df.select_dtypes(include=["object"]).columns
            for col in text_cols:
                vals = contra_df[col].dropna().astype(str).str.lower()
                for v in vals:
                    for tok in v.replace("/", " ").replace(",", " ").split():
                        if len(tok) >= 5 and tok.isalpha():
                            contra_tokens.add(tok)

        # 2) 환자 투약·eGFR 원천 로드 (CKD-ROUTE + Shanghai T2DM Summary)
        patient_rows = []

        # 2-A. CKD-ROUTE 로드
        if os.path.exists(self.ckd_route_path):
            ckd_df = pd.read_excel(self.ckd_route_path)
            ckd_df.columns = [str(c).strip() for c in ckd_df.columns]
            self.logger.info(f"CKD-ROUTE 로드 완료: {len(ckd_df):,}행 | 주요 컬럼 샘플: {list(ckd_df.columns[:12])}")

            id_col = next((c for c in ckd_df.columns if c.lower() in ("id", "patient_id", "subject_id", "no")), ckd_df.columns[0])
            egfr_col = next((c for c in ckd_df.columns if "egfr" in c.lower()), None)
            # [추가 보완] 스테로이드/면역억제제(steroid, prednis, immunosup) 키워드 탐색 추가
            med_cols = [
                c for c in ckd_df.columns
                if any(
                    k in c.lower()
                    for k in (
                        "drug", "med", "rasi", "acei", "arb", "ccb", "statin",
                        "diuretic", "nsaid", "insulin", "oha", "sglt2", "dpp4",
                        "metformin", "steroid", "prednis", "immunosup"
                    )
                )
            ]

            for _, r in ckd_df.iterrows():
                pid = str(r[id_col]).strip()
                egfr_val = pd.to_numeric(r[egfr_col], errors="coerce") if egfr_col else np.nan
                active_drugs = []
                for mc in med_cols:
                    v = pd.to_numeric(r[mc], errors="coerce")
                    if pd.notna(v) and v > 0:
                        mc_low = mc.lower()
                        if "rasi" in mc_low or "arb" in mc_low or "acei" in mc_low:
                            active_drugs.append("losartan")
                        elif "nsaid" in mc_low:
                            active_drugs.append("nsaid")
                        elif "steroid" in mc_low or "prednis" in mc_low or "immunosup" in mc_low:
                            active_drugs.append("steroid")
                        elif "diuretic" in mc_low:
                            active_drugs.append("diuretic")
                        elif "insulin" in mc_low:
                            active_drugs.append("insulin")
                        elif "sglt2" in mc_low:
                            active_drugs.append("empagliflozin")
                        elif "dpp4" in mc_low:
                            active_drugs.append("sitagliptin")
                        elif "metformin" in mc_low or "oha" in mc_low or "dm" in mc_low:
                            active_drugs.append("metformin")
                        elif "statin" in mc_low:
                            active_drugs.append("atorvastatin")
                        elif "ccb" in mc_low:
                            active_drugs.append("amlodipine")
                if not active_drugs:
                    active_drugs = ["losartan"]  # CKD 코호트 기본 RAS 차단제 투약 기준선

                unique_drugs = sorted(set(active_drugs))
                patient_rows.append({
                    "pseudo_code": pid,
                    "dataset_source": "DRYAD_CKD_ROUTE",
                    "egfr": egfr_val,
                    # [추가 보완] 인슐린·스테로이드 투약 여부 명시적 플래그 생성
                    "is_insulin_user": int("insulin" in unique_drugs),
                    "is_steroid_user": int("steroid" in unique_drugs),
                    "active_drugs": ",".join(unique_drugs),
                    "dur_contra_hits": sum(1 for d in unique_drugs if d in contra_tokens),
                })

        # 2-B. Shanghai T2DM Summary 엑셀 로드 (처방 약물 텍스트 파싱)
        summary_files = glob.glob(os.path.join(self.shanghai_dir, "*Summary*.xlsx")) + glob.glob(
            os.path.join(self.shanghai_dir, "**", "*Summary*.xlsx"), recursive=True
        )
        for sf in summary_files:
            sdf = pd.read_excel(sf)
            sdf.columns = [str(c).strip() for c in sdf.columns]
            id_col = next((c for c in sdf.columns if "patient" in c.lower() or "id" in c.lower()), sdf.columns[0])
            egfr_col = next((c for c in sdf.columns if "egfr" in c.lower()), None)
            drug_cols = [c for c in sdf.columns if any(k in c.lower() for k in ("hypoglycemic", "agent", "drug", "medication", "insulin"))]

            for _, r in sdf.iterrows():
                pid = str(r[id_col]).strip().split("_")[0]
                egfr_val = pd.to_numeric(r[egfr_col], errors="coerce") if egfr_col else 75.0
                if pd.isna(egfr_val):
                    egfr_val = 75.0
                raw_med_txt = " ".join(str(r[c]) for c in drug_cols if pd.notna(r[c])).lower()
                matched = [k for k in self.DRUG_PK_KB if k in raw_med_txt]
                # [추가 보완] 영문 스테로이드 성분명 텍스트 매칭
                if any(k in raw_med_txt for k in ("prednis", "dexamethasone", "methylpred", "cortisol")):
                    matched.append("steroid")
                if not matched:
                    matched = ["metformin"]
                unique_drugs = sorted(set(matched))
                patient_rows.append({
                    "pseudo_code": pid,
                    "dataset_source": "SHANGHAI_T2DM_CGM",
                    "egfr": egfr_val,
                    "is_insulin_user": int("insulin" in unique_drugs),
                    "is_steroid_user": int("steroid" in unique_drugs),
                    "active_drugs": ",".join(unique_drugs),
                    "dur_contra_hits": sum(1 for d in unique_drugs if d in contra_tokens),
                })

        return pd.DataFrame(patient_rows)

    def transform(self, df: pd.DataFrame) -> pd.DataFrame:
        out = df.copy()

        f4_list = []
        f5_list = []
        for _, row in out.iterrows():
            egfr = row["egfr"]
            drugs = [d.strip() for d in str(row["active_drugs"]).split(",") if d.strip()]

            pk_load = 0.0
            oct2_nsaid_score = 0.0
            for d in drugs:
                info = self.DRUG_PK_KB.get(d, {"fe": 0.30, "t_half": 6.0, "oct2": 0, "nephro": 0, "dur_egfr": 30.0})
                rt_mult = self.rowland_tozer_factor(info["fe"], egfr)
                # Rowland-Tozer 반감기 연장 배수 * 신장 배설 의존도(fe) 누적 노출 부하
                pk_load += rt_mult * (1.0 + info["fe"])
                # OCT2 억제, 신독성 플래그, DUR eGFR 금기 임계치 위반 가중 합산
                dur_violation = 1.5 if (pd.notna(egfr) and egfr < info["dur_egfr"]) else 0.0
                oct2_nsaid_score += float(info["oct2"] + info["nephro"] + dur_violation)

            # [추가 보완 1] 인슐린 + 스테로이드 동시 투여 시 고혈당 스파이크 및 용량 조절 스트레스 가산(+1.0)
            if row.get("is_insulin_user", 0) == 1 and row.get("is_steroid_user", 0) == 1:
                oct2_nsaid_score += 1.0

            # [추가 보완 2] 신장내과 Triple Whammy (RAS 억제제 + 이뇨제 + NSAID 3종 동시 투약) 급성 신손상 가산(+2.0)
            has_rasi = any(d in drugs for d in ("losartan", "telmisartan"))
            if has_rasi and ("diuretic" in drugs) and ("nsaid" in drugs):
                oct2_nsaid_score += 2.0

            oct2_nsaid_score += float(row.get("dur_contra_hits", 0)) * 0.5
            f4_list.append(round(pk_load, 3))
            f5_list.append(round(oct2_nsaid_score, 2))

        out["f4_drug_pk_load"] = f4_list
        out["f5_oct2_nsaid_score"] = f5_list

        # 분할 매니페스트 조인 (데이터 누수 차단)
        if os.path.exists(self.manifest_parquet):
            man = pd.read_parquet(self.manifest_parquet)[["dataset_source", "pseudo_code", "split_role"]].drop_duplicates()
            out = out.merge(man, on=["dataset_source", "pseudo_code"], how="left")
        out["split_role"] = out.get("split_role", pd.Series(dtype=str)).fillna("TRAIN")

        return out


if __name__ == "__main__":
    etl = DrugPKFeaturesETL(db_mode="local")
    drug_df = etl.run(
        required_cols=["pseudo_code", "dataset_source", "f4_drug_pk_load", "f5_oct2_nsaid_score", "is_insulin_user", "is_steroid_user"],
        dedup_keys=["dataset_source", "pseudo_code"],
    )
    print("\n[당뇨 특화 보완 완료 - 약물 대사부하 피처(f4~f5) 및 인슐린·스테로이드 요약]")
    print(drug_df[["dataset_source", "pseudo_code", "split_role", "egfr", "is_insulin_user", "is_steroid_user", "active_drugs", "f4_drug_pk_load", "f5_oct2_nsaid_score"]].head(10))
    print("\n[코호트별 f4 ~ f5 및 인슐린·스테로이드 비율 요약]")
    print(drug_df.groupby("dataset_source")[["egfr", "is_insulin_user", "is_steroid_user", "f4_drug_pk_load", "f5_oct2_nsaid_score"]].mean().round(3))