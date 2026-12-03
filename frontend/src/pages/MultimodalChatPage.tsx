import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router";
import { useAuth } from "../auth/useAuth";
import { calendarDateLink, readCalendarDate, toKoreaDateTime } from "../health/calendarDate";
import { errorMessage, patientRequest, RECORDS_CHANGED } from "../measurementApi";
import { getStressDate } from "../stress/stressRecords";
import "./MultimodalChatPage.css";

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
    <section className="multimodal-chat-page" aria-labelledby="record-chat-title">
      <header className="chat-topbar">
        <h1 id="record-chat-title">FITIF 멀티모달 건강 기록 채팅</h1>
        <nav className="chat-nav-links" aria-label="건강 기록 메뉴">
          <Link to={calendarDateLink("/home", calendarDate)}>홈 캘린더</Link>
          <Link to="/diet">신장·대사 CDSS</Link>
          <Link to="/records">기록 조회</Link>
          <Link to="/chat/assistant">건강 도우미</Link>
        </nav>
      </header>
      <label className="chat-date-bar">캘린더 연동 기준 날짜
        <input type="date" value={date} max={getStressDate()} required
          disabled={busy || !!calendarDate || !!draft} onChange={event => setDate(event.target.value)} />
      </label>

      <div className="chat-quick-chips" role="group" aria-label="기록 입력 예시">
        {[
          ["식단 예시 입력", "점심으로 김치볶음밥 1공기를 먹었어"],
          ["복약 예시 입력", "아침 식후에 메트포르민을 복용했어"],
          ["혈당·혈압 예시", "식후 혈당 118이고 혈압 126/82 나왔어"],
        ].map(([label, example]) => (
          <button type="button" key={label} disabled={busy || listening}
            onClick={() => { setText(example); setDictated(false); }}>+ {label}</button>
        ))}
      </div>

      <div ref={transcript} className="chat-stream" role="log" aria-label="기록 채팅 메시지" tabIndex={0}>
        <p className="chat-bubble assistant">
          식단, 복약, 혈당·혈압을 입력하거나 사진을 첨부해 주세요.
        </p>
        {messages.map(({ role, text: content }, index) => (
          <p className={`chat-bubble ${role}`} key={index}>{content}</p>
        ))}
        {busy && <p className="chat-status" role="status">요청을 처리하고 있어요…</p>}
      </div>

      {draft && <form className="chat-confirm-card" onSubmit={save} aria-labelledby="multimodal-draft-title">
        <h2 id="multimodal-draft-title">추출 결과 확인 ({date})</h2>
        {draft.diet && <p className="extract-box">추출한 식단 · {draft.diet.food_summary}</p>}
        {draft.medications.length > 0 && (
          <p className="extract-box">추출한 약물 · {draft.medications.map(item => item.drug_name).join(", ")}</p>
        )}
        {(draft.diet || draft.medications.length > 0) && <p>식단과 복약은 추출 결과를 확인할 수 있어요.</p>}
        {hasMeasurements && <div className="extract-box">
          {measurements.map(([key, label]) => <label key={key} className="chat-record-field">{label}
            <input type="number" min={key === "glucose_mg_dl" ? "0.1" : "1"}
              max={key === "glucose_mg_dl" ? "1000" : "500"} step={key === "glucose_mg_dl" ? "0.1" : "1"}
              value={draft[key] ?? ""} disabled={busy} onChange={event => {
                const value = event.target.valueAsNumber;
                setDraft({ ...draft, [key]: Number.isFinite(value) ? value : null });
              }} />
          </label>)}
          <label className="chat-record-field">측정 시각 (한국시간)
            <input type="time" value={time} max={date === getStressDate() ? toKoreaDateTime().slice(11) : undefined}
              required disabled={busy} onChange={event => setTime(event.target.value)} />
          </label>
        </div>}
        <div className="chat-tool-btns">
          {hasMeasurements && <button className="btn-primary" type="submit" disabled={busy || !date}>측정값 확인 후 저장</button>}
          <button className="btn-secondary" type="button" disabled={busy}
            onClick={() => { setDraft(undefined); setTime(""); }}>초안 취소</button>
        </div>
      </form>}

      <form className="chat-composer" onSubmit={send}>
        {attachment && <div className="chat-tool-btns">
          <span>{attachment.name}</span>
          <button className="btn-secondary" type="button" disabled={busy}
            onClick={() => setAttachment(undefined)}>첨부 제거</button>
        </div>}
        {dictated && <p className="chat-status">인식한 문장을 확인한 뒤 보내 주세요.</p>}
        <textarea aria-label="기록할 내용" placeholder={listening ? "듣는 중…" : "기록할 내용을 입력해 주세요"}
          rows={3} value={text} maxLength={3500} readOnly={busy || listening} onChange={event => setText(event.target.value)}
          onKeyDown={event => {
            if (event.key !== "Enter" || event.shiftKey || event.nativeEvent.isComposing) return;
            event.preventDefault();
            event.currentTarget.form?.requestSubmit();
          }} />
        <div className="chat-toolbar">
          <div className="chat-tool-btns">
            <input ref={fileField} type="file" hidden accept="image/jpeg,image/png,image/webp"
              onChange={event => {
                const file = event.currentTarget.files?.[0];
                event.currentTarget.value = "";
                if (file) void attach(file);
              }} />
            <button className="btn-secondary" type="button" disabled={busy || listening}
              onClick={() => fileField.current?.click()}>사진/처방전 OCR</button>
            {RecognitionClass && <button className="btn-secondary" type="button" disabled={busy || listening}
              onClick={dictate}>{listening ? "듣는 중…" : "음성 입력"}</button>}
          </div>
          <button className="btn-primary" type="submit" aria-label="기록 분석"
            disabled={busy || listening || !date || (!text.trim() && !attachment)}>전송 및 분석</button>
        </div>
      </form>
      {error && <p className="chat-error" role="alert">{error}</p>}
    </section>
  );
}
