import { useEffect, useState } from "react";
import { Link } from "react-router";
import { useAuth } from "../auth/AuthProvider";

interface DrugAlert {
  severity?: string;
  ingredient?: string;
  threshold_egfr?: string;
  mechanism?: string;
  action?: string;
}

interface MealItem {
  food_name: string;
  role?: string;
  recommended_grams: number;
  kcal?: number;
  sodium_mg?: number;
  potassium_mg?: number;
  phosphorus_mg?: number;
  protein_g?: number;
}

interface MealSet {
  set_name: string;
  items: MealItem[];
  totals?: Record<string, number>;
}

interface KidneyEvaluateResponse {
  prediction: { predicted_next_egfr?: number; decision_tier?: string };
  dur: { drug_renal_alerts?: DrugAlert[] };
  diet: { meal_set_options?: MealSet[]; meal_sets?: MealSet[] };
  reports: { patient_friendly_report?: string; clinician_cdss_summary?: string };
}

export default function KidneyCdssPage() {
  const { accessToken } = useAuth();
  const [baselineEgfr, setBaselineEgfr] = useState(38.0);
  const [weightKg, setWeightKg] = useState(68.0);
  const [drugsText, setDrugsText] = useState("메트포르민, 이부프로펜");
  const [supplementText, setSupplementText] = useState("칼륨 500mg 마그네슘 200mg");
  const [glycemicCv, setGlycemicCv] = useState(36.0);
  const [tirOutRate, setTirOutRate] = useState(0.32);
  const [dbBadge, setDbBadge] = useState<string>("DB 동기화 확인 중...");
  const [reportTab, setReportTab] = useState<"patient" | "clinician">("patient");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<KidneyEvaluateResponse | null>(null);

  useEffect(() => {
    const token = accessToken || localStorage.getItem("access_token");
    if (!token) {
      setDbBadge("기본 프리셋 모드");
      return;
    }
    fetch("/api/kidney/me-context", {
      headers: { Authorization: `Bearer ${token}` },
    })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (!data) {
          setDbBadge("기본 프리셋 모드");
          return;
        }
        setGlycemicCv(Number(data.f1_glycemic_cv ?? 36.0));
        setTirOutRate(Number(data.f3_tir_out_rate ?? 0.32));
        if (Array.isArray(data.drug_tokens) && data.drug_tokens.length > 0) {
          setDrugsText(data.drug_tokens.join(", "));
        }
        setDbBadge(`${data.glucose_source} · 약물 ${data.drugs_from_db ? "DB 연동" : "샘플 적용"}`);
      })
      .catch(() => setDbBadge("기본 프리셋 모드"));
  }, [accessToken]);

  const handleEvaluate = async () => {
    setLoading(true);
    setError(null);
    try {
      const payload = {
        patient_features: {
          baseline_egfr: Number(baselineEgfr),
          delta_t_days: 90.0,
          f1_glycemic_cv: glycemicCv,
          f2_glycemic_iauc: 135.0,
          f3_tir_out_rate: tirOutRate,
          f4_drug_pk_load: 0.55,
          f5_oct2_nsaid_score: 0.45,
          f6_sodium_excess: 1.3,
          f7_potassium_load: 0.65,
          f8_protein_phos_load: 0.85,
          f9_hemodynamic_load: 0.5,
          total_renal_burden_index: 1.48,
        },
        weight_kg: Number(weightKg),
        drug_tokens: drugsText.split(",").map((s) => s.trim()).filter(Boolean),
        supplement_ocr_text: supplementText,
        meal_nutrition: { protein_g: 22.0, sodium_mg: 650.0, potassium_mg: 520.0, phosphorus_mg: 240.0 },
        excluded_foods: [],
        pinned_foods: [],
        enable_remote_llm: false,
      };
      const res = await fetch("/api/kidney/evaluate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!res.ok) throw new Error(`API 오류 (${res.status})`);
      setResult(await res.json());
    } catch (err) {
      setError(err instanceof Error ? err.message : "평가 중 오류가 발생했습니다.");
    } finally {
      setLoading(false);
    }
  };

  const drugAlerts = result?.dur?.drug_renal_alerts ?? [];
  const mealSets = result?.diet?.meal_set_options ?? result?.diet?.meal_sets ?? [];

  return (
    <div style={{ padding: "20px", maxWidth: "480px", margin: "0 auto", paddingBottom: "96px", fontFamily: "inherit" }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "8px" }}>
        <h2 style={{ margin: 0, fontSize: "20px" }}>신장·대사 위험도 & 맞춤 식이</h2>
        <Link to="/home" style={{ fontSize: "14px", color: "#0f766e", textDecoration: "none", fontWeight: 600 }}>← 홈</Link>
      </div>
      <div style={{ fontSize: "12px", color: "#0f766e", background: "#f0fdfa", padding: "6px 10px", borderRadius: "8px", marginBottom: "14px", display: "inline-block", fontWeight: 600 }}>
        데이터 연동: {dbBadge} (CV {glycemicCv}% / TIR이탈 {Math.round(tirOutRate * 100)}%)
      </div>

      <div style={{ background: "#fff", borderRadius: "16px", padding: "16px", boxShadow: "0 1px 4px rgba(0,0,0,0.06)", marginBottom: "16px" }}>
        <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "10px", marginBottom: "10px" }}>
          <div>
            <label style={{ display: "block", fontSize: "12px", fontWeight: 600, marginBottom: "4px" }}>기저 eGFR</label>
            <input type="number" value={baselineEgfr} onChange={(e) => setBaselineEgfr(Number(e.target.value))} style={{ width: "100%", padding: "8px", borderRadius: "8px", border: "1px solid #d1d5db", boxSizing: "border-box" }} />
          </div>
          <div>
            <label style={{ display: "block", fontSize: "12px", fontWeight: 600, marginBottom: "4px" }}>체중 (kg)</label>
            <input type="number" value={weightKg} onChange={(e) => setWeightKg(Number(e.target.value))} style={{ width: "100%", padding: "8px", borderRadius: "8px", border: "1px solid #d1d5db", boxSizing: "border-box" }} />
          </div>
        </div>

        <label style={{ display: "block", fontSize: "12px", fontWeight: 600, marginBottom: "4px" }}>복용 약물 (쉼표 구분)</label>
        <input type="text" value={drugsText} onChange={(e) => setDrugsText(e.target.value)} style={{ width: "100%", padding: "8px", marginBottom: "10px", borderRadius: "8px", border: "1px solid #d1d5db", boxSizing: "border-box" }} />

        <label style={{ display: "block", fontSize: "12px", fontWeight: 600, marginBottom: "4px" }}>영양제 성분 (OCR 텍스트)</label>
        <input type="text" value={supplementText} onChange={(e) => setSupplementText(e.target.value)} style={{ width: "100%", padding: "8px", marginBottom: "14px", borderRadius: "8px", border: "1px solid #d1d5db", boxSizing: "border-box" }} />

        <button onClick={handleEvaluate} disabled={loading} style={{ width: "100%", padding: "12px", background: "#0f766e", color: "#fff", border: "none", borderRadius: "10px", fontWeight: 700, cursor: "pointer" }}>
          {loading ? "5.3~5.6 CDSS 파이프라인 분석 중..." : "신장 위험도 · DUR · 맞춤 식단 분석"}
        </button>
        {error && <p style={{ color: "#dc2626", fontSize: "13px", marginTop: "8px" }}>{error}</p>}
      </div>

      {result && (
        <div style={{ display: "flex", flexDirection: "column", gap: "14px" }}>
          <div style={{ background: "#f0fdfa", border: "1px solid #99f6e4", borderRadius: "14px", padding: "14px" }}>
            <div style={{ fontSize: "13px", fontWeight: 700, color: "#115e59", marginBottom: "6px" }}>1. 90일 후 예측 eGFR & 위험 등급</div>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline" }}>
              <span style={{ fontSize: "24px", fontWeight: 800, color: "#0f766e" }}>{result.prediction.predicted_next_egfr ?? "-"} <small style={{ fontSize: "12px", fontWeight: 500 }}>mL/min/1.73m²</small></span>
              <span style={{ background: "#fef3c7", color: "#92400e", padding: "4px 10px", borderRadius: "999px", fontSize: "12px", fontWeight: 700 }}>
                {result.prediction.decision_tier ?? "-"}
              </span>
            </div>
          </div>

          <div style={{ background: "#fffbeb", border: "1px solid #fde68a", borderRadius: "14px", padding: "14px" }}>
            <div style={{ fontSize: "13px", fontWeight: 700, color: "#92400e", marginBottom: "8px" }}>
              2. 약물 · 건기식 복합 DUR 점검 ({drugAlerts.length}건 주의)
            </div>
            {drugAlerts.map((alert, idx) => (
              <div key={idx} style={{ background: "#fff", borderRadius: "10px", padding: "10px", marginBottom: "8px", border: "1px solid #fcd34d" }}>
                <div style={{ display: "flex", justifyContent: "space-between", fontSize: "12px", fontWeight: 700, color: "#b45309", marginBottom: "4px" }}>
                  <span>{alert.ingredient}</span>
                  <span>{alert.severity}</span>
                </div>
                <p style={{ margin: "0 0 4px", fontSize: "12px", color: "#374151" }}>{alert.mechanism}</p>
                <p style={{ margin: 0, fontSize: "12px", fontWeight: 600, color: "#0f766e" }}>권고: {alert.action}</p>
              </div>
            ))}
          </div>

          <div style={{ background: "#fff", border: "1px solid #e5e7eb", borderRadius: "14px", padding: "14px" }}>
            <div style={{ fontSize: "13px", fontWeight: 700, color: "#111827", marginBottom: "10px" }}>3. MILP 잔여 영양 예산 맞춤 식단 ({mealSets.length}세트)</div>
            {mealSets.map((setItem, idx) => (
              <div key={idx} style={{ background: "#f9fafb", border: "1px solid #e5e7eb", borderRadius: "10px", padding: "10px", marginBottom: "10px" }}>
                <div style={{ fontSize: "13px", fontWeight: 700, color: "#0f766e", marginBottom: "6px" }}>{setItem.set_name}</div>
                <div style={{ display: "flex", flexDirection: "column", gap: "4px", marginBottom: "6px" }}>
                  {setItem.items?.map((food, fIdx) => (
                    <div key={fIdx} style={{ display: "flex", justifyContent: "space-between", fontSize: "12px", background: "#fff", padding: "6px 8px", borderRadius: "6px" }}>
                      <span><strong>{food.food_name}</strong> ({Math.round(food.recommended_grams)}g)</span>
                      <span style={{ color: "#6b7280" }}>Na {Math.round(food.sodium_mg ?? 0)}mg · K {Math.round(food.potassium_mg ?? 0)}mg</span>
                    </div>
                  ))}
                </div>
                {setItem.totals && (
                  <div style={{ fontSize: "11px", color: "#4b5563", borderTop: "1px dashed #d1d5db", paddingTop: "4px" }}>
                    합계: {Math.round(setItem.totals.kcal ?? 0)}kcal | 단백질 {setItem.totals.protein_g}g | Na {Math.round(setItem.totals.sodium_mg ?? 0)}mg | K {Math.round(setItem.totals.potassium_mg ?? 0)}mg | P {Math.round(setItem.totals.phosphorus_mg ?? 0)}mg
                  </div>
                )}
              </div>
            ))}
          </div>

          <div style={{ background: "#f8fafc", border: "1px solid #cbd5e1", borderRadius: "14px", padding: "14px" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "8px" }}>
              <span style={{ fontSize: "13px", fontWeight: 700, color: "#1e293b" }}>4. 근거 기반 임상 요약 리포트</span>
              <div style={{ display: "flex", gap: "4px" }}>
                <button onClick={() => setReportTab("patient")} style={{ padding: "4px 8px", fontSize: "11px", borderRadius: "6px", border: "none", background: reportTab === "patient" ? "#0f766e" : "#e2e8f0", color: reportTab === "patient" ? "#fff" : "#334155", cursor: "pointer" }}>환자용</button>
                <button onClick={() => setReportTab("clinician")} style={{ padding: "4px 8px", fontSize: "11px", borderRadius: "6px", border: "none", background: reportTab === "clinician" ? "#0f766e" : "#e2e8f0", color: reportTab === "clinician" ? "#fff" : "#334155", cursor: "pointer" }}>의료진용</button>
              </div>
            </div>
            <div style={{ fontSize: "12px", lineHeight: 1.6, color: "#334155", whiteSpace: "pre-wrap", wordBreak: "break-word", overflowX: "hidden", background: "#fff", padding: "10px", borderRadius: "8px", border: "1px solid #e2e8f0" }}>
              {reportTab === "patient"
                ? (result.reports.patient_friendly_report ?? "").replace(/={10,}/g, "────────────────────")
                : (result.reports.clinician_cdss_summary ?? "").replace(/={10,}/g, "────────────────────")}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
