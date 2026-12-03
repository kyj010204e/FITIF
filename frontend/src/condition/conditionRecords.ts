import type { SummaryPeriod } from "../pages/homeSummaryPeriod";

export const conditionOptions = [
  { score: 1, label: "아주 나빠", emoji: "😣" },
  { score: 2, label: "별로야", emoji: "😕" },
  { score: 3, label: "보통이야", emoji: "😐" },
  { score: 4, label: "괜찮아", emoji: "🙂" },
  { score: 5, label: "아주 좋아", emoji: "😄" },
] as const;

export type ConditionScore = (typeof conditionOptions)[number]["score"];
type ConditionRecord = { recorded_on: string; score: ConditionScore };

const koreanDate = new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Seoul" });

export async function loadConditionSummary(token: string, period: Pick<SummaryPeriod, "start" | "end"> | undefined, signal: AbortSignal) {
  if (!period) throw new Error("컨디션 조회 기간이 없어요.");
  const query = new URLSearchParams({
    start: koreanDate.format(period.start),
    end: koreanDate.format(period.end - 1),
  });
  const response = await fetch(`/api/condition/readings?${query}`, {
    headers: { Authorization: `Bearer ${token}` },
    cache: "no-store",
    signal,
  });
  if (!response.ok) throw new Error("컨디션 기록을 불러오지 못했어요.");
  return await response.json() as ConditionRecord[];
}

export async function saveConditionScore(token: string, score: ConditionScore, signal: AbortSignal, date?: string) {
  const path = date ? `/api/condition/readings/${date}` : "/api/condition/today";
  const response = await fetch(path, {
    method: "PUT",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json" },
    body: JSON.stringify({ score }),
    signal,
  });
  if (!response.ok) throw new Error("컨디션 기록을 저장하지 못했어요.");
}
