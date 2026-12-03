import { loadConditionSummary } from "../condition/conditionRecords";
import { type SummaryPeriod } from "../pages/homeSummaryPeriod";
import { getStressDate, getStressRecords } from "../stress/stressRecords";
import { fetchPeriodPoints, glucoseReadingPaths, loadGlucosePoints } from "./glucoseReadings";

const MAX_CHECKIN_SPAN = 30 * 24 * 3_600_000;
type DateRange = Pick<SummaryPeriod, "start" | "end">;

export function loadPressurePoints(token: string, start: number, end: number, signal: AbortSignal) {
  return fetchPeriodPoints(async path => {
    const response = await fetch(path, {
      headers: { Authorization: `Bearer ${token}` }, cache: "no-store", signal,
    });
    if (!response.ok) throw new Error("혈압 기록을 불러오지 못했어요.");
    const { readings }: { readings: { measured_at: string; systolic_mm_hg: number; diastolic_mm_hg: number }[] } =
      await response.json();
    return { count: readings.length, points: readings.map(row => ({
      timestamp: Date.parse(row.measured_at), systolic: row.systolic_mm_hg, diastolic: row.diastolic_mm_hg,
    })) };
  }, "/api/blood-pressure/readings", start, end);
}

export async function loadCalendarRecordDays(token: string, range: DateRange | undefined, signal: AbortSignal) {
  const days = new Set<string>();
  if (!range) return { days, complete: true };

  const end = Math.min(range.end, Date.now() + 1);
  if (end <= range.start) return { days, complete: true };

  const requests = glucoseReadingPaths.map(async (path) =>
    (await loadGlucosePoints(token, path, { start: range.start, end }, signal))
      .map(({ timestamp }) => getStressDate(timestamp)),
  );

  requests.push(loadPressurePoints(token, range.start, end, signal).then(points =>
    points.map(({ timestamp }) => getStressDate(timestamp))));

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
