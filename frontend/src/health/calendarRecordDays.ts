import { loadConditionSummary } from "../condition/conditionRecords";
import { type SummaryPeriod } from "../pages/homeSummaryPeriod";
import { getStressDate, getStressRecords } from "../stress/stressRecords";
import { glucoseReadingPaths, loadGlucosePoints } from "./glucoseReadings";

const MAX_CHECKIN_SPAN = 30 * 24 * 3_600_000;
type DateRange = Pick<SummaryPeriod, "start" | "end">;

export async function loadCalendarRecordDays(token: string, range: DateRange | undefined, signal: AbortSignal) {
  const days = new Set<string>();
  if (!range) return { days, complete: true };

  const end = Math.min(range.end, Date.now() + 1);
  if (end <= range.start) return { days, complete: true };

  const requests = glucoseReadingPaths.map(async (path) =>
    (await loadGlucosePoints(token, path, { start: range.start, end }, signal))
      .map(({ timestamp }) => getStressDate(timestamp)),
  );

  // 월간 달력에는 이웃 달 날짜도 들어가므로 최대 30일씩 체크인을 조회한다.
  for (let start = range.start; start < end; start += MAX_CHECKIN_SPAN) {
    const batchEnd = Math.min(end, start + MAX_CHECKIN_SPAN);
    requests.push(
      getStressRecords(token, start, batchEnd, signal).then((rows) => rows.map(({ recorded_on }) => recorded_on)),
      loadConditionSummary(token, { start, end: batchEnd }, signal).then((rows) => rows.map(({ recorded_on }) => recorded_on)),
    );
  }

  const results = await Promise.allSettled(requests);
  for (const result of results) {
    if (result.status === "fulfilled") {
      for (const day of result.value) days.add(day);
    }
  }
  return { days, complete: results.every(({ status }) => status === "fulfilled") };
}
