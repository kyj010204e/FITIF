import HealthSummaryStatus from "../health/HealthSummaryStatus";
import { useHealthSummary } from "../health/useHealthSummary";
import type { SummaryPeriod } from "../pages/homeSummaryPeriod";
import { conditionOptions, loadConditionSummary } from "./conditionRecords";

export default function ConditionPreview({ period }: { period: SummaryPeriod }) {
  const { result, retry } = useHealthSummary(period, loadConditionSummary);
  if (result.status === "loading") return <HealthSummaryStatus status="loading" />;
  if (result.status === "error") {
    return <HealthSummaryStatus status="error" label="컨디션" retry={retry} />;
  }

  const option = conditionOptions.find(({ score }) => score === result.data[0]?.score);
  if (!option) return <HealthSummaryStatus status="empty" />;
  return (
    <>
      <span><span aria-hidden="true">{option.emoji}</span> {option.label}</span>
      {period.days > 1 && <small>최근 기록 · {result.data.length}일</small>}
    </>
  );
}
