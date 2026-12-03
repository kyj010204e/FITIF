import { getStressDate } from "../stress/stressRecords";

const DAY = 24 * 3_600_000;
const KOREA_OFFSET = 9 * 3_600_000;
const dateLabel = new Intl.DateTimeFormat("ko-KR", {
  dateStyle: "long",
  timeZone: "UTC",
});

export function readCalendarDate(search: string): string | null | undefined {
  const values = new URLSearchParams(search).getAll("date");
  if (values.length === 0) return undefined;
  const [date] = values;
  if (values.length !== 1 || !/^\d{4}-\d{2}-\d{2}$/.test(date)) return null;
  const timestamp = Date.parse(date);
  if (!Number.isFinite(timestamp) || new Date(timestamp).toISOString().slice(0, 10) !== date ||
    date < "0001-01-01" || date > getStressDate()) return null;
  return date;
}

export function calendarDateLink(path: string, date?: string) {
  return date ? `${path}?date=${date}` : path;
}

export function formatCalendarDate(date: string) {
  return dateLabel.format(Date.parse(date));
}

export function getCalendarDayRange(date: string) {
  const start = Date.parse(date) - KOREA_OFFSET;
  return { start, end: start + DAY };
}

export function toKoreaDateTime(timestamp = Date.now()) {
  return new Date(timestamp + KOREA_OFFSET).toISOString().slice(0, 16);
}
