import os
import re
import json
import numpy as np
import pandas as pd
from scipy.optimize import milp, LinearConstraint, Bounds
from typing import Dict, Any, List, Optional


class PublicKoreanFoodMasterBuilder:
    """[FIT-IF 5.5 - Part A] 공공데이터포털 원재료성식품 + 음식 표준데이터 통합 순수 한식 마스터 ETL"""

    RAW_FILES = [
        ("data/raw/food_kr/전국통합식품영양성분정보_원재료성식품_표준데이터.csv", "원재료성식품_표준DB"),
        ("data/raw/food_kr/전국통합식품영양성분정보_음식_표준데이터.csv", "음식_표준DB"),
    ]

    UNSUITABLE_EXCLUDE = [
        "국", "탕", "찌개", "전골", "해장국", "육개장", "설렁탕", "곰탕", "갈비탕", "삼계탕", "추어탕", "매운탕",
        "김치", "깍두기", "동치미", "겉절이", "젓갈", "장아찌", "단무지", "절임", "피클",
        "튀김", "강정", "돈까스", "탕수육", "치킨", "너겟", "핫도그", "피자", "햄버거", "샌드위치", "토스트",
        "라면", "짜장", "짬뽕", "우동", "냉면", "국수", "스파게티", "파스타", "당면", "칼국수", "수제비",
        "빵", "케이크", "도넛", "과자", "쿠키", "사탕", "초콜릿", "아이스크림", "떡", "한과", "정과", "약과",
        "음료", "주스", "탄산", "커피", "차", "우유", "요구르트", "치즈", "아이스", "슬러시",
        "기름", "오일", "버터", "마가린", "마요네즈", "소스", "드레싱", "양념", "잼", "시럽", "설탕", "꿀",
        "통조림", "햄", "소시지", "베이컨", "어묵", "맛살", "고로케", "라자냐", "김밥", "초밥", "덮밥", "볶음밥", "비빔밥",
        "영지버섯", "상황버섯", "운지버섯", "차가버섯"
    ]

    STAPLE_ROOTS = ["밥", "백미", "현미", "보리", "귀리", "잡곡", "흑미", "기장", "수수"]
    PROTEIN_ROOTS = [
        "두부", "순두부", "연두부", "콩", "달걀", "계란", "닭가슴살", "닭안심", "닭살",
        "대구", "명태", "동태", "북어", "가자미", "조기", "갈치", "삼치", "고등어", "꽁치", "연어", "장어", "임연수"
    ]
    VEG_ROOTS = [
        "나물", "생채", "무침", "볶음", "찜", "숙회",
        "오이", "애호박", "호박", "배추", "양배추", "얼갈이", "상추", "깻잎", "부추", "미나리", "쑥갓", "청경채",
        "숙주", "콩나물", "무", "당근", "연근", "우엉", "가지", "브로콜리", "파프리카", "피망", "버섯", "도라지", "고사리", "취나물", "시래기"
    ]

    def __init__(self, master_csv_path="data/processed/engine_5_5/clean_food_master.csv"):
        self.master_csv_path = master_csv_path

    @staticmethod
    def _parse_base_grams(val: Any) -> float:
        if pd.isna(val):
            return 100.0
        m = re.search(r"(\d+(?:\.\d+)?)", str(val))
        g = float(m.group(1)) if m else 100.0
        return g if g > 0 else 100.0

    @staticmethod
    def _read_csv_auto(path: str) -> pd.DataFrame:
        for enc in ["cp949", "utf-8-sig", "euc-kr", "utf-8"]:
            try:
                return pd.read_csv(path, encoding=enc, low_memory=False)
            except Exception:
                continue
        raise RuntimeError(f"CSV 인코딩 판독 실패: {path}")

    def build_or_load_master(self, force_rebuild: bool = True) -> pd.DataFrame:
        if os.path.exists(self.master_csv_path) and not force_rebuild:
            return pd.read_csv(self.master_csv_path, encoding="utf-8-sig")

        frames = []
        for path, tag in self.RAW_FILES:
            if not os.path.exists(path):
                raise FileNotFoundError(f"필수 공공데이터 파일이 없습니다: {path}")
            sub_df = self._read_csv_auto(path)
            sub_df["_source_tag"] = tag
            frames.append(sub_df)

        df = pd.concat(frames, ignore_index=True)

        for col in ["업체명", "제조사명", "수입업체명", "품목제조보고번호"]:
            if col in df.columns:
                mask = df[col].isna() | df[col].astype(str).str.strip().isin(["", "해당없음", "-", "nan", "None"])
                if mask.sum() > 500:
                    df = df[mask].copy()

        num_cols = [
            "에너지(kcal)", "단백질(g)", "탄수화물(g)", "당류(g)",
            "식이섬유(g)", "인(mg)", "칼륨(mg)", "나트륨(mg)"
        ]
        for c in num_cols:
            df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0.0).astype(float)

        base_g = np.array([self._parse_base_grams(v) for v in df["영양성분함량기준량"]], dtype=float)
        scale = 100.0 / base_g
        for c in num_cols:
            df[f"{c}_100g"] = np.round(df[c].to_numpy(dtype=float) * scale, 3)

        df = df[(df["칼륨(mg)_100g"] > 0.0) & (df["인(mg)_100g"] > 0.0)].copy()
        df = df[(df["에너지(kcal)_100g"] >= 15.0) & (df["에너지(kcal)_100g"] <= 380.0)].copy()

        excl_pat = "|".join(map(re.escape, self.UNSUITABLE_EXCLUDE))
        df = df[~df["식품명"].astype(str).str.contains(excl_pat, na=False)].copy()

        def format_korean_name(s: str) -> str:
            parts = re.split(r"[,_]", s.strip())
            main = parts[0].strip()
            if len(parts) > 1:
                sub = parts[1].strip()
                if any(k in sub for k in ["삶은", "찐", "구운", "데친", "볶음", "무침", "나물", "찜", "구이"]):
                    return f"{main}({sub})"
            return main

        df["clean_name"] = df["식품명"].astype(str).apply(format_korean_name)
        df = df[df["clean_name"].str.len().between(2, 12)].copy()
        df = df.drop_duplicates(subset=["clean_name"]).copy()

        def classify_role(name: str) -> str:
            if any(r in name for r in self.STAPLE_ROOTS) and not any(x in name for x in ["볶음", "무침", "조림", "나물"]):
                return "staple"
            if any(r in name for r in self.PROTEIN_ROOTS) and not any(x in name for x in ["나물", "생채"]):
                return "protein_side"
            if any(r in name for r in self.VEG_ROOTS):
                return "veg_side"
            return "other"

        df["meal_role"] = df["clean_name"].apply(classify_role)
        master_df = df[df["meal_role"].isin(["staple", "protein_side", "veg_side"])].copy()

        keep_cols = [
            "식품코드", "clean_name", "meal_role",
            "에너지(kcal)_100g", "단백질(g)_100g", "탄수화물(g)_100g", "당류(g)_100g",
            "식이섬유(g)_100g", "인(mg)_100g", "칼륨(mg)_100g", "나트륨(mg)_100g",
            "_source_tag"
        ]
        master_df = master_df[keep_cols].rename(columns={"_source_tag": "데이터구분명"}).reset_index(drop=True)
        os.makedirs(os.path.dirname(self.master_csv_path), exist_ok=True)
        master_df.to_csv(self.master_csv_path, index=False, encoding="utf-8-sig")
        return master_df


class DietMILPOptimizer:
    """[FIT-IF 5.5 - Part B] 동적 후보 슬라이싱 + 사용자 제외/고정(Reroll) 지원 MILP 식단 역설계 엔진"""

    def optimize_meal_sets(
        self,
        master_df: pd.DataFrame,
        remaining_budget: Dict[str, float],
        num_sets: int = 3,
        max_meal_kcal: float = 600.0,
        max_sugar_g: float = 10.0,
        min_dishes: int = 3,
        max_dishes: int = 4,
        excluded_foods: Optional[List[str]] = None,
        pinned_foods: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        excluded_set = set(excluded_foods or [])
        pinned_set = set(pinned_foods or [])

        # 1) 사용자 제외(Reroll) 메뉴 사전 차단
        working_df = master_df[~master_df["clean_name"].isin(excluded_set)].copy()

        # 2) 잔여 예산 안전 필터링
        max_na_100g = max(remaining_budget.get("sodium_mg", 300.0) * 1.5, 180.0)
        max_k_100g = max(remaining_budget.get("potassium_mg", 500.0) * 1.5, 350.0)
        max_p_100g = max(remaining_budget.get("protein_g", 8.0) * 2.5, 15.0)

        filtered = working_df[
            (working_df["나트륨(mg)_100g"] <= max_na_100g)
            & (working_df["칼륨(mg)_100g"] <= max_k_100g)
            & (working_df["단백질(g)_100g"] <= max_p_100g)
            & (working_df["당류(g)_100g"] <= 8.0)
        ].copy()

        # 고정 핀(pinned_foods) 메뉴는 필터와 무관하게 무조건 후보에 포함
        pinned_rows = working_df[working_df["clean_name"].isin(pinned_set)].copy()

        sliced_parts = [pinned_rows]
        for role in ["staple", "protein_side", "veg_side"]:
            sub = filtered[filtered["meal_role"] == role].copy()
            sub["safety_rank_score"] = (
                sub["에너지(kcal)_100g"] * 0.5
                + sub["식이섬유(g)_100g"] * 12.0
                - sub["나트륨(mg)_100g"] * 0.4
                - sub["칼륨(mg)_100g"] * 0.15
                - sub["당류(g)_100g"] * 10.0
            )
            sliced_parts.append(sub.sort_values("safety_rank_score", ascending=False).head(30))

        candidates = pd.concat(sliced_parts, ignore_index=True).drop_duplicates(subset=["clean_name"]).reset_index(drop=True)
        n = len(candidates)
        if n == 0:
            return {"status": "failed", "reason": "조건을 만족하는 순수 식재료가 없습니다."}

        kcal_100 = candidates["에너지(kcal)_100g"].to_numpy(dtype=float)
        fiber_100 = candidates["식이섬유(g)_100g"].to_numpy(dtype=float)
        sugar_100 = candidates["당류(g)_100g"].to_numpy(dtype=float)
        na_100 = candidates["나트륨(mg)_100g"].to_numpy(dtype=float)
        k_100 = candidates["칼륨(mg)_100g"].to_numpy(dtype=float)
        p_100 = candidates["인(mg)_100g"].to_numpy(dtype=float)
        prot_100 = candidates["단백질(g)_100g"].to_numpy(dtype=float)

        c_x = -(kcal_100 * 0.7 + fiber_100 * 12.0 + prot_100 * 3.0 - sugar_100 * 10.0 - na_100 * 0.08)
        c_y = np.zeros(n)
        c = np.concatenate([c_x, c_y])

        integrality = np.concatenate([np.zeros(n), np.ones(n)])
        max_portion = np.where(candidates["meal_role"] == "staple", 2.0, 1.2)
        min_portion = np.where(candidates["meal_role"] == "staple", 0.8, 0.35)

        bounds = Bounds(np.zeros(2 * n), np.concatenate([max_portion, np.ones(n)]))

        base_rows_A = []
        base_lb = []
        base_ub = []

        budget_specs = [
            (na_100, remaining_budget["sodium_mg"]),
            (k_100, remaining_budget["potassium_mg"]),
            (p_100, remaining_budget["phosphorus_mg"]),
            (prot_100, remaining_budget["protein_g"]),
            (sugar_100, max_sugar_g),
            (kcal_100, max_meal_kcal),
        ]
        for vec, limit_val in budget_specs:
            base_rows_A.append(np.concatenate([vec, np.zeros(n)]))
            base_lb.append(-np.inf)
            base_ub.append(float(limit_val))

        base_rows_A.append(np.concatenate([np.zeros(n), np.ones(n)]))
        base_lb.append(float(min_dishes))
        base_ub.append(float(max_dishes))

        is_staple = (candidates["meal_role"] == "staple").astype(float).to_numpy()
        if is_staple.sum() > 0:
            base_rows_A.append(np.concatenate([np.zeros(n), is_staple]))
            base_lb.append(1.0)
            base_ub.append(1.0)

        is_veg = (candidates["meal_role"] == "veg_side").astype(float).to_numpy()
        if is_veg.sum() > 0:
            base_rows_A.append(np.concatenate([np.zeros(n), is_veg]))
            base_lb.append(1.0)
            base_ub.append(2.0)

        is_prot = (candidates["meal_role"] == "protein_side").astype(float).to_numpy()
        if remaining_budget["protein_g"] >= 15.0 and is_prot.sum() > 0:
            base_rows_A.append(np.concatenate([np.zeros(n), is_prot]))
            base_lb.append(1.0)
            base_ub.append(2.0)

        # 사용자 고정 핀(pinned_foods) 강제 포함 제약 (y_i == 1)
        for i in range(n):
            if candidates.iloc[i]["clean_name"] in pinned_set:
                pin_row = np.zeros(2 * n)
                pin_row[n + i] = 1.0
                base_rows_A.append(pin_row)
                base_lb.append(1.0)
                base_ub.append(1.0)

        for i in range(n):
            r_up = np.zeros(2 * n)
            r_up[i] = 1.0
            r_up[n + i] = -max_portion[i]
            base_rows_A.append(r_up)
            base_lb.append(-np.inf)
            base_ub.append(0.0)

            r_lo = np.zeros(2 * n)
            r_lo[i] = 1.0
            r_lo[n + i] = -min_portion[i]
            base_rows_A.append(r_lo)
            base_lb.append(0.0)
            base_ub.append(np.inf)

        set_labels = ["A세트 (추천 1순위: 영양 균형 최적)", "B세트 (대안 2순위: 반찬 변화)", "C세트 (대안 3순위: 또 다른 조합)"]
        generated_sets = []

        for s_idx in range(num_sets):
            constraints = LinearConstraint(np.array(base_rows_A), base_lb, base_ub)
            res = milp(c=c, integrality=integrality, bounds=bounds, constraints=constraints)

            if not res.success or res.x is None:
                break

            x_sol = res.x[:n]
            y_sol = (res.x[n:] > 0.5).astype(float)

            recommended_items = []
            totals = {
                "kcal": 0.0, "carb_g": 0.0, "sugar_g": 0.0, "fiber_g": 0.0,
                "sodium_mg": 0.0, "potassium_mg": 0.0, "phosphorus_mg": 0.0, "protein_g": 0.0
            }

            for i in range(n):
                if y_sol[i] > 0.5 and x_sol[i] > 0.05:
                    grams = round(float(x_sol[i] * 100.0), 1)
                    factor = grams / 100.0
                    row = candidates.iloc[i]
                    item_nut = {
                        "food_name": row["clean_name"],
                        "role": row["meal_role"],
                        "recommended_grams": grams,
                        "kcal": round(float(row["에너지(kcal)_100g"] * factor), 1),
                        "carb_g": round(float(row["탄수화물(g)_100g"] * factor), 1),
                        "sugar_g": round(float(row["당류(g)_100g"] * factor), 1),
                        "fiber_g": round(float(row["식이섬유(g)_100g"] * factor), 1),
                        "sodium_mg": round(float(row["나트륨(mg)_100g"] * factor), 1),
                        "potassium_mg": round(float(row["칼륨(mg)_100g"] * factor), 1),
                        "phosphorus_mg": round(float(row["인(mg)_100g"] * factor), 1),
                        "protein_g": round(float(row["단백질(g)_100g"] * factor), 1),
                    }
                    recommended_items.append(item_nut)
                    for k in totals:
                        totals[k] = round(totals[k] + item_nut[k], 1)

            budget_utilization_pct = {
                k: round((totals[k] / remaining_budget[k]) * 100.0, 1) if remaining_budget[k] > 0 else 0.0
                for k in ["sodium_mg", "potassium_mg", "phosphorus_mg", "protein_g"]
            }

            generated_sets.append({
                "set_name": set_labels[s_idx] if s_idx < len(set_labels) else f"세트 {s_idx+1}",
                "items": recommended_items,
                "totals": totals,
                "budget_utilization_pct": budget_utilization_pct,
            })

            selected_count = int(y_sol.sum())
            cut_row = np.concatenate([np.zeros(n), y_sol])
            base_rows_A.append(cut_row)
            base_lb.append(-np.inf)
            base_ub.append(float(max(selected_count - 2, 1)))

        return {
            "status": "optimal" if len(generated_sets) > 0 else "infeasible",
            "total_master_pool": len(master_df),
            "active_candidate_pool": n,
            "excluded_applied": list(excluded_set),
            "pinned_applied": list(pinned_set),
            "remaining_budget_input": remaining_budget,
            "meal_set_options": generated_sets,
        }


def run_dual_scenario_validation():
    print("=" * 85)
    print(" [FIT-IF 5.5 최종] 공공 표준 DB 마스터 & 제외/고정(Reroll) API 시뮬레이션 검증")
    print("=" * 85)

    builder = PublicKoreanFoodMasterBuilder()
    master_df = builder.build_or_load_master(force_rebuild=True)
    print(f"[1단계: 공공 표준 한식·원재료 마스터 구축 완료] 총 {len(master_df)}종:")
    print(f"  -> 역할별 분포: {master_df['meal_role'].value_counts().to_dict()}")

    optimizer = DietMILPOptimizer()

    with open("data/processed/engine_5_4/sec5_4_dur_validation_sample.json", "r", encoding="utf-8") as f:
        dur_data = json.load(f)
    budget_severe = dur_data["remaining_nutrition_budget_for_milp"]

    budget_mild = {
        "sodium_mg": 1200.0,
        "potassium_mg": 1500.0,
        "phosphorus_mg": 500.0,
        "protein_g": 30.0,
    }

    # 기본 1차 추천 (Case 1 & Case 2)
    res_severe = optimizer.optimize_meal_sets(master_df, budget_severe, num_sets=3, max_meal_kcal=550.0)
    res_mild = optimizer.optimize_meal_sets(master_df, budget_mild, num_sets=3, max_meal_kcal=650.0)

    # 가상 사용자 리롤(Reroll) 시뮬레이션: Case 1의 1순위(A세트) 반찬을 제외하고 재추천 호출!
    first_set_foods = [it["food_name"] for it in res_severe["meal_set_options"][0]["items"]]
    res_severe_reroll = optimizer.optimize_meal_sets(
        master_df,
        budget_severe,
        num_sets=3,
        max_meal_kcal=550.0,
        excluded_foods=first_set_foods,
    )

    for title, res in [
        ("Case 1 (1차 기본 추천): 중증 신기능 저하 환자 (eGFR 22.76)", res_severe),
        (f"Case 1-Reroll (사용자 제외 시뮬레이션: {first_set_foods} 제외 후 재추천)", res_severe_reroll),
        ("Case 2 (1차 기본 추천): 일반 당뇨 초기 환자 (eGFR 68.0)", res_mild),
    ]:
        print("\n" + "-" * 85)
        print(f"[{title}] 상태: {res['status']} (전체 {res.get('total_master_pool')}종 중 안전후보 {res.get('active_candidate_pool')}종)")
        for mset in res.get("meal_set_options", []):
            print(f"  ■ {mset['set_name']}")
            for it in mset["items"]:
                print(
                    f"     * [{it['role']}] {it['food_name']} : {it['recommended_grams']}g "
                    f"(열량 {it['kcal']}kcal | 당 {it['sugar_g']}g | Na {it['sodium_mg']}mg, K {it['potassium_mg']}mg, P {it['phosphorus_mg']}mg, 단백질 {it['protein_g']}g)"
                )
            print(f"     -> 합계: {mset['totals']} | 소진율: {mset['budget_utilization_pct']}")

    out_path = "data/processed/engine_5_5/sec5_5_milp_diet_sample.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "case1_severe_ckd": res_severe,
                "case1_severe_ckd_reroll": res_severe_reroll,
                "case2_mild_dm": res_mild,
            },
            f,
            ensure_ascii=False,
            indent=2,
        )
    print(f"\n[완료] 5.5 최종 마스터 및 리롤 API 검증 결과 저장 완료: {out_path}")


if __name__ == "__main__":
    run_dual_scenario_validation()