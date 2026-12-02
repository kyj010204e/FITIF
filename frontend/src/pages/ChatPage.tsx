import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { useAuth } from "../auth/useAuth";
import MeasurementSummary, { type Summary } from "../components/MeasurementSummary";
import { ApiError, errorMessage, patientRequest, RECORDS_CHANGED } from "../measurementApi";

import { getHealthDestination, readHealthAction, type ChatContext, type HealthAction } from "../chat/healthActions";
import { getStressDate } from "../stress/stressRecords";

type Message = { role: "user" | "assistant"; content: string };
type Proposal = {name: "record_glucose"; arguments: {value: number | string; context: string; measured_at: string}}
  | {name: "record_blood_pressure"; arguments: {systolic: number; diastolic: number; measured_at: string}};
type Pending = {status: "confirmation_required"; token: string; proposal: Proposal; expires_at: string};
type Tool = Pending | {status: "ok"; data: Summary} | {status: "invalid_request" | "unavailable"};
type Citation = {document_id: string; title?: string; publisher?: string; doi?: string; isbn?: string;
  author_credit?: string; source_url?: string; license_url?: string; change_notice?: string;
  ranges: {page: number; start: number; end: number}[]};
type Reply = {action?: HealthAction; answer: string; evidence_status: string; missing_fields: string[]; citations: Citation[]; tool_results: Tool[]};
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
  const [history, setHistory] = useState<Message[]>([]);
  const [reply, setReply] = useState<Reply | null>(null);
  const [lastQuestion, setLastQuestion] = useState("");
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
    proposalHeading.current?.focus();
    const timer = window.setTimeout(() => setExpired(true), Math.max(0, Date.parse(pending.expires_at) - Date.now()));
    return () => window.clearTimeout(timer);
  }, [pending]);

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
    const messages: Message[] = [...history.slice(-10), {role: "user", content}];
    try {
      const result = await patientRequest<Reply>(token, "/api/chat", {method: "POST", signal: controller.signal,
        body: JSON.stringify({messages, use_health_tools: useTools, context: actionContext?.action})});
      if (controller.signal.aborted) return;
      setHistory([...messages, {role: "assistant", content: result.answer}]);
      setReply({...result, tool_results: result.tool_results.filter(tool => tool.status !== "confirmation_required")});
      setLastQuestion(content); setText("");
      const proposal = result.tool_results.find((tool): tool is Pending => tool.status === "confirmation_required");
      setPending(proposal ?? null);
      setExpired(!!proposal && !(Date.parse(proposal.expires_at) > Date.now()));
      setStatus("답변이 도착했습니다.");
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
      if (!controller.signal.aborted) setBusy(false);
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

  function speak() {
    if (!reply || !window.speechSynthesis) return;
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(
      (reply.evidence_status === "insufficient_evidence" ? "근거가 부족합니다. " : "") + reply.answer);
    utterance.lang = "ko-KR";
    window.speechSynthesis.speak(utterance);
  }

  return <section className="care-page">
    <h1>FITIF AI 건강 도우미</h1>
    <Link to="/records">내 건강기록</Link>
    <form onSubmit={send} className="care-card care-form">
      <label>질문 또는 기록 요청
        <textarea ref={editor} maxLength={2500} rows={4} value={text} onChange={event => setText(event.target.value)} /></label>
      <label><span><input type="checkbox" checked={useTools} onChange={event => setUseTools(event.target.checked)} /> 이번 대화에서 내 측정 기록 도구 사용</span></label>
      <p>{RecognitionClass ? "브라우저가 인식한 문장을 확인한 뒤 보내세요." : "이 브라우저에서는 질문을 직접 입력해 주세요."}</p>
      {voiceDraft && <div className="care-card">
        <p>음성 인식 결과의 숫자·단위·측정 시각을 확인하거나 위에서 수정해 주세요.</p>
        <button type="button" onClick={() => setVoiceDraft(false)}>음성 인식 문장 확인</button>
      </div>}
      <div className="care-actions">
        {RecognitionClass && (listening
          ? <button type="button" onClick={stopDictation}>듣기 취소</button>
          : <button type="button" disabled={busy || !!pending} onClick={dictate}>음성 입력 시작</button>)}
        <button type="submit" disabled={busy || listening || voiceDraft || !!pending || !text.trim()}>질문 보내기</button>
      </div>
    </form>
    {error && <p role="alert">{error}</p>}
    <p role="status">{busy ? "요청 처리 중입니다." : status}</p>
    {history.length > 2 && <details className="care-card">
      <summary>이전 대화</summary>
      <ol>{history.slice(0, -2).map((message, index) => <li key={index}>
        <strong>{message.role === "user" ? "질문" : "답변"}</strong> {message.content}
      </li>)}</ol>
    </details>}
    {pending && <section className="care-card" aria-labelledby="care-confirm-title">
      <h2 id="care-confirm-title" ref={proposalHeading} tabIndex={-1}>측정 기록 저장 확인</h2>
      <p>{pending.proposal.name === "record_glucose"
        ? <>혈당 {pending.proposal.arguments.value} mg/dL · {contexts[pending.proposal.arguments.context] ?? "미확인"}</>
        : <>혈압 {pending.proposal.arguments.systolic} / {pending.proposal.arguments.diastolic} mmHg</>}</p>
      <p>측정 시각 {new Date(pending.proposal.arguments.measured_at).toLocaleString("ko-KR")} (기기 현지 시간)</p>
      <p>서버 제안 원래 시각 {pending.proposal.arguments.measured_at}</p>
      {expired ? <p role="alert">저장 확인 시간이 만료되었거나 확인 권한이 없습니다. 다시 제안받아 주세요.</p>
        : <p>확인 버튼을 누를 때까지 저장되지 않습니다.</p>}
      <div className="care-actions">
        <button type="button" disabled={busy || expired} onClick={() => void confirm()}>이 값으로 저장 확인</button>
        <button type="button" disabled={busy} onClick={() => {
          setPending(null); setStatus("저장을 취소했습니다."); setError(""); editor.current?.focus();
        }}>제안 취소</button>
      </div>
    </section>}
    {reply && <>
      <section className="care-card">
        <h2>도우미 답변</h2>
        <p><strong>내 질문</strong> {lastQuestion}</p>
        {reply.evidence_status === "insufficient_evidence" && <p><strong>의료 근거 부족</strong>
          {reply.missing_fields.length > 0 && " · 의료 근거를 적용하는 데 확인할 정보가 있습니다."}</p>}
        <p>{reply.answer}</p>
        {"speechSynthesis" in window && <div className="care-actions">
          <button type="button" onClick={speak}>답변 읽어 주기</button>
          <button type="button" onClick={() => window.speechSynthesis.cancel()}>읽기 중지</button>
        </div>}
      </section>
      {reply.tool_results.some(tool => tool.status !== "confirmation_required") && <section className="care-card">
        <h2>내 측정 기록</h2>
        {reply.tool_results.map((tool, index) => tool.status === "ok" && tool.data?.series
          ? <MeasurementSummary key={index} data={tool.data} />
          : tool.status === "invalid_request" ? <p key={index}>측정값·단위·시각 또는 조회 기간을 다시 확인해 주세요.</p>
          : tool.status === "unavailable" ? <p key={index}>측정 기록을 조회할 수 없습니다.</p> : null)}
      </section>}
      {reply.citations.length > 0 && <section className="care-card">
        <h2>의료 근거 출처</h2>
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
    </>}
  </section>;
}
