import { useEffect, useRef, useState } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router";
import { useAuth } from "../auth/AuthProvider";
import { clearSavedDraft, readChatNavigation } from "../chat/healthActions";
import { saveStressScore, stressOptions, type StressOption } from "../stress/stressRecords";
import { calendarDateLink, formatCalendarDate, readCalendarDate } from "../health/calendarDate";
import "./StressPage.css";

export default function StressPage() {
  const { member } = useAuth();
  const { key, search, state } = useLocation();
  const date = readCalendarDate(search);
  const navigation = readChatNavigation(state, "stress", member?.member_id);
  const score = navigation?.action.operation === "record" ? navigation.action.value : undefined;
  const initialOption = stressOptions.find((option) => option.score === score);
  if (date === null) return <Navigate to="/home" replace />;
  return <StressForm key={key} navigation={navigation} initialOption={initialOption} date={date} />;
}

function StressForm({ navigation, initialOption, date }: {
  date?: string;
  navigation: ReturnType<typeof readChatNavigation>;
  initialOption?: StressOption;
}) {
  const { token, member } = useAuth();
  const navigate = useNavigate();
  const dayLabel = date ? formatCalendarDate(date) : "오늘";
  const [selected, setSelected] = useState(initialOption);
  const [status, setStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const pending = useRef<AbortController | null>(null);

  useEffect(() => () => pending.current?.abort(), []);

  async function save() {
    if (!token || !selected || pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    setStatus("saving");
    try {
      await saveStressScore(token, selected.score, controller.signal, date);
      if (controller.signal.aborted) return;
      if (navigation && member) clearSavedDraft(member.member_id, navigation);
      if (date) {
        void navigate(calendarDateLink("/home", date), { replace: true });
        return;
      }
      setStatus("saved");
    } catch {
      if (!controller.signal.aborted) setStatus("error");
    } finally {
      pending.current = null;
    }
  }

  return (
    <section className="stress-page" aria-labelledby="stress-title">
      <Link className="stress-back" to={navigation ? "/chat/assistant" : calendarDateLink("/home", date)} state={navigation ? { conversationId: navigation.conversationId } : undefined}>
        {navigation ? "← 대화로 돌아가기" : "← 홈으로 돌아가기"}
      </Link>
      <h1 id="stress-title">스트레스 기록</h1>
      <div className="stress-card">
        <h2 id="stress-day">{dayLabel} 스트레스는 어땠어요?</h2>
        <p>하루가 어땠는지 골라 주세요.</p>
        <div className="stress-options" role="group" aria-labelledby="stress-day">
          {stressOptions.map((option) => (
            <button
              key={option.score}
              type="button"
              aria-pressed={selected?.score === option.score}
              disabled={status === "saving"}
              onClick={() => {
                setSelected(option);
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
        <button className="primary-button" type="button" disabled={!selected || status === "saving" || status === "saved"} onClick={() => void save()}>
          {status === "saving" ? "저장 중…" : "저장"}
        </button>
        {status === "saved" && <p role="status">{dayLabel} 기록을 저장했어요.</p>}
        {status === "error" && <p role="alert">저장하지 못했어요. 다시 시도해 주세요.</p>}
      </div>
    </section>
  );
}
