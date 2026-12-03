import { AudioLines, Mic, Plus, Send, Square } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { useAuth } from "../auth/useAuth";
import MeasurementSummary, { type Summary } from "../components/MeasurementSummary";
import { ApiError, errorMessage, patientRequest, RECORDS_CHANGED } from "../measurementApi";

import { getHealthDestination, readHealthAction, type ChatContext, type HealthAction } from "../chat/healthActions";
import { getStressDate } from "../stress/stressRecords";
import "./ChatPage.css";

type Message = { role: "user" | "assistant"; content: string };
type Proposal = {name: "record_glucose"; arguments: {value: number | string; context: string; measured_at: string}}
  | {name: "record_blood_pressure"; arguments: {systolic: number; diastolic: number; measured_at: string}};
type Pending = {status: "confirmation_required"; token: string; proposal: Proposal; expires_at: string};
type Tool = Pending | {status: "ok"; data: Summary} | {status: "invalid_request" | "unavailable"};
type Citation = {document_id: string; title?: string; publisher?: string; doi?: string; isbn?: string;
  author_credit?: string; source_url?: string; license_url?: string; change_notice?: string;
  ranges: {page: number; start: number; end: number}[]};
type Reply = {action?: HealthAction; answer: string; evidence_status: string; missing_fields: string[]; citations: Citation[]; tool_results: Tool[]};
type Turn = {question: string; reply: Reply};
type Recognition = {
  lang: string; interimResults: boolean; continuous: boolean;
  onresult: ((event: {results: ArrayLike<ArrayLike<{transcript: string}>>}) => void) | null;
  onerror: (() => void) | null; onend: (() => void) | null; start(): void; abort(): void;
};
type VoiceWindow = Window & {SpeechRecognition?: new () => Recognition; webkitSpeechRecognition?: new () => Recognition};

function safeLink(value?: string) {
  if (!value) return undefined;
  try { return new URL(value).protocol === "https:" ? value : undefined; } catch { return undefined; }
}

const contexts: Record<string, string> = {fasting: "공복", before_meal: "식전", after_meal: "식후",
  bedtime: "취침 전", other: "기타", unknown: "미확인"};

export default function ChatPage() {
  const { token, member } = useAuth();
  const navigate = useNavigate();
  const [actionContext, setActionContext] = useState<ChatContext>();
  const [text, setText] = useState("");
  const [turns, setTurns] = useState<Turn[]>([]);
  const [sendingQuestion, setSendingQuestion] = useState("");
  const [useTools, setUseTools] = useState(false);
  const [voiceDraft, setVoiceDraft] = useState(false);
  const [listening, setListening] = useState(false);
  const [pending, setPending] = useState<Pending | null>(null);
  const [expired, setExpired] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const request = useRef<AbortController | null>(null);
  const recognition = useRef<Recognition | null>(null);
  const editor = useRef<HTMLTextAreaElement>(null);
  const messagesPanel = useRef<HTMLDivElement>(null);
  const proposalHeading = useRef<HTMLHeadingElement>(null);
  const voice = window as VoiceWindow;
  const RecognitionClass = voice.SpeechRecognition ?? voice.webkitSpeechRecognition;

  useEffect(() => () => {
    request.current?.abort();
    if (recognition.current) {
      recognition.current.onend = recognition.current.onerror = recognition.current.onresult = null;
      recognition.current.abort();
    }
    window.speechSynthesis?.cancel();
  }, [token]);

  useEffect(() => {
    if (!pending) return;
    proposalHeading.current?.focus({ preventScroll: true });
    const timer = window.setTimeout(() => setExpired(true), Math.max(0, Date.parse(pending.expires_at) - Date.now()));
    return () => window.clearTimeout(timer);
  }, [pending]);

  useEffect(() => {
    const panel = messagesPanel.current;
    if (panel) panel.scrollTop = panel.scrollHeight;
  }, [turns, sendingQuestion, pending, error, status, busy]);

  function startNewChat() {
    if (request.current || recognition.current || pending) return;
    window.speechSynthesis?.cancel();
    setTurns([]);
    setText("");
    setActionContext(undefined);
    setUseTools(false);
    setVoiceDraft(false);
    setError("");
    setStatus("");
    editor.current?.focus();
  }

  function dictate() {
    if (!RecognitionClass || request.current || recognition.current || pending) return;
    setError("");
    const recognizer = new RecognitionClass();
    recognition.current = recognizer;
    recognizer.lang = "ko-KR";
    recognizer.interimResults = false;
    recognizer.continuous = false;
    recognizer.onresult = event => {
      const draft = event.results[0]?.[0]?.transcript;
      if (draft) { setText(draft.slice(0, 2500)); setVoiceDraft(true); editor.current?.focus(); }
    };
    recognizer.onerror = () => setError("음성을 인식하지 못했습니다. 직접 입력할 수 있습니다.");
    recognizer.onend = () => { recognition.current = null; setListening(false); };
    try { recognizer.start(); setListening(true); } catch {
      recognition.current = null; setError("마이크를 시작하지 못했습니다.");
    }
  }

  function stopDictation() {
    const recognizer = recognition.current;
    if (!recognizer) return;
    recognizer.onend = recognizer.onerror = recognizer.onresult = null;
    recognition.current = null;
    recognizer.abort();
    setListening(false);
  }

  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const content = text.trim();
    if (!token || request.current || listening || pending || !content || voiceDraft) return;
    const controller = new AbortController();
    request.current = controller;
    setBusy(true); setError(""); setStatus("");
    setSendingQuestion(content);
    const messages: Message[] = turns.slice(-5).flatMap(({question, reply}) => [
      {role: "user", content: question},
      {role: "assistant", content: reply.answer},
    ]);
    messages.push({role: "user", content});
    try {
      const result = await patientRequest<Reply>(token, "/api/chat", {method: "POST", signal: controller.signal,
        body: JSON.stringify({messages, use_health_tools: useTools, context: actionContext?.action})});
      if (controller.signal.aborted) return;
      setTurns(current => [...current, {question: content, reply: result}]);
      setText("");
      const proposal = result.tool_results.find((tool): tool is Pending => tool.status === "confirmation_required");
      setPending(proposal ?? null);
      setExpired(!!proposal && !(Date.parse(proposal.expires_at) > Date.now()));
      const action = readHealthAction(result.action);
      if (action?.operation === "cancel") setActionContext(undefined);
      else if (action && !proposal && member) {
        const next = {action, turnId: crypto.randomUUID(), date: getStressDate()};
        if (action.operation === "view" || action.metric === "condition" || action.value !== undefined) {
          setActionContext(undefined);
          const destination = getHealthDestination(next, next.turnId, member.member_id);
          void navigate(destination.path, {state: destination.state});
        } else setActionContext(next);
      }
    } catch (reason) {
      if (!controller.signal.aborted) setError(errorMessage(reason));
    } finally {
      if (request.current === controller) request.current = null;
      if (!controller.signal.aborted) {
        setSendingQuestion("");
        setBusy(false);
      }
    }
  }

  async function confirm() {
    if (!token || request.current || !pending || expired) return;
    if (!(Date.parse(pending.expires_at) > Date.now())) { setExpired(true); return; }
    const controller = new AbortController();
    request.current = controller;
    setBusy(true); setError(""); setStatus("");
    try {
      const result = await patientRequest<{replayed: boolean}>(token, "/api/chat/measurements/confirm", {
        method: "POST", signal: controller.signal,
        body: JSON.stringify({confirmed: true, token: pending.token, proposal: pending.proposal}),
      });
      if (controller.signal.aborted) return;
      setPending(null);
      setStatus(result.replayed ? "이미 저장된 기록입니다. 중복 저장하지 않았습니다." : "기록을 저장했습니다.");
      window.dispatchEvent(new Event(RECORDS_CHANGED));
      editor.current?.focus();
    } catch (reason) {
      if (!controller.signal.aborted) {
        setError(errorMessage(reason));
        if (reason instanceof ApiError && (reason.status === 401 || reason.status === 403)) setExpired(true);
      }
    } finally {
      if (request.current === controller) request.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  function speak(reply: Reply) {
    if (!window.speechSynthesis) return;
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(
      (reply.evidence_status === "insufficient_evidence" ? "근거가 부족합니다. " : "") + reply.answer);
    utterance.lang = "ko-KR";
    window.speechSynthesis.speak(utterance);
  }

  return (
    <section className="voice-chat" aria-labelledby="voice-chat-title">
      <header className="voice-chat__header">
        <div className="voice-chat__heading">
          <AudioLines size={20} aria-hidden="true" />
          <h1 id="voice-chat-title">FITIF AI 건강 도우미</h1>
        </div>
        <button type="button" onClick={startNewChat}
          disabled={busy || listening || !!pending || (!turns.length && !text.trim())}>
          <Plus size={16} aria-hidden="true" /> 새 대화
        </button>
      </header>

      <div ref={messagesPanel} className="voice-chat__messages" role="log" aria-label="대화 메시지"
        tabIndex={0}>
        {turns.length === 0 && !sendingQuestion && (
          <p className="voice-chat__intro">
            {RecognitionClass ? "궁금한 점을 입력하거나 마이크를 눌러 질문해 주세요." : "궁금한 점을 입력해 주세요."}
          </p>
        )}
        {turns.map(({question, reply}, index) => (
          <div className="voice-chat__turn" key={index}>
            <p className="voice-chat__message voice-chat__message--user" aria-label="내 질문">{question}</p>
            <AssistantMessage reply={reply} onSpeak={() => speak(reply)} />
          </div>
        ))}
        {sendingQuestion && <>
          <p className="voice-chat__message voice-chat__message--user" aria-label="내 질문">{sendingQuestion}</p>
          <p className="voice-chat__status" role="status">답변을 준비하고 있어요…</p>
        </>}
        {pending && <section className="voice-chat__details voice-chat__confirm" aria-labelledby="care-confirm-title">
          <h2 id="care-confirm-title" ref={proposalHeading} tabIndex={-1}>측정 기록 저장 확인</h2>
          <p>{pending.proposal.name === "record_glucose"
            ? <>혈당 {pending.proposal.arguments.value} mg/dL · {contexts[pending.proposal.arguments.context] ?? "미확인"}</>
            : <>혈압 {pending.proposal.arguments.systolic} / {pending.proposal.arguments.diastolic} mmHg</>}</p>
          <p>측정 시각 {new Date(pending.proposal.arguments.measured_at).toLocaleString("ko-KR")} (기기 현지 시간)</p>
          <p>서버 제안 원래 시각 {pending.proposal.arguments.measured_at}</p>
          {expired ? <p role="alert">저장 확인 시간이 만료되었거나 확인 권한이 없습니다. 다시 제안받아 주세요.</p>
            : <p>확인 버튼을 누를 때까지 저장되지 않습니다.</p>}
          <div className="voice-chat__actions">
            <button type="button" disabled={busy || expired} onClick={() => void confirm()}>이 값으로 저장 확인</button>
            <button type="button" disabled={busy} onClick={() => {
              setPending(null); setStatus("저장을 취소했습니다."); setError(""); editor.current?.focus();
            }}>제안 취소</button>
          </div>
        </section>}
        {error && <p className="voice-chat__error" role="alert">{error}</p>}
        {busy && pending && <p className="voice-chat__status" role="status">기록을 저장하고 있어요…</p>}
        {status && <p className="voice-chat__status" role="status">{status}</p>}
      </div>

      <form onSubmit={send} className="voice-chat__input">
        <label className="voice-chat__tools">
          <input type="checkbox" checked={useTools} disabled={busy || !!pending}
            onChange={event => setUseTools(event.target.checked)} />
          <span>이번 대화에서 내 측정 기록 도구 사용</span>
        </label>
        {voiceDraft && <div className="voice-chat__details voice-chat__draft">
          <p>음성 인식 결과의 숫자·단위·측정 시각을 확인하거나 입력창에서 수정해 주세요.</p>
          <button type="button" onClick={() => setVoiceDraft(false)}>음성 인식 문장 확인</button>
        </div>}
        {listening && <p className="voice-chat__hint" role="status">듣고 있어요…</p>}
        <div className="voice-chat__composer">
          {RecognitionClass && (
            <button type="button" className="voice-chat__mic"
              aria-label={listening ? "듣기 취소" : "음성 입력 시작"} aria-pressed={listening}
              disabled={busy || !!pending} onClick={listening ? stopDictation : dictate}>
              {listening ? <Square size={18} aria-hidden="true" /> : <Mic size={20} aria-hidden="true" />}
            </button>
          )}
          <textarea ref={editor} aria-label="질문 또는 기록 요청" placeholder="메시지를 입력하세요"
            maxLength={2500} rows={1} value={text} readOnly={busy || !!pending}
            onChange={event => setText(event.target.value)}
            onKeyDown={event => {
              if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
              event.preventDefault();
              event.currentTarget.form?.requestSubmit();
            }} />
          <button type="submit" className="voice-chat__send" aria-label="질문 보내기"
            disabled={busy || listening || voiceDraft || !!pending || !text.trim()}>
            <Send size={19} aria-hidden="true" />
          </button>
        </div>
        <nav className="voice-chat__records" aria-label="건강기록">
          <Link to="/chat/record">채팅으로 기록</Link>
          <Link to="/records">내 건강기록</Link>
        </nav>
      </form>
    </section>
  );
}

function AssistantMessage({reply, onSpeak}: {reply: Reply; onSpeak: () => void}) {
  return (
    <article className="voice-chat__message voice-chat__message--assistant" aria-label="FITIF AI 답변">
      {reply.evidence_status === "insufficient_evidence" && (
        <p className="voice-chat__evidence"><strong>의료 근거 부족</strong>
          {reply.missing_fields.length > 0 && " · 의료 근거를 적용하는 데 확인할 정보가 있습니다."}</p>
      )}
      <p>{reply.answer}</p>
      {"speechSynthesis" in window && <div className="voice-chat__actions">
        <button type="button" onClick={onSpeak}>답변 읽어 주기</button>
        <button type="button" onClick={() => window.speechSynthesis.cancel()}>읽기 중지</button>
      </div>}
      {reply.tool_results.some(tool => tool.status !== "confirmation_required") && <section className="voice-chat__details">
        <h3>내 측정 기록</h3>
        {reply.tool_results.map((tool, index) => tool.status === "ok" && tool.data?.series
          ? <MeasurementSummary key={index} data={tool.data} />
          : tool.status === "invalid_request" ? <p key={index}>측정값·단위·시각 또는 조회 기간을 다시 확인해 주세요.</p>
          : tool.status === "unavailable" ? <p key={index}>측정 기록을 조회할 수 없습니다.</p> : null)}
      </section>}
      {reply.citations.length > 0 && <section className="voice-chat__details">
        <h3>의료 근거 출처</h3>
        <ul>{reply.citations.map((source, index) => <li key={index}>
          {safeLink(source.source_url) ? <a href={safeLink(source.source_url)}>{source.title || source.document_id}</a>
            : (source.title || source.document_id)}
          {source.publisher && " · " + source.publisher}{source.author_credit && " · " + source.author_credit}
          {source.doi && " · DOI " + source.doi}{source.isbn && " · ISBN " + source.isbn}
          {source.ranges.length > 0 && " · " + source.ranges.map(r => r.page + "쪽 [" + r.start + ", " + r.end + ")").join(", ")}
          {source.change_notice && " · " + source.change_notice}
          {safeLink(source.license_url) && <> · <a href={safeLink(source.license_url)}>이용조건</a></>}
        </li>)}</ul>
      </section>}
    </article>
  );
}
