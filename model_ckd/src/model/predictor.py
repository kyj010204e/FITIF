import os
import numpy as np

import torch
import torch.nn as nn


class TabularPatchTST(nn.Module):
    def __init__(self, num_features=12, d_model=64, nhead=4, num_layers=2, dropout=0.1):
        super().__init__()
        self.patch_proj = nn.Linear(1, d_model)
        self.pos_embed = nn.Parameter(torch.randn(1, num_features, d_model) * 0.02)
        encoder_layer = nn.TransformerEncoderLayer(
            d_model=d_model, nhead=nhead, dim_feedforward=d_model * 2,
            dropout=dropout, batch_first=True, activation="gelu"
        )
        self.encoder = nn.TransformerEncoder(encoder_layer, num_layers=num_layers)
        self.head_reg = nn.Sequential(nn.Flatten(), nn.Linear(num_features * d_model, 32), nn.GELU(), nn.Linear(32, 1))
        self.head_cls = nn.Sequential(nn.Flatten(), nn.Linear(num_features * d_model, 32), nn.GELU(), nn.Linear(32, 1))

    def forward(self, x):
        tokens = self.patch_proj(x.unsqueeze(-1)) + self.pos_embed
        encoded = self.encoder(tokens)
        return self.head_reg(encoded).squeeze(-1), self.head_cls(encoded).squeeze(-1)


class FitifKidneyPredictor:
    """[FIT-IF 5.3] 배포용 PatchTST 가중치(.pt) + 5.2 Safety Gate + KDIGO 병기 하드 가드 통합 추론 엔진"""

    def __init__(self, bundle_path="data/processed/models_5_3/patchtst_deploy_bundle.pt"):
        if not os.path.exists(bundle_path):
            raise FileNotFoundError(f"모델 번들 파일을 찾을 수 없습니다: {bundle_path}")

        bundle = torch.load(bundle_path, map_location="cpu", weights_only=True)

        self.feature_cols = bundle["feature_cols"]
        self.medians = bundle["feature_medians"]
        self.scaler_mean = np.array(bundle["scaler_mean"], dtype=np.float32)
        self.scaler_scale = np.array(bundle["scaler_scale"], dtype=np.float32)
        self.safety_th = bundle["safety_thresholds"]
        self.cutoffs = bundle["tier_cutoffs"]
        self.hyperparams = bundle["hyperparams"]

        self.model = TabularPatchTST(**self.hyperparams)
        self.model.load_state_dict(bundle["state_dict"])
        self.model.eval()

    def predict_patient(self, patient_features: dict) -> dict:
        row = np.array(
            [float(patient_features.get(col, self.medians[col])) for col in self.feature_cols],
            dtype=np.float32
        )
        row_scaled = (row - self.scaler_mean) / np.where(self.scaler_scale == 0, 1.0, self.scaler_scale)

        with torch.no_grad():
            x_t = torch.tensor(row_scaled[None, :], dtype=torch.float32)
            pred_egfr_t, logit_cls_t = self.model(x_t)
            pred_egfr = float(pred_egfr_t.item())
            raw_prob = float(torch.sigmoid(logit_cls_t).item())

        base_egfr = max(float(patient_features.get("baseline_egfr", self.medians["baseline_egfr"])), 1.0)
        drop_pct = (base_egfr - pred_egfr) / base_egfr

        f9 = float(patient_features.get("f9_hemodynamic_load", self.medians["f9_hemodynamic_load"]))
        f5 = float(patient_features.get("f5_oct2_nsaid_score", self.medians["f5_oct2_nsaid_score"]))
        f1 = float(patient_features.get("f1_glycemic_cv", self.medians["f1_glycemic_cv"]))
        f3 = float(patient_features.get("f3_tir_out_rate", self.medians["f3_tir_out_rate"]))
        f6 = float(patient_features.get("f6_sodium_excess", self.medians["f6_sodium_excess"]))

        is_transient_dip = bool(
            (0.08 <= drop_pct <= 0.25)
            and ((f9 >= self.safety_th["q75_f9"]) or (f5 >= self.safety_th["q75_f5"]))
            and (f1 <= self.safety_th["med_f1"])
            and (f3 <= self.safety_th["med_f3"])
            and (f6 <= self.safety_th["med_f6"])
        )

        cal_prob = raw_prob * self.cutoffs["dip_attenuation"] if is_transient_dip else raw_prob

        # [KDIGO Stage 기반 임상 하드 안전 게이트]
        if (pred_egfr < 30.0) or (drop_pct >= 0.30 and not is_transient_dip):
            tier = "Hold"
            action = "식단 단독 개입 보류 및 의료진 조기 내원 권고 (Stage G4 진입·급락 위험)"
        elif cal_prob >= self.cutoffs["hold"]:
            tier = "Hold"
            action = "식단 단독 개입 보류 및 의료진 조기 내원 권고"
        elif (pred_egfr < 45.0) or (cal_prob >= self.cutoffs["caution"]):
            tier = "Caution"
            action = "개인 잔여 영양 예산 기반 저염·저단백 맞춤형 식단 개입"
        else:
            tier = "Safe"
            action = "일상 식단 및 혈당 모니터링 유지"

        return {
            "baseline_egfr": round(base_egfr, 2),
            "predicted_next_egfr": round(pred_egfr, 2),
            "predicted_drop_pct": round(drop_pct * 100, 1),
            "raw_rapid_decline_prob": round(raw_prob, 4),
            "transient_dip_flag": int(is_transient_dip),
            "calibrated_risk_prob": round(cal_prob, 4),
            "decision_tier": tier,
            "recommended_action": action,
        }


if __name__ == "__main__":
    predictor = FitifKidneyPredictor()
    sample_patient = {
        "baseline_egfr": 52.0, "delta_t_days": 90.0,
        "f1_glycemic_cv": 38.5, "f2_glycemic_iauc": 140.0, "f3_tir_out_rate": 0.34,
        "f4_drug_pk_load": 0.45, "f5_oct2_nsaid_score": 0.20, "f6_sodium_excess": 1.35,
        "f7_potassium_load": 0.60, "f8_protein_phos_load": 0.85, "f9_hemodynamic_load": 0.50,
        "total_renal_burden_index": 1.42,
    }
    print("[FIT-IF 5.3] 실시간 단일 환자 추론 테스트 결과:")
    for k, v in predictor.predict_patient(sample_patient).items():
        print(f"  - {k}: {v}")
