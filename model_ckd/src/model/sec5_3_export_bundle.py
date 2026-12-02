import os
import numpy as np
import pandas as pd
import torch
import torch.nn as nn
from torch.utils.data import TensorDataset, DataLoader
from sklearn.preprocessing import StandardScaler

MART_PATH = "data/processed/stats_validation/mart_for_r.csv"
OUT_DIR = "data/processed/models_5_3"
os.makedirs(OUT_DIR, exist_ok=True)

FEATURE_COLS = [
    "baseline_egfr", "delta_t_days",
    "f1_glycemic_cv", "f2_glycemic_iauc", "f3_tir_out_rate",
    "f4_drug_pk_load", "f5_oct2_nsaid_score",
    "f6_sodium_excess", "f7_potassium_load", "f8_protein_phos_load",
    "f9_hemodynamic_load", "total_renal_burden_index"
]

class TabularPatchTST(nn.Module):
    def __init__(self, num_features, d_model=64, nhead=4, num_layers=2, dropout=0.1):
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

def main():
    df = pd.read_csv(MART_PATH)
    long_df = df.dropna(subset=["target_next_egfr", "target_rapid_decline"]).copy().reset_index(drop=True)

    medians = long_df[FEATURE_COLS].median().to_dict()
    X = long_df[FEATURE_COLS].fillna(medians).values
    y_reg = long_df["target_next_egfr"].values.astype(float)
    y_cls = long_df["target_rapid_decline"].values.astype(int)

    pos_weight = (y_cls == 0).sum() / max((y_cls == 1).sum(), 1)
    scaler = StandardScaler()
    X_scaled = scaler.fit_transform(X)

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    torch.manual_seed(42)
    model = TabularPatchTST(num_features=len(FEATURE_COLS)).to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=1e-3, weight_decay=1e-4)
    loss_reg_fn = nn.HuberLoss(delta=5.0)
    loss_cls_fn = nn.BCEWithLogitsLoss(pos_weight=torch.tensor([pos_weight], device=device))

    dl = DataLoader(TensorDataset(
        torch.tensor(X_scaled, dtype=torch.float32),
        torch.tensor(y_reg, dtype=torch.float32),
        torch.tensor(y_cls, dtype=torch.float32),
    ), batch_size=64, shuffle=True)

    model.train()
    for _ in range(40):
        for bx, by_reg, by_cls in dl:
            bx, by_reg, by_cls = bx.to(device), by_reg.to(device), by_cls.to(device)
            optimizer.zero_grad()
            out_reg, out_cls = model(bx)
            loss = loss_reg_fn(out_reg, by_reg) + 10.0 * loss_cls_fn(out_cls, by_cls)
            loss.backward()
            optimizer.step()

    model.eval()
    bundle = {
        "model_arch": "TabularPatchTST",
        "hyperparams": {"num_features": len(FEATURE_COLS), "d_model": 64, "nhead": 4, "num_layers": 2, "dropout": 0.1},
        "feature_cols": FEATURE_COLS,
        "feature_medians": medians,
        "scaler_mean": scaler.mean_.tolist(),
        "scaler_scale": scaler.scale_.tolist(),
        "safety_thresholds": {
            "q75_f9": float(long_df["f9_hemodynamic_load"].quantile(0.75)),
            "q75_f5": float(long_df["f5_oct2_nsaid_score"].quantile(0.75)),
            "med_f1": float(long_df["f1_glycemic_cv"].median()),
            "med_f3": float(long_df["f3_tir_out_rate"].median()),
            "med_f6": float(long_df["f6_sodium_excess"].median()),
        },
        "tier_cutoffs": {"caution": 0.35, "hold": 0.65, "dip_attenuation": 0.75},
        "state_dict": {k: v.cpu() for k, v in model.state_dict().items()},
        "train_samples": len(long_df),
    }

    save_path = os.path.join(OUT_DIR, "patchtst_deploy_bundle.pt")
    torch.save(bundle, save_path)
    print(f"[완료] 배포용 PatchTST 번들 저장 완료: {save_path} (학습 행수: {len(long_df)}건, Device: {device})")

if __name__ == "__main__":
    main()