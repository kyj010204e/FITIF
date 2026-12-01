import HealthSummaryStatus from "../health/HealthSummaryStatus";
import { useHealthSummary } from "../health/useHealthSummary";
import type { SummaryPeriod } from "../pages/homeSummaryPeriod";
import { getStressRecords, stressOptions } from "./stressRecords";

function loadStressSummary(token: string, period: SummaryPeriod | undefined, signal: AbortSignal) {
  if (!period) throw new Error("스트레스 조회 기간이 없어요.");
  return getStressRecords(token, period.start, period.end, signal);
}

export default function StressPreview({ period }: { period: SummaryPeriod }) {
  const { result, retry } = useHealthSummary(period, loadStressSummary);

  if (result.status === "loading") return <HealthSummaryStatus status="loading" />;
  if (result.status === "error") {
    return <HealthSummaryStatus status="error" label="스트레스" retry={retry} />;
  }

  const option = stressOptions.find(({ score }) => score === result.data[0]?.score);
  if (!option) return <HealthSummaryStatus status="empty" />;

  return (
    <>
      <span><span aria-hidden="true">{option.emoji}</span> {option.label}</span>
      {period.days > 1 && <small>최근 기록 · {result.data.length}일</small>}
    </>
  );
}
