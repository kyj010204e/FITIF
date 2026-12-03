import { useEffect, useRef, useState } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router";
import { useAuth } from "../auth/AuthProvider";
import { clearSavedDraft, readChatNavigation } from "../chat/healthActions";
import { conditionOptions, loadConditionSummary, saveConditionScore, type ConditionScore } from "../condition/conditionRecords";
import { useHealthSummary } from "../health/useHealthSummary";
import { getSummaryPeriod } from "./homeSummaryPeriod";
import { calendarDateLink, formatCalendarDate, getCalendarDayRange, readCalendarDate } from "../health/calendarDate";
import "./StressPage.css";

export default function ConditionPage() {
  const { member } = useAuth();
  const location = useLocation();
  const date = readCalendarDate(location.search);
  const navigation = readChatNavigation(location.state, "condition", member?.member_id);
  if (date === null) return <Navigate to="/home" replace />;
  return <ConditionForm key={`${member?.member_id}:${location.key}`} navigation={navigation} date={date} />;
}

function ConditionForm({ navigation, date }: { navigation: ReturnType<typeof readChatNavigation>; date?: string }) {
  const { member, token } = useAuth();
  const navigate = useNavigate();
  const dayLabel = date ? formatCalendarDate(date) : "오늘";
  const [period] = useState(() => date ? getCalendarDayRange(date) : getSummaryPeriod(1));
  const { result, retry } = useHealthSummary(period, loadConditionSummary);
  const [selection, setSelection] = useState<ConditionScore | undefined>(() => {
    const action = navigation?.action;
    return action?.operation === "record"
      ? conditionOptions.find((option) => option.score === action.value)?.score
      : undefined;
  });
  const [savedScore, setSavedScore] = useState<ConditionScore>();
  const [status, setStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const activeSave = useRef<AbortController | null>(null);

  const recordedScore = savedScore ?? (result.status === "ready" ? result.data[0]?.score : undefined);
  const hasChatDraft = navigation?.action.operation === "record" && status !== "saved";
  const canSave = selection !== undefined && (hasChatDraft || selection !== recordedScore);
  const score = selection ?? recordedScore;
  const selected = conditionOptions.find((option) => option.score === score);

  useEffect(() => () => activeSave.current?.abort(), []);

  async function save() {
    if (!token || selection === undefined || !canSave || activeSave.current) return;
    const controller = new AbortController();
    activeSave.current = controller;
    setStatus("saving");
    try {
      await saveConditionScore(token, selection, controller.signal, date);
      if (controller.signal.aborted) return;
      if (member && navigation) clearSavedDraft(member.member_id, navigation);
      if (date) {
        void navigate(calendarDateLink("/home", date), { replace: true });
        return;
      }
      setSavedScore(selection);
      setStatus("saved");
    } catch {
      if (!controller.signal.aborted) setStatus("error");
    } finally {
      activeSave.current = null;
    }
  }

  return (
    <section className="stress-page" aria-labelledby="condition-title">
      <Link
        className="stress-back"
        to={navigation ? "/chat/assistant" : calendarDateLink("/home", date)}
        state={navigation ? { conversationId: navigation.conversationId } : undefined}
      >
        {navigation ? "← 대화로 돌아가기" : "← 홈으로 돌아가기"}
      </Link>
      <h1 id="condition-title">컨디션 기록</h1>
      <div className="stress-card">
        <h2 id="condition-day">{dayLabel} 컨디션은 어땠어요?</h2>
        <p>그날 몸 상태에 가까운 항목을 골라 주세요.</p>
        {result.status === "loading" && savedScore === undefined && <p role="status">{dayLabel} 기록을 불러오고 있어요.</p>}
        {result.status === "error" && savedScore === undefined && (
          <>
            <p role="alert">{dayLabel} 기록을 불러오지 못했어요.</p>
            <button type="button" onClick={retry}>다시 조회</button>
          </>
        )}
        <div className="stress-options" role="group" aria-labelledby="condition-day">
          {conditionOptions.map((option) => (
            <button
              key={option.score}
              type="button"
              aria-pressed={selected?.score === option.score}
              disabled={status === "saving"}
              onClick={() => {
                setSelection(option.score);
                setStatus("idle");
              }}
            >
              <strong>{option.score}</strong>
              <span>{option.label}</span>
            </button>
          ))}
        </div>
        <div className="stress-feedback" aria-live="polite">
          {selected && (
            <div key={selected.score} className="stress-reaction">
              <span className="stress-emoji" aria-hidden="true">{selected.emoji}</span>
              <strong>{selected.label}</strong>
            </div>
          )}
        </div>
        <button
          className="primary-button"
          type="button"
          disabled={!canSave || status === "saving"}
          onClick={() => void save()}
        >
          {status === "saving" ? "저장 중…" : "저장"}
        </button>
        {status === "saved" && <p role="status">{dayLabel} 컨디션을 저장했어요.</p>}
        {status === "error" && <p role="alert">저장하지 못했어요. 다시 시도해 주세요.</p>}
      </div>
    </section>
  );
}
