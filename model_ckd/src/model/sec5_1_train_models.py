# [FIT-IF 5.1] 90일 진료 공백기 유효 eGFR 추정(회귀) 및 장기 급락 예측(분류) 통합 학습 파이프라인
# - 환자 단위(GroupKFold, 5-Fold) 교차 검증으로 데이터 누수 원천 차단
# - 로컬(Windows WDAC 통과 엔진) 및 Linux GPU 서버(SSH: LightGBM + PatchTST) 자동 감지 지원

import os
import warnings
import numpy as np
import pandas as pd
from sklearn.model_selection import GroupKFold
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import (
    mean_squared_error, mean_absolute_error, r2_score,
    roc_auc_score, average_precision_score, f1_score
)
import xgboost as xgb

warnings.filterwarnings("ignore")

# 선택적 라이브러리 동적 로드 (서버 SSH 환경에서 LightGBM / PyTorch 자동 활성화)
HAS_LGBM = False
try:
    import lightgbm as lgb
    HAS_LGBM = True
except Exception:
    pass

HAS_TORCH = False
try:
    import torch
    import torch.nn as nn
    from torch.utils.data import TensorDataset, DataLoader
    HAS_TORCH = True
except Exception:
    pass

MART_PATH = "data/processed/stats_validation/mart_for_r.csv"
OUT_DIR = "data/processed/models_5_1"
os.makedirs(OUT_DIR, exist_ok=True)

FEATURE_COLS = [
    "baseline_egfr", "delta_t_days",
    "f1_glycemic_cv", "f2_glycemic_iauc", "f3_tir_out_rate",
    "f4_drug_pk_load", "f5_oct2_nsaid_score",
    "f6_sodium_excess", "f7_potassium_load", "f8_protein_phos_load",
    "f9_hemodynamic_load", "total_renal_burden_index"
]


if HAS_TORCH:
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


def train_eval_patchtst(X_tr, y_reg_tr, y_cls_tr, X_va, pos_weight_val, epochs=35, batch_size=64):
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    scaler = StandardScaler()
    X_tr_s = scaler.fit_transform(X_tr)
    X_va_s = scaler.transform(X_va)

    ds_tr = TensorDataset(
        torch.tensor(X_tr_s, dtype=torch.float32),
        torch.tensor(y_reg_tr, dtype=torch.float32),
        torch.tensor(y_cls_tr, dtype=torch.float32),
    )
    dl_tr = DataLoader(ds_tr, batch_size=batch_size, shuffle=True)

    torch.manual_seed(42)
    model = TabularPatchTST(num_features=X_tr.shape[1]).to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=1e-3, weight_decay=1e-4)
    loss_reg_fn = nn.HuberLoss(delta=5.0)
    loss_cls_fn = nn.BCEWithLogitsLoss(pos_weight=torch.tensor([pos_weight_val], device=device))

    model.train()
    for _ in range(epochs):
        for bx, by_reg, by_cls in dl_tr:
            bx, by_reg, by_cls = bx.to(device), by_reg.to(device), by_cls.to(device)
            optimizer.zero_grad()
            out_reg, out_cls = model(bx)
            loss = loss_reg_fn(out_reg, by_reg) + 10.0 * loss_cls_fn(out_cls, by_cls)
            loss.backward()
            optimizer.step()

    model.eval()
    with torch.no_grad():
        va_t = torch.tensor(X_va_s, dtype=torch.float32, device=device)
        pred_reg, logit_cls = model(va_t)
        return pred_reg.cpu().numpy(), torch.sigmoid(logit_cls).cpu().numpy()


def main():
    print("=" * 80)
    print(" [FIT-IF 5.1] 90일 진료 공백기 유효 eGFR 추정 & 장기 급락 예측 (5-Fold GroupKFold)")
    print("=" * 80)
    print(f"실행 환경 감지 -> LightGBM: {'활성' if HAS_LGBM else '비활성(서버 SSH 대기)'} | "
          f"XGBoost: 활성 | PyTorch(PatchTST): {'활성(' + ('CUDA' if torch.cuda.is_available() else 'CPU') + ')' if HAS_TORCH else '비활성(서버 SSH 대기)'}")

    df = pd.read_csv(MART_PATH)
    long_df = df.dropna(subset=["target_next_egfr", "target_rapid_decline"]).copy().reset_index(drop=True)

    X = long_df[FEATURE_COLS].fillna(long_df[FEATURE_COLS].median()).values
    y_reg = long_df["target_next_egfr"].values.astype(float)
    y_cls = long_df["target_rapid_decline"].values.astype(int)
    groups = long_df["pseudo_code"].values

    neg_cnt = (y_cls == 0).sum()
    pos_cnt = (y_cls == 1).sum()
    pos_weight = neg_cnt / max(pos_cnt, 1)
    print(f"학습 데이터: {len(long_df)}행 | 고유 환자: {len(np.unique(groups))}명 | 급락 양성비율: {pos_cnt}/{len(y_cls)} ({pos_cnt/len(y_cls)*100:.1f}%)\n")

    gkf = GroupKFold(n_splits=5)

    # XGBoost Depth-wise 기본형 + Lossguide(LightGBM 방식 리프 중심 트리) 2종 기본 탑재
    models = ["XGBoost_Depthwise", "XGBoost_Lossguide"]
    if HAS_LGBM:
        models.append("LightGBM")
    if HAS_TORCH:
        models.append("PatchTST")

    oof_reg = {m: np.zeros(len(long_df)) for m in models}
    oof_cls = {m: np.zeros(len(long_df)) for m in models}

    for fold, (tr_idx, va_idx) in enumerate(gkf.split(X, y_cls, groups), 1):
        X_tr, X_va = X[tr_idx], X[va_idx]
        yr_tr, yr_va = y_reg[tr_idx], y_reg[va_idx]
        yc_tr, yc_va = y_cls[tr_idx], y_cls[va_idx]

        # 1) XGBoost Depthwise (표준 깊이 우선 트리)
        xgb_reg = xgb.XGBRegressor(
            n_estimators=300, max_depth=5, learning_rate=0.05,
            subsample=0.8, colsample_bytree=0.8, tree_method="hist", grow_policy="depthwise",
            random_state=42 + fold, n_jobs=-1
        )
        xgb_reg.fit(X_tr, yr_tr)
        oof_reg["XGBoost_Depthwise"][va_idx] = xgb_reg.predict(X_va)

        xgb_cls = xgb.XGBClassifier(
            n_estimators=300, max_depth=5, learning_rate=0.05,
            subsample=0.8, colsample_bytree=0.8, tree_method="hist", grow_policy="depthwise",
            scale_pos_weight=pos_weight, eval_metric="logloss", random_state=42 + fold, n_jobs=-1
        )
        xgb_cls.fit(X_tr, yc_tr)
        oof_cls["XGBoost_Depthwise"][va_idx] = xgb_cls.predict_proba(X_va)[:, 1]

        # 2) XGBoost Lossguide (LightGBM과 동일한 리프 중심 분할 알고리즘)
        lgb_like_reg = xgb.XGBRegressor(
            n_estimators=300, max_leaves=31, max_depth=0, learning_rate=0.05,
            subsample=0.8, colsample_bytree=0.8, tree_method="hist", grow_policy="lossguide",
            random_state=142 + fold, n_jobs=-1
        )
        lgb_like_reg.fit(X_tr, yr_tr)
        oof_reg["XGBoost_Lossguide"][va_idx] = lgb_like_reg.predict(X_va)

        lgb_like_cls = xgb.XGBClassifier(
            n_estimators=300, max_leaves=31, max_depth=0, learning_rate=0.05,
            subsample=0.8, colsample_bytree=0.8, tree_method="hist", grow_policy="lossguide",
            scale_pos_weight=pos_weight, eval_metric="logloss", random_state=142 + fold, n_jobs=-1
        )
        lgb_like_cls.fit(X_tr, yc_tr)
        oof_cls["XGBoost_Lossguide"][va_idx] = lgb_like_cls.predict_proba(X_va)[:, 1]

        # 3) LightGBM (서버 SSH 환경에서 자동 활성화)
        if HAS_LGBM:
            lgb_reg = lgb.LGBMRegressor(
                n_estimators=300, max_depth=6, learning_rate=0.05,
                subsample=0.8, colsample_bytree=0.8, random_state=42 + fold, verbose=-1
            )
            lgb_reg.fit(X_tr, yr_tr)
            oof_reg["LightGBM"][va_idx] = lgb_reg.predict(X_va)

            lgb_cls = lgb.LGBMClassifier(
                n_estimators=300, max_depth=6, learning_rate=0.05,
                subsample=0.8, colsample_bytree=0.8, scale_pos_weight=pos_weight,
                random_state=42 + fold, verbose=-1
            )
            lgb_cls.fit(X_tr, yc_tr)
            oof_cls["LightGBM"][va_idx] = lgb_cls.predict_proba(X_va)[:, 1]

        # 4) PatchTST (서버 SSH GPU/CPU 환경에서 자동 활성화)
        if HAS_TORCH:
            p_reg, p_prob = train_eval_patchtst(X_tr, yr_tr, yc_tr, X_va, pos_weight)
            oof_reg["PatchTST"][va_idx] = p_reg
            oof_cls["PatchTST"][va_idx] = p_prob

        print(f"  [Fold {fold}/5 완료] 검증 환자수: {len(np.unique(groups[va_idx]))}명")

    oof_reg["Ensemble_Mean"] = np.mean([oof_reg[m] for m in models], axis=0)
    oof_cls["Ensemble_Mean"] = np.mean([oof_cls[m] for m in models], axis=0)
    all_models = models + ["Ensemble_Mean"]

    summary_rows = []
    for m in all_models:
        rmse = np.sqrt(mean_squared_error(y_reg, oof_reg[m]))
        mae = mean_absolute_error(y_reg, oof_reg[m])
        r2 = r2_score(y_reg, oof_reg[m])

        auroc = roc_auc_score(y_cls, oof_cls[m])
        prauc = average_precision_score(y_cls, oof_cls[m])
        best_f1, best_th = 0.0, 0.5
        for th in np.arange(0.20, 0.81, 0.05):
            score = f1_score(y_cls, (oof_cls[m] >= th).astype(int))
            if score > best_f1:
                best_f1, best_th = score, th

        summary_rows.append({
            "Model": m,
            "Reg_RMSE": round(rmse, 3),
            "Reg_MAE": round(mae, 3),
            "Reg_R2": round(r2, 4),
            "Cls_AUROC": round(auroc, 4),
            "Cls_PRAUC": round(prauc, 4),
            "Cls_F1": round(best_f1, 4),
            "Best_Threshold": round(best_th, 2)
        })

    res_df = pd.DataFrame(summary_rows)
    print("\n" + "=" * 80)
    print(" [5.1 최종 Out-of-Fold 예측 성능 비교표 (환자 단위 5-Fold)]")
    print("=" * 80)
    print(res_df.to_string(index=False))

    res_df.to_csv(os.path.join(OUT_DIR, "sec5_1_model_comparison.csv"), index=False, encoding="utf-8-sig")

    oof_save = long_df[["dataset_source", "pseudo_code", "delta_t_days", "baseline_egfr", "target_next_egfr", "target_rapid_decline"]].copy()
    for m in all_models:
        oof_save[f"pred_egfr_{m}"] = np.round(oof_reg[m], 3)
        oof_save[f"pred_prob_{m}"] = np.round(oof_cls[m], 4)
    oof_save.to_csv(os.path.join(OUT_DIR, "sec5_1_oof_predictions.csv"), index=False, encoding="utf-8-sig")

    fi_df = pd.DataFrame({
        "feature": FEATURE_COLS,
        "xgb_reg_importance": np.round(xgb_reg.feature_importances_, 4),
        "xgb_cls_importance": np.round(xgb_cls.feature_importances_, 4)
    }).sort_values("xgb_cls_importance", ascending=False)
    print("\n[XGBoost 12대 입력 피처 상대 중요도 TOP 10]")
    print(fi_df.head(10).to_string(index=False))
    fi_df.to_csv(os.path.join(OUT_DIR, "sec5_1_feature_importance.csv"), index=False, encoding="utf-8-sig")
    print(f"\n[완료] 결과 파일 저장 위치: {OUT_DIR}/")


if __name__ == "__main__":
    main()