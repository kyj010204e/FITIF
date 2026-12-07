import { ChevronDown } from "lucide-react";
import { useState } from "react";

type Stats = {
  count: number; missing: number; average: number | null; min: number | null; max: number | null;
  latest: { value: number; measured_at: string } | null; trend: string; delta: number | null;
};
type Window = { count: number; fields: Record<string, Stats>; excluded_cgm_points?: number;
  by_context?: Record<string, { count: number }>; unknown_context?: number };
export type Summary = { series: Record<string, {
  unit: string; status: string; last_record_at?: string | null; windows: Record<string, Window>;
}> };
const labels: Record<string, string> = {
  manual_glucose: "수동 혈당", cgm: "연속혈당(CGM)", blood_pressure: "혈압",
  glucose_mg_dl: "혈당", systolic_mm_hg: "수축기", diastolic_mm_hg: "이완기",
  fasting: "공복", before_meal: "식전", after_meal: "식후", bedtime: "취침 전", other: "기타",
};
const freshness: Record<string, string> = { recent: "최근 기록 있음", stale: "오래된 기록", missing: "기록 없음" };
const directions: Record<string, string> = { increasing: "상승", decreasing: "하락", unchanged: "변화 없음", insufficient: "데이터 부족" };

function formatMainSummary(key: string, unit: string, window: Window): string {
  if (window.count === 0) return "기록 없음 · 0건";
  const fields = window.fields;
  if (key === "blood_pressure" && fields.systolic_mm_hg && fields.diastolic_mm_hg) {
    const sys = fields.systolic_mm_hg;
    const dia = fields.diastolic_mm_hg;
    const avg = sys.average !== null && dia.average !== null
      ? `평균 ${sys.average}/${dia.average} ${unit}`
      : null;
    const latest = sys.latest && dia.latest
      ? `최근 ${sys.latest.value}/${dia.latest.value} ${unit}`
      : null;
    return [avg, latest, `${window.count}건`].filter(Boolean).join(" · ");
  }
  const first = Object.values(fields)[0];
  if (!first) return `${window.count}건`;
  const parts: string[] = [];
  if (first.average !== null) parts.push(`평균 ${first.average} ${unit}`);
  if (first.latest) parts.push(`최근 ${first.latest.value}`);
  parts.push(`${window.count}건`);
  return parts.join(" · ");
}

export default function MeasurementSummary({ data }: { data: Summary }) {
  const available = [...new Set(Object.values(data.series).flatMap(series => Object.keys(series.windows)))];
  const [selected, setSelected] = useState("7");
  const [openKeys, setOpenKeys] = useState<Record<string, boolean>>({});
  const day = available.includes(selected) ? selected : available[0];

  const toggleCard = (key: string) => {
    setOpenKeys(prev => ({ ...prev, [key]: !prev[key] }));
  };

  return <section aria-label="기간별 측정 통계">
    <h2>기간별 측정 통계</h2>
    <div className="care-actions" role="group" aria-label="집계 기간">{available.map(value =>
      <button key={value} type="button" aria-pressed={value === day} onClick={() => setSelected(value)}>{value}일</button>)}</div>
    <p>첫 값과 마지막 값의 차이이며, 건강 상태의 개선이나 악화를 뜻하지 않습니다.</p>
    {Object.entries(data.series).map(([key, series]) => {
      const window = series.windows[day];
      if (!window) return null;
      const isOpen = Boolean(openKeys[key]);
      const mainText = formatMainSummary(key, series.unit, window);

      return <div className="care-card" key={key}>
        <button
          type="button"
          onClick={() => toggleCard(key)}
          aria-expanded={isOpen}
          style={{
            width: "100%",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            gap: "8px",
            background: "transparent",
            border: "none",
            padding: 0,
            textAlign: "left",
            cursor: "pointer",
            color: "inherit",
          }}
        >
          <div>
            <h3 style={{ margin: "0 0 4px 0" }}>{labels[key] ?? key} ({series.unit})</h3>
            <div style={{ fontSize: "13px", fontWeight: 600, color: window.count > 0 ? "#0f766e" : "#64748b" }}>
              {mainText}
            </div>
          </div>
          <span
            style={{
              display: "inline-flex",
              alignItems: "center",
              gap: "2px",
              fontSize: "12px",
              color: "#64748b",
              whiteSpace: "nowrap",
              flexShrink: 0,
            }}
          >
            {isOpen ? "접기" : "상세"}
            <ChevronDown
              size={16}
              aria-hidden="true"
              style={{
                transform: isOpen ? "rotate(180deg)" : "rotate(0deg)",
                transition: "transform 0.15s ease",
              }}
            />
          </span>
        </button>

        {isOpen && (
          <div style={{ marginTop: "12px", paddingTop: "10px", borderTop: "1px solid #e2e8f0" }}>
            <p>{freshness[series.status] ?? "상태 미확인"} · {window.count}건
              {series.last_record_at && <> · 마지막 기록 {new Date(series.last_record_at).toLocaleString("ko-KR")}</>}</p>
            {window.by_context && <p>{Object.entries(window.by_context).map(([name, group]) =>
              (labels[name] ?? name) + " " + group.count + "건").join(" · ")} · 미확인 {window.unknown_context ?? 0}건</p>}
            {!!window.excluded_cgm_points && <p>집계 제외 CGM {window.excluded_cgm_points}건</p>}
            {Object.entries(window.fields).map(([field, s]) => <div key={field}>
              <h4>{labels[field] ?? field}</h4>
              <p>유효 {s.count}건 · 결측 {s.missing}건 · 평균 {s.average ?? "–"} · 최저 {s.min ?? "–"} · 최고 {s.max ?? "–"}</p>
              <p>최근값 {s.latest ? s.latest.value + " (" + new Date(s.latest.measured_at).toLocaleString("ko-KR") + ")" : "–"}
                {" · 변화: "}{directions[s.trend] ?? "미확인"}{s.delta !== null && " (" + s.delta + " " + series.unit + ")"}</p>
            </div>)}
          </div>
        )}
      </div>;
    })}
  </section>;
}