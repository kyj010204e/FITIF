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

export default function MeasurementSummary({ data }: { data: Summary }) {
  const available = [...new Set(Object.values(data.series).flatMap(series => Object.keys(series.windows)))];
  const [selected, setSelected] = useState("7");
  const day = available.includes(selected) ? selected : available[0];
  return <section aria-label="기간별 측정 통계">
    <h2>기간별 측정 통계</h2>
    <div className="care-actions" role="group" aria-label="집계 기간">{available.map(value =>
      <button key={value} type="button" aria-pressed={value === day} onClick={() => setSelected(value)}>{value}일</button>)}</div>
    <p>첫 값과 마지막 값의 차이이며, 건강 상태의 개선이나 악화를 뜻하지 않습니다.</p>
    {Object.entries(data.series).map(([key, series]) => {
      const window = series.windows[day];
      if (!window) return null;
      return <div className="care-card" key={key}>
        <h3>{labels[key] ?? key} ({series.unit})</h3>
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
      </div>;
    })}
  </section>;
}
