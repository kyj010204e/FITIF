import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router";
import { useAuth } from "../auth/AuthProvider";

interface DrugAlert {
  severity?: string;
  ingredient?: string;
  mechanism?: string;
  action?: string;
}

interface MealItem {
  food_name: string;
  recommended_grams: number;
  sodium_mg?: number;
  potassium_mg?: number;
}

interface MealSet {
  set_name: string;
  items: MealItem[];
  totals?: Record<string, number>;
}

interface SavedSupplement {
  supp_id: number;
  product_name: string;
  potassium_mg: number;
  phosphorus_mg: number;
  sodium_mg: number;
  magnesium_mg: number;
  protein_g: number;
}

interface DailyBudgetInfo {
  caps: Record<string, number>;
  consumed: Record<string, number>;
  remaining: Record<string, number>;
  daily_renal_reserve_pct: number;
}

interface KidneyEvaluateResponse {
  prediction: {
    predicted_next_egfr?: number;
    decision_tier?: string;
  };
  dur: { drug_renal_alerts?: DrugAlert[] };
  diet: { meal_set_options?: MealSet[]; meal_sets?: MealSet[] };
  saved_supplements?: SavedSupplement[];
  daily_budget?: DailyBudgetInfo;
}

const G_STAGES = [
  { key: "G1", label: "정상 (90↑)", desc: "1단계" },
  { key: "G2", label: "경도 (60~89)", desc: "2단계" },
  { key: "G3a", label: "주의 (45~59)", desc: "3a단계" },
  { key: "G3b", label: "중등도 (30~44)", desc: "3b단계" },
  { key: "G4", label: "저하 (15~29)", desc: "4단계" },
  { key: "G5", label: "경계 (15↓)", desc: "5단계" },
];

const A_STAGES = [
  { key: "A1", label: "단백뇨 정상", desc: "30 미만" },
  { key: "A2", label: "단백뇨 주의", desc: "30~299" },
  { key: "A3", label: "단백뇨 높음", desc: "300 이상" },
];

const KDIGO_BG: Record<string, string> = {
  "G1-A1": "#2563eb", "G1-A2": "#65a30d", "G1-A3": "#eab308",
  "G2-A1": "#2563eb", "G2-A2": "#65a30d", "G2-A3": "#eab308",
  "G3a-A1": "#65a30d", "G3a-A2": "#f59e0b", "G3a-A3": "#ea580c",
  "G3b-A1": "#eab308", "G3b-A2": "#ea580c", "G3b-A3": "#ea580c",
  "G4-A1": "#ea580c", "G4-A2": "#ea580c", "G4-A3": "#dc2626",
  "G5-A1": "#b91c1c", "G5-A2": "#b91c1c", "G5-A3": "#b91c1c",
};

function getGIndex(egfr: number): number {
  if (egfr >= 90) return 0;
  if (egfr >= 60) return 1;
  if (egfr >= 45) return 2;
  if (egfr >= 30) return 3;
  if (egfr >= 15) return 4;
  return 5;
}

function getAIndex(uacr: number): number {
  if (uacr < 30) return 0;
  if (uacr < 300) return 1;
  return 2;
}

function simplifyAlertText(alert: DrugAlert): { title: string; badge: string; reason: string; guide: string; removableKeyword?: string } {
  const rawIng = alert.ingredient ?? "";
  if (/metformin|메트포르민/i.test(rawIng)) {
    return {
      title: "메트포르민 (혈당약)",
      badge: "용량 주의",
      reason: "콩팥 여과력이 낮아지면 몸에 약 성분이 쌓여 피로·구토(젖산산증) 위험이 커집니다.",
      guide: "하루 최대 1,000mg 이하로 감량하는지 주치의와 확인하고 3개월마다 피검사를 받으세요.",
    };
  }
  if (/nsaid|소염진통|이부프로펜|나프록센|록소프로펜/i.test(rawIng)) {
    return {
      title: "소염진통제 (이부프로펜 등)",
      badge: "복용 주의",
      reason: "콩팥으로 들어가는 혈관을 수축시켜 일시적으로 여과력을 떨어뜨릴 수 있습니다.",
      guide: "임의로 연속 복용하지 마시고, 통증 시 아세트아미노펜 등 대체약을 약사·의사와 상의하세요.",
      removableKeyword: "이부프로펜",
    };
  }
  if (/칼륨/i.test(rawIng)) {
    return {
      title: rawIng,
      badge: "고칼륨 주의",
      reason: "콩팥에서 칼륨 배출이 느려진 상태라 영양제 칼륨이 더해지면 심장 두근거림을 유발할 수 있습니다.",
      guide: "칼륨이 든 영양제는 잠시 중단하고, 오늘 식사에서도 국물과 생채소를 줄이세요.",
    };
  }
  return {
    title: rawIng || "복용 성분 주의",
    badge: "주의",
    reason: alert.mechanism ?? "콩팥 부담을 높일 수 있는 성분입니다.",
    guide: alert.action ?? "복용량 조절 여부를 전문가와 상의하세요.",
  };
}

function getActionGuide(gIdx: number, delta: number, hasNsaid: boolean, totalK: number): string[] {
  const lines: string[] = [];
  if (delta >= -1.5) {
    lines.push("현재 약물·식단 부담이 안정적이어서 90일 뒤에도 지금 콩팥 여과력이 잘 유지될 전망입니다.");
  } else {
    lines.push(`지금 부담이 이어지면 90일 뒤 여과력이 약 ${Math.abs(delta).toFixed(1)} 낮아질 수 있어 조절이 필요합니다.`);
  }
  if (hasNsaid) {
    lines.push("소염진통제(이부프로펜 등)는 콩팥 혈류를 줄이므로 장기·반복 복용을 피하고 주치의와 상의하세요.");
  }
  if (totalK >= 400) {
    lines.push(`저장된 영양제 칼륨(${Math.round(totalK)}mg)이 반영되어 오늘 식사에서는 국물·생채소·과일을 줄여야 합니다.`);
  } else if (gIdx >= 2) {
    lines.push("국물 요리는 건더기 위주로 드시고, 위 추천 한식 세트 범위 안에서 저녁을 선택하세요.");
  } else {
    lines.push("싱겁게 먹는 습관을 유지하면서 위 추천 식단으로 균형 있게 식사하세요.");
  }
  return lines;
}

export default function KidneyCdssPage() {
  const { token } = useAuth();
  const [baselineEgfr, setBaselineEgfr] = useState("50");
  const [weightKg, setWeightKg] = useState("68");
  const [uacrMgG, setUacrMgG] = useState("45");
  const [drugsText, setDrugsText] = useState("");
  const [supplementText, setSupplementText] = useState("");
  const [savedSupplements, setSavedSupplements] = useState<SavedSupplement[]>([]);
  const [savingSupp, setSavingSupp] = useState(false);

  const [selectedSetIdx, setSelectedSetIdx] = useState<number | null>(null);
  const [editorOpen, setEditorOpen] = useState(false);
  const [seniorLargeText, setSeniorLargeText] = useState(true);
  const [excludedFoods, setExcludedFoods] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<KidneyEvaluateResponse | null>(null);

  const initialReserveRef = useRef<number | null>(null);
  const autoRanRef = useRef(false);

  const runEvaluate = async (
    nextExcluded: string[],
    overrideParams?: {
      egfr?: string;
      weight?: string;
      uacr?: string;
      drugs?: string;
      supps?: SavedSupplement[];
    }
  ) => {
    if (!token) return;
    const egfrVal = overrideParams?.egfr ?? baselineEgfr;
    const weightVal = overrideParams?.weight ?? weightKg;
    const uacrVal = overrideParams?.uacr ?? uacrMgG;
    const drugsVal = overrideParams?.drugs ?? drugsText;

    if (!egfrVal.trim() || !weightVal.trim()) {
      setError("현재 신장 여과력과 체중을 입력해 주세요.");
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const payload = {
        patient_features: {
          baseline_egfr: Number(egfrVal),
          delta_t_days: 90.0,
        },
        weight_kg: Number(weightVal),
        uacr_mg_g: Number(uacrVal || 45),
        drug_tokens: drugsVal.split(",").map((s) => s.trim()).filter(Boolean),
        supplement_ocr_text: "",
        save_supplement_to_db: false,
        excluded_foods: nextExcluded,
        pinned_foods: [],
        use_db_context: true,
      };
      const res = await fetch("/api/kidney/evaluate", {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(typeof data.detail === "string" ? data.detail : `API 오류 (${res.status})`);
      setResult(data);
      setSelectedSetIdx(null);
      if (overrideParams?.supps) {
        setSavedSupplements(overrideParams.supps);
      } else if (Array.isArray(data.saved_supplements)) {
        setSavedSupplements(data.saved_supplements);
      }
      if (initialReserveRef.current === null && data.daily_budget?.daily_renal_reserve_pct != null) {
        initialReserveRef.current = Number(data.daily_budget.daily_renal_reserve_pct);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "분석 중 오류가 발생했습니다.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!token || autoRanRef.current) return;
    autoRanRef.current = true;
    fetch("/api/kidney/context", {
      headers: { Authorization: `Bearer ${token}` },
    })
      .then(async (res) => (res.ok ? res.json() : null))
      .then((ctx) => {
        const nextEgfr = ctx?.patient_features?.baseline_egfr != null ? String(ctx.patient_features.baseline_egfr) : baselineEgfr;
        const nextUacr = ctx?.uacr_mg_g != null ? String(ctx.uacr_mg_g) : uacrMgG;
        const nextDrugs = Array.isArray(ctx?.drug_tokens) && ctx.drug_tokens.length > 0 ? ctx.drug_tokens.join(", ") : drugsText;
        const nextSupps = Array.isArray(ctx?.saved_supplements) ? ctx.saved_supplements : [];
        setBaselineEgfr(nextEgfr);
        setUacrMgG(nextUacr);
        setDrugsText(nextDrugs);
        setSavedSupplements(nextSupps);
        runEvaluate([], { egfr: nextEgfr, uacr: nextUacr, drugs: nextDrugs, supps: nextSupps });
      })
      .catch(() => {
        runEvaluate([]);
      });
  }, [token]);

  const handleSaveSupplementToDb = async () => {
    if (!token || !supplementText.trim() || savingSupp) return;
    const nums = Array.from(supplementText.matchAll(/([0-9]+(?:\.[0-9]+)?)\s*(mg|g)?/gi)).map((m) => {
      const v = parseFloat(m[1] || "0");
      return (m[2] || "mg").toLowerCase() === "g" ? v * 1000 : v;
    });
    const maxMg = nums.length > 0 ? Math.max(...nums) : 0;
    if (maxMg > 3000) {
      const ok = window.confirm(
        `비정상 고용량(${maxMg.toLocaleString()}mg)이 감지되었습니다.\n일반 영양제 1회 함량을 크게 초과하는 이상치입니다. 라벨 오타가 아닌 경우에만 등록하시겠습니까?`
      );
      if (!ok) return;
    }
    setSavingSupp(true);
    setError(null);
    try {
      const res = await fetch("/api/kidney/supplements", {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
        body: JSON.stringify({ raw_ocr_text: supplementText }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "건기식 DB 저장 실패");
      const updatedItems = Array.isArray(data.items) ? data.items : savedSupplements;
      setSavedSupplements(updatedItems);
      setSupplementText("");
      await runEvaluate(excludedFoods, { supps: updatedItems });
    } catch (err) {
      setError(err instanceof Error ? err.message : "건기식 저장 중 오류가 발생했습니다.");
    } finally {
      setSavingSupp(false);
    }
  };

  const handleDeleteSupplement = async (suppId: number) => {
    if (!token) return;
    try {
      const res = await fetch(`/api/kidney/supplements/${suppId}`, {
        method: "DELETE",
        headers: { Authorization: `Bearer ${token}` },
      });
      const data = await res.json();
      if (res.ok && Array.isArray(data.items)) {
        setSavedSupplements(data.items);
        await runEvaluate(excludedFoods, { supps: data.items });
      }
    } catch {}
  };

  const handleSimulateRemoveDrug = (keyword: string) => {
    const filtered = drugsText
      .split(",")
      .map((s) => s.trim())
      .filter((s) => s && !s.toLowerCase().includes(keyword.toLowerCase()));
    const nextDrugs = filtered.join(", ");
    setDrugsText(nextDrugs);
    runEvaluate(excludedFoods, { drugs: nextDrugs });
  };

  const handleResetMealSets = () => {
    const currentFoods = (result?.diet?.meal_set_options ?? result?.diet?.meal_sets ?? [])
      .flatMap((s) => s.items?.map((i) => i.food_name) ?? []);
    const mergedExcluded = Array.from(new Set([...excludedFoods, ...currentFoods]));
    const finalExcluded = mergedExcluded.length > 60 ? currentFoods : mergedExcluded;
    setExcludedFoods(finalExcluded);
    runEvaluate(finalExcluded);
  };

  const mealSets = result?.diet?.meal_set_options ?? result?.diet?.meal_sets ?? [];
  const chosenMealTotals = selectedSetIdx !== null ? mealSets[selectedSetIdx]?.totals : undefined;

  const live = useMemo(() => {
    const bVal = Math.max(5, Number(baselineEgfr || 50));
    const wVal = Math.max(20, Number(weightKg || 68));
    const uVal = Math.max(0, Number(uacrMgG || 45));
    const dbK = savedSupplements.reduce((a, b) => a + (b.potassium_mg || 0), 0);
    const dbP = savedSupplements.reduce((a, b) => a + (b.phosphorus_mg || 0), 0);
    const dbNa = savedSupplements.reduce((a, b) => a + (b.sodium_mg || 0), 0);
    const dbProt = savedSupplements.reduce((a, b) => a + (b.protein_g || 0), 0);

    const hasNsaid = /이부프로펜|나프록센|세레콕시브|록소프로펜|디클로페낙|아스피린|nsaid/i.test(drugsText);
    const estDrop = (hasNsaid ? 2.8 : 0.8) + (dbK / 600) * 1.1;
    const pVal = result?.prediction?.predicted_next_egfr ?? Number(Math.max(5, bVal - estDrop).toFixed(2));

    const caps = result?.daily_budget?.caps ?? {
      protein_g: Number((wVal * (pVal >= 45 ? 0.8 : 0.65)).toFixed(1)),
      sodium_mg: 2000,
      potassium_mg: pVal >= 45 ? 2000 : 1600,
      phosphorus_mg: pVal >= 45 ? 800 : 700,
    };
    const baseRemaining = result?.daily_budget?.remaining ?? {
      protein_g: Math.max(0, Number((caps.protein_g - dbProt).toFixed(1))),
      sodium_mg: Math.max(0, Math.round(caps.sodium_mg - dbNa)),
      potassium_mg: Math.max(0, Math.round(caps.potassium_mg - dbK)),
      phosphorus_mg: Math.max(0, Math.round(caps.phosphorus_mg - dbP)),
    };

    const remaining = chosenMealTotals
      ? {
          protein_g: Math.max(0, Number((baseRemaining.protein_g - (chosenMealTotals.protein_g ?? 0)).toFixed(1))),
          sodium_mg: Math.max(0, Math.round(baseRemaining.sodium_mg - (chosenMealTotals.sodium_mg ?? 0))),
          potassium_mg: Math.max(0, Math.round(baseRemaining.potassium_mg - (chosenMealTotals.potassium_mg ?? 0))),
          phosphorus_mg: Math.max(0, Math.round(baseRemaining.phosphorus_mg - (chosenMealTotals.phosphorus_mg ?? 0))),
        }
      : baseRemaining;

    const reservePct =
      result?.daily_budget?.daily_renal_reserve_pct ??
      Number(Math.max(15, Math.min(98, (pVal / bVal) * 75 - (hasNsaid ? 8 : 0))).toFixed(1));

    const tier =
      result?.prediction?.decision_tier ??
      (pVal < 30 ? "Hold" : pVal < 48 || hasNsaid ? "Caution" : "Safe");

    const baseReserve = initialReserveRef.current ?? reservePct;
    const reserveDelta = Number((reservePct - baseReserve).toFixed(1));

    return {
      bVal,
      pVal,
      uVal,
      caps,
      remaining,
      reservePct,
      reserveDelta,
      tier,
      hasNsaid,
      totalK: dbK,
    };
  }, [baselineEgfr, weightKg, uacrMgG, drugsText, savedSupplements, result, chosenMealTotals]);

  const drugAlerts = result?.dur?.drug_renal_alerts ?? [];

  const g0 = getGIndex(live.bVal);
  const g90 = getGIndex(live.pVal);
  const aCol = getAIndex(live.uVal);

  const cellW = 100;
  const cellH = 36;
  const x0 = aCol * cellW + 32;
  const y0 = g0 * cellH + 18;
  const x90 = aCol * cellW + 68;
  const y90 = g0 === g90 ? g90 * cellH + 18 : g90 * cellH + 18;

  const fsBase = seniorLargeText ? 15 : 13;
  const fsSmall = seniorLargeText ? 13 : 11;

  const signalMap: Record<string, { title: string; badge: string; bg: string; border: string; fg: string }> = {
    Safe: { title: "오늘 신장 상태: 양호", badge: "안전", bg: "#f0fdf4", border: "#86efac", fg: "#166534" },
    Caution: { title: "오늘 신장 상태: 주의 필요", badge: "주의", bg: "#fffbeb", border: "#fcd34d", fg: "#92400e" },
    Hold: { title: "오늘 신장 상태: 즉시 관리", badge: "경고", bg: "#fef2f2", border: "#fca5a5", fg: "#991b1b" },
  };
  const signal = signalMap[live.tier] ?? signalMap.Caution;
  const guideLines = getActionGuide(g90, live.pVal - live.bVal, live.hasNsaid, live.totalK);

  return (
    <div style={{ padding: "16px", maxWidth: "560px", margin: "0 auto", paddingBottom: "96px", fontFamily: "inherit" }}>
      {/* 상단 바 */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "12px" }}>
        <h2 style={{ margin: 0, fontSize: seniorLargeText ? "21px" : "18px", fontWeight: 800, color: "#0f172a" }}>
          내 신장 · 맞춤 식단 가이드
        </h2>
        <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
          <button
            type="button"
            onClick={() => setSeniorLargeText((v) => !v)}
            style={{
              padding: "6px 11px",
              borderRadius: "999px",
              border: "1px solid #0f766e",
              background: seniorLargeText ? "#0f766e" : "#fff",
              color: seniorLargeText ? "#fff" : "#0f766e",
              fontSize: "12px",
              fontWeight: 700,
              cursor: "pointer",
            }}
          >
            {seniorLargeText ? "큰글씨 ON" : "기본글씨"}
          </button>
          <Link to="/home" style={{ fontSize: "13px", color: "#0f766e", textDecoration: "none", fontWeight: 700 }}>
            ← 홈
          </Link>
        </div>
      </div>

      {/* 1. 맨 위 핵심 요약 박스 */}
      <div style={{ background: signal.bg, border: `1.5px solid ${signal.border}`, borderRadius: "16px", padding: "16px", marginBottom: "14px" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "10px" }}>
          <span style={{ fontSize: seniorLargeText ? "18px" : "16px", fontWeight: 800, color: signal.fg }}>
            {signal.title}
          </span>
          <span style={{ background: signal.fg, color: "#fff", padding: "4px 12px", borderRadius: "999px", fontSize: "12px", fontWeight: 800 }}>
            {signal.badge}
          </span>
        </div>

        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "8px", background: "#fff", borderRadius: "12px", padding: "12px", border: "1px solid rgba(15,23,42,0.08)" }}>
          <div>
            <div style={{ fontSize: "12px", color: "#64748b", fontWeight: 600 }}>오늘 신장 여유율</div>
            <div style={{ display: "flex", flexWrap: "wrap", alignItems: "baseline", gap: "6px", marginTop: "2px" }}>
              <span style={{ fontSize: seniorLargeText ? "22px" : "19px", fontWeight: 800, color: "#0f172a" }}>
                {live.reservePct}%
              </span>
              {Math.abs(live.reserveDelta) >= 0.2 && (
                <span style={{
                  fontSize: "11px",
                  fontWeight: 800,
                  padding: "2px 6px",
                  borderRadius: "6px",
                  background: live.reserveDelta > 0 ? "#dcfce7" : "#fee2e2",
                  color: live.reserveDelta > 0 ? "#166534" : "#991b1b",
                }}>
                  {live.reserveDelta > 0 ? `+${live.reserveDelta}%p 부담 완화` : `${live.reserveDelta}%p 감소`}
                </span>
              )}
            </div>
          </div>

          <div style={{ borderLeft: "1px solid #e2e8f0", paddingLeft: "10px" }}>
            <div style={{ fontSize: "12px", color: "#64748b", fontWeight: 600 }}>90일 뒤 여과력 예측</div>
            <div style={{ fontSize: seniorLargeText ? "20px" : "17px", fontWeight: 800, color: "#0f766e", marginTop: "3px" }}>
              {live.bVal} → {live.pVal}
            </div>
          </div>
        </div>

        <button
          type="button"
          onClick={() => setEditorOpen((v) => !v)}
          style={{
            marginTop: "10px",
            width: "100%",
            padding: "9px 12px",
            background: "#fff",
            border: "1px solid #cbd5e1",
            borderRadius: "10px",
            fontSize: fsSmall,
            fontWeight: 700,
            color: "#334155",
            cursor: "pointer",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
          }}
        >
          <span>내 수치 · 복용약 · 영양제 수정 ({savedSupplements.length}건 저장됨)</span>
          <span>{editorOpen ? "접기 ▲" : "열기 ▼"}</span>
        </button>

        {editorOpen && (
          <div style={{ marginTop: "10px", background: "#fff", borderRadius: "12px", padding: "14px", border: "1px solid #cbd5e1" }}>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: "8px", marginBottom: "10px" }}>
              <div>
                <label style={{ display: "block", fontSize: "11px", fontWeight: 700, marginBottom: "3px" }}>현재 여과력</label>
                <input
                  type="number"
                  value={baselineEgfr}
                  onChange={(e) => {
                    setBaselineEgfr(e.target.value);
                    setResult(null);
                  }}
                  style={{ width: "100%", padding: "8px", fontSize: fsBase, borderRadius: "8px", border: "1px solid #cbd5e1", boxSizing: "border-box" }}
                />
              </div>
              <div>
                <label style={{ display: "block", fontSize: "11px", fontWeight: 700, marginBottom: "3px" }}>단백뇨 수치</label>
                <input
                  type="number"
                  value={uacrMgG}
                  onChange={(e) => {
                    setUacrMgG(e.target.value);
                    setResult(null);
                  }}
                  style={{ width: "100%", padding: "8px", fontSize: fsBase, borderRadius: "8px", border: "1px solid #cbd5e1", boxSizing: "border-box" }}
                />
              </div>
              <div>
                <label style={{ display: "block", fontSize: "11px", fontWeight: 700, marginBottom: "3px" }}>체중 (kg)</label>
                <input
                  type="number"
                  value={weightKg}
                  onChange={(e) => {
                    setWeightKg(e.target.value);
                    setResult(null);
                  }}
                  style={{ width: "100%", padding: "8px", fontSize: fsBase, borderRadius: "8px", border: "1px solid #cbd5e1", boxSizing: "border-box" }}
                />
              </div>
            </div>

            <label style={{ display: "block", fontSize: "11px", fontWeight: 700, marginBottom: "3px" }}>복용 중인 약 (쉼표 구분)</label>
            <input
              type="text"
              value={drugsText}
              onChange={(e) => {
                setDrugsText(e.target.value);
                setResult(null);
              }}
              style={{ width: "100%", padding: "8px", fontSize: fsBase, marginBottom: "10px", borderRadius: "8px", border: "1px solid #cbd5e1", boxSizing: "border-box" }}
            />

            <label style={{ display: "block", fontSize: "11px", fontWeight: 700, marginBottom: "3px" }}>영양제 추가 (성분 입력 후 저장)</label>
            <div style={{ display: "flex", gap: "6px", marginBottom: "8px" }}>
              <input
                type="text"
                placeholder="예: 칼륨 500mg 마그네슘 200mg"
                value={supplementText}
                onChange={(e) => setSupplementText(e.target.value)}
                style={{ flex: 1, padding: "8px", fontSize: fsBase, borderRadius: "8px", border: "1px solid #cbd5e1", boxSizing: "border-box" }}
              />
              <button
                type="button"
                onClick={handleSaveSupplementToDb}
                disabled={savingSupp || !supplementText.trim()}
                style={{
                  padding: "0 12px",
                  background: "#1d4ed8",
                  color: "#fff",
                  border: "none",
                  borderRadius: "8px",
                  fontSize: "12px",
                  fontWeight: 700,
                  cursor: "pointer",
                  whiteSpace: "nowrap",
                }}
              >
                {savingSupp ? "저장중" : "DB 저장"}
              </button>
            </div>

            {savedSupplements.length > 0 && (
              <div style={{ display: "flex", flexDirection: "column", gap: "4px", marginBottom: "10px" }}>
                {savedSupplements.map((s) => (
                  <div key={s.supp_id} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", background: "#f8fafc", padding: "6px 9px", borderRadius: "8px", fontSize: "12px" }}>
                    <span>
                      <strong>{s.product_name}</strong> (칼륨 {Math.round(s.potassium_mg)}mg · 인 {Math.round(s.phosphorus_mg)}mg)
                    </span>
                    <button
                      type="button"
                      onClick={() => handleDeleteSupplement(s.supp_id)}
                      style={{ background: "none", border: "none", color: "#dc2626", fontWeight: 700, cursor: "pointer", fontSize: "12px" }}
                    >
                      삭제
                    </button>
                  </div>
                ))}
              </div>
            )}

            <button
              type="button"
              onClick={() => {
                setExcludedFoods([]);
                runEvaluate([]);
                setEditorOpen(false);
              }}
              disabled={loading}
              style={{
                width: "100%",
                padding: "11px",
                background: "#0f766e",
                color: "#fff",
                border: "none",
                borderRadius: "8px",
                fontSize: "14px",
                fontWeight: 800,
                cursor: "pointer",
              }}
            >
              {loading ? "분석 반영 중..." : "변경 내용으로 다시 분석하기"}
            </button>
          </div>
        )}
        {error && <p style={{ color: "#dc2626", fontSize: fsSmall, margin: "8px 0 0", fontWeight: 600 }}>{error}</p>}
      </div>

      {/* 2. 오늘 남은 끼니 안전 허용량 */}
      <div style={{ background: "#fff", border: "1px solid #e2e8f0", borderRadius: "16px", padding: "16px", marginBottom: "14px" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "4px" }}>
          <span style={{ fontSize: seniorLargeText ? "16px" : "14px", fontWeight: 800, color: "#0f172a" }}>
            오늘 남은 끼니 안전 허용량
          </span>
          {selectedSetIdx !== null && (
            <span style={{ fontSize: "11px", fontWeight: 800, color: "#0f766e", background: "#f0fdfa", padding: "3px 8px", borderRadius: "999px" }}>
              선택 식단 차감 반영됨
            </span>
          )}
        </div>
        <p style={{ margin: "0 0 12px", fontSize: fsSmall, color: "#64748b" }}>
          복용 약과 저장된 영양제{selectedSetIdx !== null ? ", 선택한 저녁 식단" : ""}을 뺀 남은 한도입니다.
        </p>

        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "8px" }}>
          {[
            { key: "protein_g", label: "단백질 잔량", unit: "g", color: "#0f766e" },
            { key: "sodium_mg", label: "나트륨 잔량", unit: "mg", color: "#2563eb" },
            { key: "potassium_mg", label: "칼륨 잔량", unit: "mg", color: "#d97706" },
            { key: "phosphorus_mg", label: "인 잔량", unit: "mg", color: "#7c3aed" },
          ].map((item) => {
            const cap = live.caps[item.key] || 1;
            const rem = live.remaining[item.key] ?? 0;
            const pct = Math.max(0, Math.min(100, Math.round((rem / cap) * 100)));
            const isLow = rem <= cap * 0.25;
            return (
              <div key={item.key} style={{ background: "#f8fafc", borderRadius: "10px", padding: "10px", border: "1px solid #e2e8f0" }}>
                <div style={{ display: "flex", justifyContent: "space-between", fontSize: fsSmall, fontWeight: 700, marginBottom: "5px" }}>
                  <span>{item.label}</span>
                  <span style={{ color: isLow ? "#dc2626" : item.color }}>{rem}{item.unit}</span>
                </div>
                <div style={{ width: "100%", height: "8px", background: "#e2e8f0", borderRadius: "999px", overflow: "hidden", marginBottom: "4px" }}>
                  <div style={{ width: `${pct}%`, height: "100%", background: isLow ? "#dc2626" : item.color, transition: "width 0.4s ease" }} />
                </div>
                <div style={{ fontSize: "11px", color: "#64748b" }}>하루 {cap}{item.unit} 중 {pct}% 남음</div>
              </div>
            );
          })}
        </div>
      </div>

      {/* 3. 약물 · 영양제 주의 경보 */}
      {drugAlerts.length > 0 && (
        <div style={{ background: "#fffbeb", border: "1px solid #fde68a", borderRadius: "16px", padding: "16px", marginBottom: "14px" }}>
          <div style={{ fontSize: seniorLargeText ? "16px" : "14px", fontWeight: 800, color: "#92400e", marginBottom: "8px" }}>
            지금 확인해야 할 약 · 영양제 주의 ({drugAlerts.length}건)
          </div>
          {drugAlerts.map((rawAlert, idx) => {
            const info = simplifyAlertText(rawAlert);
            return (
              <div key={idx} style={{ background: "#fff", borderRadius: "10px", padding: "11px", marginBottom: idx === drugAlerts.length - 1 ? 0 : "8px", border: "1px solid #fcd34d" }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: fsSmall, fontWeight: 800, color: "#b45309", marginBottom: "4px" }}>
                  <span>{info.title}</span>
                  <span style={{ background: "#fef3c7", padding: "2px 7px", borderRadius: "6px" }}>{info.badge}</span>
                </div>
                <p style={{ margin: "0 0 5px", fontSize: fsBase, color: "#374151", lineHeight: 1.5 }}>{info.reason}</p>
                <p style={{ margin: 0, fontSize: fsSmall, fontWeight: 700, color: "#0f766e", lineHeight: 1.45 }}>행동 안내: {info.guide}</p>
                {info.removableKeyword && (
                  <button
                    type="button"
                    onClick={() => handleSimulateRemoveDrug(info.removableKeyword!)}
                    disabled={loading}
                    style={{
                      marginTop: "8px",
                      padding: "6px 10px",
                      background: "#0f766e",
                      color: "#fff",
                      border: "none",
                      borderRadius: "7px",
                      fontSize: "12px",
                      fontWeight: 700,
                      cursor: "pointer",
                    }}
                  >
                    이 약 제외하고 다시 계산 ×
                  </button>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* 4. 오늘 추천 한식 세트 + 선택 버튼 + 500종 리셋 버튼 */}
      {mealSets.length > 0 && (
        <div style={{ background: "#fff", border: "1px solid #e2e8f0", borderRadius: "16px", padding: "16px", marginBottom: "14px" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "8px", marginBottom: "10px" }}>
            <span style={{ fontSize: seniorLargeText ? "16px" : "14px", fontWeight: 800, color: "#0f172a" }}>
              오늘 저녁 추천 한식 ({mealSets.length}세트)
            </span>
            <button
              type="button"
              onClick={handleResetMealSets}
              disabled={loading}
              style={{
                padding: "6px 11px",
                background: "#0f766e",
                color: "#fff",
                border: "none",
                borderRadius: "8px",
                fontSize: "12px",
                fontWeight: 700,
                cursor: "pointer",
              }}
            >
              {loading ? "바꾸는 중..." : "↻ 다른 메뉴로 리셋"}
            </button>
          </div>

          {mealSets.map((setItem, idx) => {
            const isSelected = selectedSetIdx === idx;
            return (
              <div
                key={idx}
                style={{
                  background: isSelected ? "#f0fdfa" : "#f8fafc",
                  border: isSelected ? "2px solid #0f766e" : "1px solid #e2e8f0",
                  borderRadius: "12px",
                  padding: "12px",
                  marginBottom: idx === mealSets.length - 1 ? 0 : "10px",
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "8px", marginBottom: "6px" }}>
                  <span style={{ fontSize: fsBase, fontWeight: 800, color: "#0f766e" }}>{setItem.set_name}</span>
                  <button
                    type="button"
                    onClick={() => setSelectedSetIdx(isSelected ? null : idx)}
                    style={{
                      padding: "4px 10px",
                      borderRadius: "8px",
                      border: isSelected ? "none" : "1px solid #0f766e",
                      background: isSelected ? "#0f766e" : "#fff",
                      color: isSelected ? "#fff" : "#0f766e",
                      fontSize: "12px",
                      fontWeight: 700,
                      cursor: "pointer",
                      whiteSpace: "nowrap",
                    }}
                  >
                    {isSelected ? "✓ 선택됨 (해제)" : "이 식단 선택"}
                  </button>
                </div>
                <div style={{ display: "flex", flexDirection: "column", gap: "4px", marginBottom: "7px" }}>
                  {setItem.items?.map((food, fIdx) => (
                    <div key={fIdx} style={{ display: "flex", justifyContent: "space-between", fontSize: fsSmall, background: "#fff", padding: "6px 9px", borderRadius: "8px" }}>
                      <span><strong>{food.food_name}</strong> ({Math.round(food.recommended_grams)}g)</span>
                      <span style={{ color: "#64748b" }}>나트륨 {Math.round(food.sodium_mg ?? 0)}mg · 칼륨 {Math.round(food.potassium_mg ?? 0)}mg</span>
                    </div>
                  ))}
                </div>
                {setItem.totals && (
                  <div style={{ fontSize: "12px", color: "#475569", fontWeight: 600 }}>
                    한 끼 합계: {Math.round(setItem.totals.kcal ?? 0)}kcal · 단백질 {setItem.totals.protein_g}g · 나트륨 {Math.round(setItem.totals.sodium_mg ?? 0)}mg · 칼륨 {Math.round(setItem.totals.potassium_mg ?? 0)}mg
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* 5. 내 신장 단계 변화 (칸 삐져나옴 없는 깔끔한 점·화살표) + 핵심 3줄 요약 */}
      <div style={{ background: "#fff", border: "1px solid #e2e8f0", borderRadius: "16px", padding: "16px" }}>
        <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", gap: "6px", marginBottom: "8px" }}>
          <span style={{ fontSize: seniorLargeText ? "16px" : "14px", fontWeight: 800, color: "#0f172a" }}>
            내 신장 단계 변화
          </span>
          <span style={{ fontSize: "12px", color: "#334155", fontWeight: 700 }}>
            <span style={{ color: "#2563eb" }}>●</span> 현재({Math.round(live.bVal)}) → <span style={{ color: "#991b1b" }}>○</span> 90일 뒤({Math.round(live.pVal)})
          </span>
        </div>

        <div style={{ width: "100%", marginBottom: "12px" }}>
          <div style={{ display: "grid", gridTemplateColumns: "84px repeat(3, 1fr)", gap: "4px", marginBottom: "4px" }}>
            <div />
            {A_STAGES.map((a) => (
              <div key={a.key} style={{ background: "#f1f5f9", borderRadius: "6px", padding: "4px 2px", textAlign: "center" }}>
                <div style={{ fontSize: "11px", fontWeight: 800, color: "#0f172a" }}>{a.label}</div>
                <div style={{ fontSize: "9.5px", color: "#64748b" }}>{a.desc}</div>
              </div>
            ))}
          </div>

          <div style={{ display: "grid", gridTemplateColumns: "84px 1fr", gap: "4px" }}>
            <div style={{ display: "grid", gridTemplateRows: "repeat(6, 34px)", gap: "4px" }}>
              {G_STAGES.map((g) => (
                <div key={g.key} style={{ display: "flex", flexDirection: "column", justifyContent: "center" }}>
                  <span style={{ fontSize: "11px", fontWeight: 800, color: g.key.startsWith("G4") || g.key.startsWith("G5") ? "#b91c1c" : "#1e293b" }}>
                    {g.label}
                  </span>
                  <span style={{ fontSize: "9.5px", color: "#64748b" }}>{g.desc}</span>
                </div>
              ))}
            </div>

            <div style={{ position: "relative", display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gridTemplateRows: "repeat(6, 34px)", gap: "4px" }}>
              {G_STAGES.map((g, rIdx) =>
                A_STAGES.map((a, cIdx) => {
                  const isActive = (rIdx === g0 || rIdx === g90) && cIdx === aCol;
                  return (
                    <div
                      key={`${g.key}-${a.key}`}
                      style={{
                        background: KDIGO_BG[`${g.key}-${a.key}`],
                        borderRadius: "6px",
                        outline: isActive ? "2.5px solid #0f172a" : "none",
                        opacity: isActive ? 1 : 0.85,
                      }}
                    />
                  );
                })
              )}

              <svg viewBox="0 0 300 216" preserveAspectRatio="none" style={{ position: "absolute", inset: 0, width: "100%", height: "100%", pointerEvents: "none" }}>
                <defs>
                  <marker id="patientArrow" markerWidth="6" markerHeight="6" refX="4.5" refY="3" orient="auto">
                    <path d="M0,0 L6,3 L0,6 Z" fill="#0f172a" />
                  </marker>
                </defs>
                <line
                  x1={x0}
                  y1={y0}
                  x2={x90}
                  y2={y90}
                  stroke="#0f172a"
                  strokeWidth="2.4"
                  strokeDasharray="4,2.5"
                  markerEnd="url(#patientArrow)"
                />
                <circle cx={x0} cy={y0} r="5.5" fill="#2563eb" stroke="#ffffff" strokeWidth="1.8" />
                <circle cx={x90} cy={y90} r="6" fill="#ffffff" stroke="#991b1b" strokeWidth="2.5" />
              </svg>
            </div>
          </div>
        </div>

        <div style={{ background: "#f0fdfa", border: "1px solid #99f6e4", borderRadius: "10px", padding: "12px" }}>
          <div style={{ fontSize: fsSmall, fontWeight: 800, color: "#0f766e", marginBottom: "6px" }}>
            오늘 꼭 기억할 3가지
          </div>
          <ul style={{ margin: 0, paddingLeft: "18px", fontSize: fsBase, lineHeight: 1.6, color: "#115e59" }}>
            {guideLines.map((line, i) => (
              <li key={i} style={{ marginBottom: i === guideLines.length - 1 ? 0 : "4px" }}>{line}</li>
            ))}
          </ul>
        </div>
      </div>
    </div>
  );
}