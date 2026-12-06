import { RECORDS_CHANGED } from "../measurementApi";
import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router";
import { useAuth } from "../auth/AuthProvider";

type SlotKey = "morning" | "lunch" | "dinner" | "bedtime";
type ViewMode = "timeline" | "table";

interface SlotEntry {
  preGlucose: string;
  postGlucose: string;
  meds: string;
  meal: string;
  memo: string;
}

type DayNotebook = Record<SlotKey, SlotEntry>;

const SLOTS: { key: SlotKey; label: string; short: string; timeHint: string }[] = [
  { key: "morning", label: "아침 식사", short: "아침", timeHint: "06:00~10:59" },
  { key: "lunch", label: "점심 식사", short: "점심", timeHint: "11:00~15:59" },
  { key: "dinner", label: "저녁 식사", short: "저녁", timeHint: "16:00~20:59" },
  { key: "bedtime", label: "취침 전", short: "취침전", timeHint: "21:00~23:59" },
];

function emptyNotebook(): DayNotebook {
  return {
    morning: { preGlucose: "", postGlucose: "", meds: "", meal: "", memo: "" },
    lunch: { preGlucose: "", postGlucose: "", meds: "", meal: "", memo: "" },
    dinner: { preGlucose: "", postGlucose: "", meds: "", meal: "", memo: "" },
    bedtime: { preGlucose: "", postGlucose: "", meds: "", meal: "", memo: "" },
  };
}

function getKstHour(iso: string): number {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return 12;
  return (d.getUTCHours() + 9) % 24;
}

function slotByHour(hour: number): SlotKey {
  if (hour < 11) return "morning";
  if (hour < 16) return "lunch";
  if (hour < 21) return "dinner";
  return "bedtime";
}

export default function DailyHealthNotebook({ date }: { date: string }) {
  const { token } = useAuth();
  const [viewMode, setViewMode] = useState<ViewMode>("timeline");
  const [editingSlot, setEditingSlot] = useState<SlotKey | null>(null);
  const [kidneySummary, setKidneySummary] = useState<{ egfr?: number; drugs?: string[] }>({});
  const [autoGlucose, setAutoGlucose] = useState<Partial<Record<SlotKey, { pre?: string; post?: string }>>>({});
  const [autoMeals, setAutoMeals] = useState<Partial<Record<SlotKey, string>>>({});

  const storageKey = `fitif_notebook_v1_${date}`;
  const [manual, setManual] = useState<DayNotebook>(() => {
    try {
      const saved = localStorage.getItem(storageKey);
      return saved ? { ...emptyNotebook(), ...JSON.parse(saved) } : emptyNotebook();
    } catch {
      return emptyNotebook();
    }
  });

  useEffect(() => {
    try {
      const saved = localStorage.getItem(storageKey);
      setManual(saved ? { ...emptyNotebook(), ...JSON.parse(saved) } : emptyNotebook());
    } catch {
      setManual(emptyNotebook());
    }
    setEditingSlot(null);
  }, [storageKey]);

  useEffect(() => {
    if (!token) return;
    const controller = new AbortController();

    const startAt = encodeURIComponent(`${date}T00:00:00+09:00`);
    const endAt = encodeURIComponent(`${date}T23:59:59+09:00`);

    fetch(`/api/glucose/readings?start_at=${startAt}&end_at=${endAt}&limit=100`, {
      headers: { Authorization: `Bearer ${token}` },
      signal: controller.signal,
    })
      .then((r) => (r.ok ? r.json() : null))
      .then((raw) => {
        const list = Array.isArray(raw) ? raw : (raw?.readings ?? raw?.items ?? []);
        const mapped: Partial<Record<SlotKey, { pre?: string; post?: string }>> = {};
        for (const item of list) {
          const val = item?.glucose_mg_dl ?? item?.value_mg_dl ?? item?.glucose ?? item?.value;
          const ts = item?.measured_at ?? item?.recorded_at ?? item?.timestamp ?? item?.created_at;
          if (val == null || !ts) continue;
          const slot = slotByHour(getKstHour(String(ts)));
          const ctx = String(item?.measurement_context ?? item?.context ?? item?.meal_timing ?? "").toLowerCase();
          const cur = mapped[slot] ?? {};
          const isPost = ctx.includes("post") || ctx.includes("식후") || ctx.includes("after");
          if (isPost) {
            cur.post = String(Math.round(Number(val)));
          } else if (!cur.pre) {
            cur.pre = String(Math.round(Number(val)));
          } else {
            cur.post = String(Math.round(Number(val)));
          }
          mapped[slot] = cur;
        }
        setAutoGlucose(mapped);
      })
      .catch(() => {});

    fetch("/api/kidney/context", {
      headers: { Authorization: `Bearer ${token}` },
      signal: controller.signal,
    })
      .then((r) => (r.ok ? r.json() : null))
      .then((ctx) => {
        if (!ctx) return;
        setKidneySummary({
          egfr: ctx.patient_features?.baseline_egfr ?? ctx.baseline_egfr ?? ctx.egfr,
          drugs: Array.isArray(ctx.drug_tokens) ? ctx.drug_tokens : [],
        });
      })
      .catch(() => {});

    const refreshMeals = () => {
      const todayKst = new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Seoul" }).format(new Date());
      if (date !== todayKst) {
        setAutoMeals({});
        return;
      }
      fetch("/api/kidney/meals/today", {
        headers: { Authorization: `Bearer ${token}` },
      })
        .then((r) => (r.ok ? r.json() : null))
        .then((data) => {
          const items = Array.isArray(data?.items) ? data.items : [];
          const bySlot: Partial<Record<SlotKey, string[]>> = {};
          for (const item of items) {
            const mt = String(item?.meal_type ?? "dinner").toLowerCase();
            const slot: SlotKey =
              mt === "breakfast" ? "morning" : mt === "lunch" ? "lunch" : mt === "snack" ? "bedtime" : "dinner";
            const name = String(item?.food_name ?? "").trim();
            if (!name) continue;
            const list = bySlot[slot] ?? [];
            if (!list.includes(name)) list.push(name);
            bySlot[slot] = list;
          }
          const mappedMeals: Partial<Record<SlotKey, string>> = {};
          (Object.keys(bySlot) as SlotKey[]).forEach((k) => {
            mappedMeals[k] = (bySlot[k] ?? []).join(" / ");
          });
          setAutoMeals(mappedMeals);
        })
        .catch(() => {});
    };
    refreshMeals();
    window.addEventListener(RECORDS_CHANGED, refreshMeals);
    window.addEventListener("focus", refreshMeals);
    return () => {
      controller.abort();
      window.removeEventListener(RECORDS_CHANGED, refreshMeals);
      window.removeEventListener("focus", refreshMeals);
    };
  }, [date, token]);

  const merged = useMemo<DayNotebook>(() => {
    const base = emptyNotebook();
    for (const s of SLOTS) {
      const m = manual[s.key];
      const a = autoGlucose[s.key];
      base[s.key] = {
        preGlucose: m.preGlucose || a?.pre || "",
        postGlucose: m.postGlucose || a?.post || "",
        meds: m.meds,
        meal: m.meal || autoMeals[s.key] || "",
        memo: m.memo,
      };
    }
    return base;
  }, [manual, autoGlucose, autoMeals]);

  const updateSlot = (slot: SlotKey, field: keyof SlotEntry, value: string) => {
    setManual((prev) => {
      const next: DayNotebook = {
        ...prev,
        [slot]: { ...prev[slot], [field]: value },
      };
      try {
        localStorage.setItem(storageKey, JSON.stringify(next));
      } catch {}
      return next;
    });
  };

  return (
    <div style={{ marginTop: "14px", paddingTop: "14px", borderTop: "1px solid #e2e8f0" }}>
      {/* 상단 수첩 헤더 + 1안/2안 토글 */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "8px", marginBottom: "10px", flexWrap: "wrap" }}>
        <strong style={{ fontSize: "14px", color: "#0f172a" }}>시간대별 건강 수첩</strong>
        <div style={{ display: "inline-flex", background: "#f1f5f9", padding: "2px", borderRadius: "8px", gap: "2px" }}>
          <button
            type="button"
            onClick={() => setViewMode("timeline")}
            style={{
              padding: "4px 9px",
              fontSize: "11px",
              fontWeight: 700,
              border: "none",
              borderRadius: "6px",
              cursor: "pointer",
              background: viewMode === "timeline" ? "#0f766e" : "transparent",
              color: viewMode === "timeline" ? "#fff" : "#475569",
            }}
          >
            타임라인
          </button>
          <button
            type="button"
            onClick={() => setViewMode("table")}
            style={{
              padding: "4px 9px",
              fontSize: "11px",
              fontWeight: 700,
              border: "none",
              borderRadius: "6px",
              cursor: "pointer",
              background: viewMode === "table" ? "#0f766e" : "transparent",
              color: viewMode === "table" ? "#fff" : "#475569",
            }}
          >
            4열 수첩표
          </button>
        </div>
      </div>

      {/* 신장 요약 + 맞춤 식단 변경 바로가기 */}
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          gap: "8px",
          background: "#f0fdfa",
          border: "1px solid #ccfbf1",
          borderRadius: "10px",
          padding: "8px 10px",
          marginBottom: "10px",
          fontSize: "12px",
        }}
      >
        <div style={{ color: "#115e59", whiteSpace: "nowrap" }}>
          <strong>오늘 기록된 식단</strong> ({Object.values(autoMeals).filter(Boolean).length}끼)
        </div>
        <Link
          to="/diet"
          style={{
            color: "#0f766e",
            fontWeight: 800,
            textDecoration: "none",
            whiteSpace: "nowrap",
            fontSize: "12px",
          }}
        >
          추천 식단 불러오기 →
        </Link>
      </div>

      {/* 1안: 세로 타임라인 카드 */}
      {viewMode === "timeline" && (
        <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
          {SLOTS.map(({ key, label, timeHint }) => {
            const entry = merged[key];
            const isEditing = editingSlot === key;
            const hasAny = Boolean(entry.preGlucose || entry.postGlucose || entry.meds || entry.meal || entry.memo);

            return (
              <div
                key={key}
                style={{
                  background: "#f8fafc",
                  border: isEditing ? "1.5px solid #0f766e" : "1px solid #e2e8f0",
                  borderRadius: "10px",
                  padding: "10px",
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: hasAny || isEditing ? "6px" : 0 }}>
                  <div>
                    <strong style={{ fontSize: "13px", color: "#0f172a" }}>{label}</strong>
                    <span style={{ fontSize: "11px", color: "#64748b", marginLeft: "6px" }}>{timeHint}</span>
                  </div>
                  <button
                    type="button"
                    onClick={() => setEditingSlot(isEditing ? null : key)}
                    style={{
                      padding: "3px 8px",
                      fontSize: "11px",
                      fontWeight: 700,
                      borderRadius: "6px",
                      border: "1px solid #cbd5e1",
                      background: isEditing ? "#0f766e" : "#fff",
                      color: isEditing ? "#fff" : "#475569",
                      cursor: "pointer",
                    }}
                  >
                    {isEditing ? "완료" : "기록"}
                  </button>
                </div>

                {!isEditing && hasAny && (
                  <div style={{ display: "grid", gap: "4px", fontSize: "12px", color: "#334155" }}>
                    {(entry.preGlucose || entry.postGlucose) && (
                      <div>
                        <span style={{ color: "#64748b" }}>혈당: </span>
                        <strong>
                          {entry.preGlucose ? `식전 ${entry.preGlucose}` : "식전 -"}
                          {key !== "bedtime" ? ` → 식후 ${entry.postGlucose || "-"}` : ""}
                        </strong>{" "}
                        mg/dL
                      </div>
                    )}
                    {entry.meds && (
                      <div><span style={{ color: "#64748b" }}>약/인슐린: </span>{entry.meds}</div>
                    )}
                    {entry.meal && (
                      <div><span style={{ color: "#64748b" }}>식단: </span>{entry.meal}</div>
                    )}
                    {entry.memo && (
                      <div><span style={{ color: "#64748b" }}>메모: </span>{entry.memo}</div>
                    )}
                  </div>
                )}

                {!isEditing && !hasAny && (
                  <div style={{ fontSize: "11px", color: "#94a3b8", marginTop: "2px" }}>기록 없음</div>
                )}

                {isEditing && (
                  <div style={{ display: "grid", gap: "6px", marginTop: "6px" }}>
                    <div style={{ display: "grid", gridTemplateColumns: key === "bedtime" ? "1fr" : "1fr 1fr", gap: "6px" }}>
                      <input
                        type="number"
                        placeholder={key === "bedtime" ? "취침전 혈당" : "식전 혈당"}
                        value={manual[key].preGlucose}
                        onChange={(e) => updateSlot(key, "preGlucose", e.target.value)}
                        style={{ padding: "6px 8px", fontSize: "12px", borderRadius: "6px", border: "1px solid #cbd5e1", width: "100%", boxSizing: "border-box" }}
                      />
                      {key !== "bedtime" && (
                        <input
                          type="number"
                          placeholder="식후 혈당"
                          value={manual[key].postGlucose}
                          onChange={(e) => updateSlot(key, "postGlucose", e.target.value)}
                          style={{ padding: "6px 8px", fontSize: "12px", borderRadius: "6px", border: "1px solid #cbd5e1", width: "100%", boxSizing: "border-box" }}
                        />
                      )}
                    </div>
                    <input
                      type="text"
                      placeholder="약 / 인슐린 (예: 메트포르민, 피:10)"
                      value={manual[key].meds}
                      onChange={(e) => updateSlot(key, "meds", e.target.value)}
                      style={{ padding: "6px 8px", fontSize: "12px", borderRadius: "6px", border: "1px solid #cbd5e1", width: "100%", boxSizing: "border-box" }}
                    />
                    <input
                      type="text"
                      placeholder="식단 (예: 현미밥, 찐계란, 나물)"
                      value={manual[key].meal || autoMeals[key] || ""}
                      onChange={(e) => updateSlot(key, "meal", e.target.value)}
                      style={{ padding: "6px 8px", fontSize: "12px", borderRadius: "6px", border: "1px solid #cbd5e1", width: "100%", boxSizing: "border-box" }}
                    />
                    <input
                      type="text"
                      placeholder="특이사항 (운동, 간식, 컨디션)"
                      value={manual[key].memo}
                      onChange={(e) => updateSlot(key, "memo", e.target.value)}
                      style={{ padding: "6px 8px", fontSize: "12px", borderRadius: "6px", border: "1px solid #cbd5e1", width: "100%", boxSizing: "border-box" }}
                    />
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* 2안: 4열 당뇨 수첩표 */}
      {viewMode === "table" && (
        <div>
          <div style={{ overflowX: "auto", border: "1px solid #cbd5e1", borderRadius: "10px", background: "#fff" }}>
            <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "11px", tableLayout: "fixed" }}>
              <thead>
                <tr style={{ background: "#0f766e", color: "#fff" }}>
                  <th style={{ width: "44px", padding: "6px 4px", borderRight: "1px solid rgba(255,255,255,0.2)" }}>구분</th>
                  {SLOTS.map((s) => (
                    <th
                      key={s.key}
                      onClick={() => setEditingSlot(editingSlot === s.key ? null : s.key)}
                      style={{ padding: "6px 4px", cursor: "pointer", borderRight: "1px solid rgba(255,255,255,0.2)" }}
                    >
                      {s.short}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                <tr style={{ borderBottom: "1px solid #e2e8f0" }}>
                  <td style={{ padding: "6px 4px", fontWeight: 700, background: "#f8fafc", color: "#475569", borderRight: "1px solid #e2e8f0" }}>혈당</td>
                  {SLOTS.map((s) => {
                    const e = merged[s.key];
                    return (
                      <td
                        key={s.key}
                        onClick={() => setEditingSlot(s.key)}
                        style={{ padding: "6px 4px", textAlign: "center", cursor: "pointer", borderRight: "1px solid #e2e8f0", wordBreak: "break-word" }}
                      >
                        {e.preGlucose || e.postGlucose ? (
                          <strong>
                            {e.preGlucose || "-"}
                            {s.key !== "bedtime" ? ` / ${e.postGlucose || "-"}` : ""}
                          </strong>
                        ) : (
                          <span style={{ color: "#cbd5e1" }}>-</span>
                        )}
                      </td>
                    );
                  })}
                </tr>
                <tr style={{ borderBottom: "1px solid #e2e8f0" }}>
                  <td style={{ padding: "6px 4px", fontWeight: 700, background: "#f8fafc", color: "#475569", borderRight: "1px solid #e2e8f0" }}>약</td>
                  {SLOTS.map((s) => (
                    <td
                      key={s.key}
                      onClick={() => setEditingSlot(s.key)}
                      style={{ padding: "6px 4px", textAlign: "center", cursor: "pointer", borderRight: "1px solid #e2e8f0", wordBreak: "break-word" }}
                    >
                      {merged[s.key].meds || <span style={{ color: "#cbd5e1" }}>-</span>}
                    </td>
                  ))}
                </tr>
                <tr style={{ borderBottom: "1px solid #e2e8f0" }}>
                  <td style={{ padding: "6px 4px", fontWeight: 700, background: "#f8fafc", color: "#475569", borderRight: "1px solid #e2e8f0" }}>식단</td>
                  {SLOTS.map((s) => (
                    <td
                      key={s.key}
                      onClick={() => setEditingSlot(s.key)}
                      style={{ padding: "6px 4px", textAlign: "center", cursor: "pointer", borderRight: "1px solid #e2e8f0", wordBreak: "break-word" }}
                    >
                      {merged[s.key].meal || <span style={{ color: "#cbd5e1" }}>-</span>}
                    </td>
                  ))}
                </tr>
                <tr>
                  <td style={{ padding: "6px 4px", fontWeight: 700, background: "#f8fafc", color: "#475569", borderRight: "1px solid #e2e8f0" }}>메모</td>
                  {SLOTS.map((s) => (
                    <td
                      key={s.key}
                      onClick={() => setEditingSlot(s.key)}
                      style={{ padding: "6px 4px", textAlign: "center", cursor: "pointer", borderRight: "1px solid #e2e8f0", wordBreak: "break-word" }}
                    >
                      {merged[s.key].memo || <span style={{ color: "#cbd5e1" }}>-</span>}
                    </td>
                  ))}
                </tr>
              </tbody>
            </table>
          </div>
          <div style={{ fontSize: "11px", color: "#64748b", marginTop: "4px", textAlign: "right" }}>
            * 칸을 누르면 해당 시간대 기록을 수정할 수 있어요.
          </div>

          {editingSlot && (
            <div style={{ marginTop: "8px", padding: "10px", background: "#f8fafc", border: "1.5px solid #0f766e", borderRadius: "10px", display: "grid", gap: "6px" }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <strong style={{ fontSize: "12px", color: "#0f766e" }}>
                  {SLOTS.find((s) => s.key === editingSlot)?.label} 수정
                </strong>
                <button
                  type="button"
                  onClick={() => setEditingSlot(null)}
                  style={{ padding: "2px 8px", fontSize: "11px", fontWeight: 700, borderRadius: "6px", border: "none", background: "#0f766e", color: "#fff", cursor: "pointer" }}
                >
                  완료
                </button>
              </div>
              <div style={{ display: "grid", gridTemplateColumns: editingSlot === "bedtime" ? "1fr" : "1fr 1fr", gap: "6px" }}>
                <input
                  type="number"
                  placeholder={editingSlot === "bedtime" ? "취침전 혈당" : "식전 혈당"}
                  value={manual[editingSlot].preGlucose}
                  onChange={(e) => updateSlot(editingSlot, "preGlucose", e.target.value)}
                  style={{ padding: "6px 8px", fontSize: "12px", borderRadius: "6px", border: "1px solid #cbd5e1", width: "100%", boxSizing: "border-box" }}
                />
                {editingSlot !== "bedtime" && (
                  <input
                    type="number"
                    placeholder="식후 혈당"
                    value={manual[editingSlot].postGlucose}
                    onChange={(e) => updateSlot(editingSlot, "postGlucose", e.target.value)}
                    style={{ padding: "6px 8px", fontSize: "12px", borderRadius: "6px", border: "1px solid #cbd5e1", width: "100%", boxSizing: "border-box" }}
                  />
                )}
              </div>
              <input
                type="text"
                placeholder="약 / 인슐린"
                value={manual[editingSlot].meds}
                onChange={(e) => updateSlot(editingSlot, "meds", e.target.value)}
                style={{ padding: "6px 8px", fontSize: "12px", borderRadius: "6px", border: "1px solid #cbd5e1", width: "100%", boxSizing: "border-box" }}
              />
              <input
                type="text"
                placeholder="식단"
                value={manual[editingSlot].meal || autoMeals[editingSlot] || ""}
                onChange={(e) => updateSlot(editingSlot, "meal", e.target.value)}
                style={{ padding: "6px 8px", fontSize: "12px", borderRadius: "6px", border: "1px solid #cbd5e1", width: "100%", boxSizing: "border-box" }}
              />
              <input
                type="text"
                placeholder="메모"
                value={manual[editingSlot].memo}
                onChange={(e) => updateSlot(editingSlot, "memo", e.target.value)}
                style={{ padding: "6px 8px", fontSize: "12px", borderRadius: "6px", border: "1px solid #cbd5e1", width: "100%", boxSizing: "border-box" }}
              />
            </div>
          )}
        </div>
      )}
    </div>
  );
}