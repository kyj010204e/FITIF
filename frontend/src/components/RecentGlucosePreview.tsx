import { Line, LineChart, ResponsiveContainer, XAxis } from "recharts";
import { glucoseReadingPaths, loadGlucosePoints, type GlucosePoint } from "../health/glucoseReadings";
import HealthSummaryStatus from "../health/HealthSummaryStatus";
import { useHealthSummary } from "../health/useHealthSummary";
import type { SummaryPeriod } from "../pages/homeSummaryPeriod";

const dateFormat = new Intl.DateTimeFormat("ko-KR", {
  year: "numeric",
  month: "numeric",
  day: "numeric",
  timeZone: "Asia/Seoul",
});

function GlucoseTrend({ points, period }: { points: GlucosePoint[]; period: SummaryPeriod }) {
  // 오늘은 시간대별, 장기 조회는 날짜별 평균으로 작은 추이선을 그린다.
  const bucketSize = (period.days === 1 ? 1 : 24) * 3_600_000;
  const buckets = new Map<number, { sum: number; count: number }>();
  for (const { timestamp, glucose } of points) {
    const index = Math.floor((timestamp - period.start) / bucketSize);
    const bucket = buckets.get(index) ?? { sum: 0, count: 0 };
    bucket.sum += glucose;
    bucket.count++;
    buckets.set(index, bucket);
  }
  const values = [...buckets].sort(([a], [b]) => a - b)
    .map(([index, { sum, count }]) => ({ index, avg: sum / count }));
  if (values.length < 2) return null;

  const min = Math.min(...values.map(({ avg }) => avg));
  const max = Math.max(...values.map(({ avg }) => avg));
  const last = values[values.length - 1].index;
  const first = values[0].index;
  const line = values.map(({ index, avg }) => {
    const x = 2 + 96 * (index - first) / (last - first);
    const y = max === min ? 13 : 24 - 22 * (avg - min) / (max - min);
    return `${x},${y}`;
  }).join(" ");

  return (
    <svg className="home-glucose-trend" viewBox="0 0 100 26" aria-hidden="true">
      <polyline points={line} />
    </svg>
  );
}

async function loadGlucoseSummary(token: string, period: SummaryPeriod | undefined, signal: AbortSignal) {
  const [manual, cgm] = await Promise.all(
    glucoseReadingPaths.map((path) => loadGlucosePoints(token, path, period, signal)),
  );
  const points = [...manual, ...cgm]
    .sort((a, b) => a.timestamp - b.timestamp)
    .slice(period ? -1 : -20);

  return { points, manual, cgm };
}

export default function RecentGlucosePreview(
  { compact = false, period }: { compact?: boolean; period?: SummaryPeriod },
) {
  const { result, retry } = useHealthSummary(period, loadGlucoseSummary);

  if (result.status === "loading") return <HealthSummaryStatus status="loading" />;
  if (result.status === "error") {
    return <HealthSummaryStatus status="error" label="혈당" retry={retry} />;
  }

  const { points } = result.data;
  if (points.length === 0) return <HealthSummaryStatus status="empty" />;

  if (period) {
    const { manual, cgm } = result.data;
    const trendPoints = cgm.length ? cgm : manual;
    if (period.days === 1) {
      const latest = points[0];
      return (
        <>
          <strong>{latest.glucose}</strong>
          <small>mg/dL · 최근 측정</small>
          <GlucoseTrend points={trendPoints} period={period} />
        </>
      );
    }

    const sum = trendPoints.reduce((total, { glucose }) => total + glucose, 0);
    return (
      <>
        <strong>{Math.round(sum / trendPoints.length)}</strong>
        <small>mg/dL · {cgm.length ? "연속측정" : "직접기록"} 평균</small>
        <GlucoseTrend points={trendPoints} period={period} />
      </>
    );
  }

  if (compact) {
    const latest = points[points.length - 1];
    return (
      <>
        <strong>{latest.glucose}</strong>
        <small>mg/dL · {dateFormat.format(latest.timestamp)}</small>
      </>
    );
  }

  const first = points[0];
  const latest = points[points.length - 1];
  const startDate = dateFormat.format(first.timestamp);
  const endDate = dateFormat.format(latest.timestamp);

  return (
    <div style={{ margin: "16px 0" }}>
      <strong>최근 측정 {latest.glucose} mg/dL</strong>

      {points.length > 1 && (
        <div aria-hidden="true" style={{ width: "100%", height: 76 }}>
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={points} margin={{ top: 6, right: 4, bottom: 6, left: 4 }}>
              <XAxis dataKey="timestamp" type="number" domain={["dataMin", "dataMax"]} hide />
              <Line
                dataKey="glucose"
                type="linear"
                stroke="#127663"
                strokeWidth={2}
                dot={false}
                isAnimationActive={false}
              />
            </LineChart>
          </ResponsiveContainer>
        </div>
      )}

      <small>
        {startDate === endDate ? endDate : `${startDate} ~ ${endDate}`}
        {" · "}{points.length}건
      </small>
    </div>
  );
}