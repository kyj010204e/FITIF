import { Mic, Paperclip, Send } from "lucide-react";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router";
import { useAuth } from "../auth/useAuth";
import { calendarDateLink, readCalendarDate, toKoreaDateTime } from "../health/calendarDate";
import { errorMessage, patientRequest, RECORDS_CHANGED } from "../measurementApi";
import { getStressDate } from "../stress/stressRecords";
import "./ChatPage.css";

type Draft = {
  diet: { food_summary: string } | null;
  medications: { drug_name: string }[];
  glucose_mg_dl: number | null;
  bp_systolic: number | null;
  bp_diastolic: number | null;
};
type ParseResult = { intent: string; extracted: Draft };
type Proposal = { token: string; proposal: { name: string; arguments: object } };
type Message = { role: "user" | "assistant"; text: string };
type Recognition = {
  lang: string;
  onresult: ((event: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null;
  onerror: (() => void) | null;
  onend: (() => void) | null;
  start(): void;
  abort(): void;
};
type VoiceWindow = Window & {
  SpeechRecognition?: new () => Recognition;
  webkitSpeechRecognition?: new () => Recognition;
};

const measurements = [
  ["glucose_mg_dl", "혈당 (mg/dL)"],
  ["bp_systolic", "수축기 혈압 (mmHg)"],
  ["bp_diastolic", "이완기 혈압 (mmHg)"],
] as const;

export default function MultimodalChatPage() {
  const location = useLocation();
  const date = readCalendarDate(location.search);
  if (date === null) return <Navigate to="/home" replace />;
  return <RecordChat key={location.key} calendarDate={date} />;
}

function RecordChat({ calendarDate }: { calendarDate?: string }) {
  const { token } = useAuth();
  const navigate = useNavigate();
  const [date, setDate] = useState(() => calendarDate ?? getStressDate());
  const [time, setTime] = useState("");
  const [text, setText] = useState("");
  const [attachment, setAttachment] = useState<{ name: string; text: string }>();
  const [dictated, setDictated] = useState(false);
  const [listening, setListening] = useState(false);
  const [draft, setDraft] = useState<Draft>();
  const [messages, setMessages] = useState<Message[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const request = useRef<AbortController | null>(null);
  const recognizer = useRef<Recognition | null>(null);
  const fileField = useRef<HTMLInputElement>(null);
  const transcript = useRef<HTMLDivElement>(null);
  const voice = window as VoiceWindow;
  const RecognitionClass = voice.SpeechRecognition ?? voice.webkitSpeechRecognition;

  useEffect(() => () => {
    request.current?.abort();
    if (recognizer.current) {
      recognizer.current.onend = recognizer.current.onerror = recognizer.current.onresult = null;
      recognizer.current.abort();
    }
  }, []);

  useEffect(() => {
    const panel = transcript.current;
    if (panel) panel.scrollTop = panel.scrollHeight;
  }, [messages, draft, busy, error]);

  function dictate() {
    if (!RecognitionClass || recognizer.current || request.current) return;
    const current = new RecognitionClass();
    recognizer.current = current;
    current.lang = "ko-KR";
    current.onresult = event => {
      const entry = event.results[0]?.[0]?.transcript;
      if (entry) {
        setText(entry.slice(0, 3500));
        setDictated(true);
      }
    };
    current.onerror = () => setError("음성 인식에 실패했어요. 직접 입력할 수 있어요.");
    current.onend = () => { recognizer.current = null; setListening(false); };
    setError("");
    try {
      current.start();
      setListening(true);
    } catch {
      recognizer.current = null;
      setError("마이크를 시작하지 못했어요.");
    }
  }

  async function run(action: (auth: string, signal: AbortSignal) => Promise<void>) {
    if (!token || request.current || listening) return;
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    setError("");
    try {
      await action(token, controller.signal);
    } catch (reason) {
      if (!controller.signal.aborted) setError(reason instanceof Error ? reason.message : errorMessage(reason));
    } finally {
      request.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  async function attach(file: File) {
    if (!["image/jpeg", "image/png", "image/webp"].includes(file.type) || file.size > 10 * 1024 * 1024) {
      setError("10MB 이하의 JPG, PNG, WebP 이미지를 선택해 주세요.");
      return;
    }
    await run(async (auth, signal) => {
      const response = await fetch("/api/documents/ocr", {
        method: "POST", body: file, signal, cache: "no-store",
        headers: { Authorization: "Bearer " + auth, "Content-Type": file.type },
      });
      if (!response.ok) throw new Error("이미지에서 글자를 읽지 못했어요.");
      const result: { blocks?: string[] } = await response.json();
      const ocr = result.blocks?.join("\n").trim();
      if (!ocr) throw new Error("사진에서 읽을 수 있는 글자가 없어요.");
      if (!signal.aborted) setAttachment({ name: file.name, text: ocr.slice(0, 6000) });
    });
  }

  function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const content = text.trim();
    if (!content && !attachment) return;
    void run(async (auth, signal) => {
      const result = await patientRequest<ParseResult>(auth, "/api/chat/multimodal/parse", {
        method: "POST", signal, body: JSON.stringify({
          text: content || "첨부 사진의 글자를 분석해 주세요.",
          ocr_text: attachment?.text, target_date: date,
          source_channel: attachment ? "image_ocr" : dictated ? "voice" : "text",
          pending_draft: draft,
        }),
      });
      if (signal.aborted) return;
      const data = result.extracted;
      const found = measurements.some(([key]) => data[key] !== null) || !!data.diet || data.medications.length > 0;
      if (result.intent === "cancel_pending") setDraft(undefined);
      if (found && ["extract", "merge_update"].includes(result.intent)) setDraft(data);
      const reply = result.intent === "cancel_pending" ? "기록 초안을 취소했어요."
        : result.intent === "commit_pending" ? "아래에서 날짜·시각과 측정값을 확인한 뒤 저장해 주세요."
        : found ? "추출한 항목을 확인해 주세요."
        : "확인할 기록을 찾지 못했어요. 측정값이나 기록 내용을 다시 입력해 주세요.";
      setMessages(current => [...current,
        { role: "user", text: content || `사진 첨부 · ${attachment?.name}` },
        { role: "assistant", text: reply },
      ]);
      setText("");
      setDictated(false);
      setAttachment(undefined);
    });
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!draft || !time) return;
    void run(async (auth, signal) => {
      const { proposals } = await patientRequest<{ proposals: Proposal[] }>(auth, "/api/chat/multimodal/prepare", {
        method: "POST", signal, body: JSON.stringify({
          record_date: date, measured_at: `${date}T${time}:00+09:00`,
          glucose_mg_dl: draft.glucose_mg_dl, bp_systolic: draft.bp_systolic, bp_diastolic: draft.bp_diastolic,
        }),
      });
      for (const proposal of proposals) {
        await patientRequest(auth, "/api/chat/measurements/confirm", {
          method: "POST", signal, body: JSON.stringify({
            confirmed: true, token: proposal.token, proposal: proposal.proposal,
          }),
        });
        if (signal.aborted) return;
        // 두 항목 중 하나만 저장된 뒤 실패하면 남은 항목만 다음에 시도한다.
        setDraft(current => current && (proposal.proposal.name === "record_glucose"
          ? { ...current, glucose_mg_dl: null }
          : { ...current, bp_systolic: null, bp_diastolic: null }));
        window.dispatchEvent(new Event(RECORDS_CHANGED));
      }
      void navigate(calendarDateLink("/home", date), { replace: true });
    });
  }

  const hasMeasurements = draft && measurements.some(([key]) => draft[key] !== null);

  return (
    <section className="voice-chat" aria-labelledby="record-chat-title">
      <header className="voice-chat__header">
        <h1 id="record-chat-title">채팅으로 기록</h1>
        <Link to={calendarDate ? calendarDateLink("/home", calendarDate) : "/chat"}>
          {calendarDate ? "캘린더" : "도우미 채팅"}
        </Link>
      </header>
      <label className="voice-chat__record-field">기록 날짜
        <input type="date" value={date} max={getStressDate()} required
          disabled={busy || !!calendarDate || !!draft} onChange={event => setDate(event.target.value)} />
      </label>

      <div ref={transcript} className="voice-chat__messages" role="log" aria-label="기록 채팅 메시지" tabIndex={0}>
        {!messages.length && <p className="voice-chat__intro">측정값을 입력하거나 사진을 첨부해 주세요.</p>}
        {messages.map(({ role, text: content }, index) => (
          <p className={`voice-chat__message voice-chat__message--${role}`} key={index}>{content}</p>
        ))}
        {draft && <form className="voice-chat__details voice-chat__confirm" onSubmit={save} aria-label="추출 결과 확인">
          {draft.diet && <p>추출한 식단 · {draft.diet.food_summary}</p>}
          {draft.medications.length > 0 && <p>추출한 약물 · {draft.medications.map(item => item.drug_name).join(", ")}</p>}
          {(draft.diet || draft.medications.length > 0) && <p>식단과 복약은 추출 결과를 확인할 수 있어요.</p>}
          {hasMeasurements && <>
            {measurements.map(([key, label]) => <label key={key} className="voice-chat__record-field">{label}
              <input type="number" min={key === "glucose_mg_dl" ? "0.1" : "1"}
                max={key === "glucose_mg_dl" ? "1000" : "500"} step={key === "glucose_mg_dl" ? "0.1" : "1"}
                value={draft[key] ?? ""} disabled={busy} onChange={event => {
                  const value = event.target.valueAsNumber;
                  setDraft({ ...draft, [key]: Number.isFinite(value) ? value : null });
                }} />
            </label>)}
            <label className="voice-chat__record-field">측정 시각 (한국시간)
              <input type="time" value={time} max={date === getStressDate() ? toKoreaDateTime().slice(11) : undefined}
                required disabled={busy} onChange={event => setTime(event.target.value)} />
            </label>
          </>}
          <div className="voice-chat__actions">
            {hasMeasurements && <button type="submit" disabled={busy || !date}>측정값 확인 후 저장</button>}
            <button type="button" disabled={busy} onClick={() => { setDraft(undefined); setTime(""); }}>초안 취소</button>
          </div>
        </form>}
        {busy && <p className="voice-chat__status" role="status">요청을 처리하고 있어요…</p>}
        {error && <p className="voice-chat__error" role="alert">{error}</p>}
      </div>

      <form className="voice-chat__input" onSubmit={send}>
        {attachment && <div className="voice-chat__actions">
          <span>{attachment.name}</span>
          <button type="button" disabled={busy} onClick={() => setAttachment(undefined)}>첨부 제거</button>
        </div>}
        {dictated && <p className="voice-chat__hint">인식한 문장을 확인한 뒤 보내 주세요.</p>}
        <div className="voice-chat__composer">
          <input ref={fileField} type="file" hidden accept="image/jpeg,image/png,image/webp"
            onChange={event => {
              const file = event.currentTarget.files?.[0];
              event.currentTarget.value = "";
              if (file) void attach(file);
            }} />
          <button type="button" aria-label="사진 첨부" disabled={busy || listening}
            onClick={() => fileField.current?.click()}><Paperclip size={18} aria-hidden="true" /></button>
          {RecognitionClass && <button type="button" aria-label="음성 입력 시작" disabled={busy || listening}
            onClick={dictate}><Mic size={18} aria-hidden="true" /></button>}
          <textarea aria-label="기록할 내용" placeholder={listening ? "듣는 중…" : "기록할 내용 입력"}
            rows={1} value={text} maxLength={3500} readOnly={busy || listening}
            onChange={event => setText(event.target.value)} />
          <button className="voice-chat__send" type="submit" aria-label="기록 분석"
            disabled={busy || listening || !date || (!text.trim() && !attachment)}><Send size={19} aria-hidden="true" /></button>
        </div>
      </form>
    </section>
  );
}
