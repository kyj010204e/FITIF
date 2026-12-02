import { useEffect, useState } from "react";
import { useAuth } from "../auth/AuthProvider";
import type { SummaryPeriod } from "../pages/homeSummaryPeriod";

export type SummaryLoader<T> = (
  token: string,
  period: SummaryPeriod | undefined,
  signal: AbortSignal,
) => Promise<T>;

type Settled<T> = { status: "ready"; data: T } | { status: "error" };

export function useHealthSummary<T>(period: SummaryPeriod | undefined, load: SummaryLoader<T>) {
  const { token } = useAuth();
  const [attempt, setAttempt] = useState(0);
  const [previous, setPrevious] = useState<{
    token: string;
    period: SummaryPeriod | undefined;
    load: SummaryLoader<T>;
    attempt: number;
    result: Settled<T>;
  }>();

  useEffect(() => {
    if (!token) return;
    const controller = new AbortController();

    const fetchSummary = async () => {
      let result: Settled<T>;
      try {
        result = { status: "ready", data: await load(token, period, controller.signal) };
      } catch {
        result = { status: "error" };
      }

      // 조회 기간이나 로그인 계정이 바뀌면 이전 요청 결과를 버린다.
      if (!controller.signal.aborted) {
        setPrevious({ token, period, load, attempt, result });
      }
    };

    void fetchSummary();
    return () => controller.abort();
  }, [token, period, load, attempt]);

  const current = previous?.token === token && previous.period === period &&
    previous.load === load && previous.attempt === attempt ? previous.result : undefined;

  return {
    result: current ?? { status: "loading" as const },
    retry: () => setAttempt((count) => count + 1),
  };
}
