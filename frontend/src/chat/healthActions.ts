import { getStressDate } from "../stress/stressRecords";

export type GlucosePeriod = "today" | "3days" | "7days" | "all";
type Metric = "stress" | "glucose" | "condition";
export type HealthAction =
  | { metric: Metric; operation: "record"; value?: number }
  | { metric: "glucose"; operation: "view"; period: GlucosePeriod }
  | { metric: Metric; operation: "cancel" };

export type ChatContext = {
  action: Exclude<HealthAction, { operation: "cancel" }>;
  turnId: string;
  date: string;
};

type ChatNavigation = ChatContext & { conversationId: string };

export function readHealthAction(value: unknown): HealthAction | undefined {
  if (!value || typeof value !== "object" || !("metric" in value) || !("operation" in value)) return;
  const { metric, operation } = value;
  if (metric !== "stress" && metric !== "glucose" && metric !== "condition") return;
  const amount = "value" in value ? value.value : undefined;
  const period = "period" in value ? value.period : undefined;

  if (operation === "view" && metric === "glucose" && amount == null &&
    (period === "today" || period === "3days" || period === "7days" || period === "all")) {
    return { metric, operation, period };
  }
  if (operation === "cancel" && amount == null && period == null) return { metric, operation };
  if (operation !== "record" || period != null) return;
  if (amount == null) return { metric, operation };
  if (typeof amount !== "number" || !Number.isFinite(amount) || amount <= 0) return;
  if ((metric === "stress" || metric === "condition") && Number.isInteger(amount) && amount <= 5) return { metric, operation, value: amount };
  if (metric === "glucose" && amount <= 1000 && Math.round(amount * 10) / 10 === amount) {
    return { metric, operation, value: amount };
  }
}

export function readChatContext(value: unknown): ChatContext | undefined {
  if (!value || typeof value !== "object" || !("action" in value) ||
    !("turnId" in value) || typeof value.turnId !== "string" ||
    !("date" in value) || typeof value.date !== "string") return;
  const action = readHealthAction(value.action);
  if (!action || action.operation === "cancel") return;
  if (action.operation === "record" && value.date !== getStressDate()) return;
  return { action, turnId: value.turnId, date: value.date };
}

const healthScreens = {
  condition: { path: "/records/condition", recordLabel: "컨디션 기록하기" },
  stress: { path: "/records/stress", recordLabel: "스트레스 기록하기" },
  glucose: { path: "/records/glucose", recordLabel: "혈당 기록하기" },
} satisfies Record<Metric, { path: string; recordLabel: string }>;

export function getHealthDestination(context: ChatContext, conversationId: string) {
  const { action } = context;
  const screen = healthScreens[action.metric];
  return {
    path: screen.path,
    label: action.operation === "view" ? "혈당 기록 보기" : screen.recordLabel,
    state: { ...context, conversationId },
  };
}

export function readChatNavigation(value: unknown, metric: Metric): ChatNavigation | undefined {
  const context = readChatContext(value);
  if (context?.action.metric !== metric || !value || typeof value !== "object" ||
    !("conversationId" in value) || typeof value.conversationId !== "string") return;
  return { ...context, conversationId: value.conversationId };
}

export function chatStorageKey(memberId: number) {
  return `fitif:gemma-chat:${memberId}`;
}

export function clearSavedDraft(memberId: number, navigation: ChatNavigation) {
  if (navigation.action.operation !== "record") return;
  try {
    const key = chatStorageKey(memberId);
    const threads = JSON.parse(localStorage.getItem(key) ?? "[]");
    if (!Array.isArray(threads)) return;
    // 화면을 열었던 초안이 여전히 같을 때만 해제한다.
    const thread = threads.find((item) =>
      item?.id === navigation.conversationId && item.context?.turnId === navigation.turnId);
    if (!thread) return;
    delete thread.context;
    localStorage.setItem(key, JSON.stringify(threads));
  } catch {
    // 대화 상태 정리 실패와 서버 저장 결과는 서로 독립적이다.
  }
}
