import { createContext, useContext, useEffect, useRef, useState, type FormEvent, type ReactNode, type Dispatch, type SetStateAction } from "react";
import { ArrowLeft } from "lucide-react";
import { Link } from "react-router";
import { useAuth } from "../auth/AuthProvider";
import { asObject, emptyMeasurements, extractMedicalOcr, type Candidate, type Measurements } from "./extractMedicalOcr";
import "./ReviewedMedicalDocumentPage.css";

type Match = { id: number; code: string; name: string; requires_review?: boolean };
type Row = Candidate & {
  key: string;
  matches: Match[];
  selected?: Match;
  message?: string;
};
type ReviewDraft = {
  id: string;
  file: File;
  text: string;
  qualityWarning: boolean;
  rows: Row[];
  readings: Measurements;
  visitDate: string;
  measuredAt: string;
};

const ReviewDraftContext = createContext<{
  draft: ReviewDraft | null;
  setDraft: Dispatch<SetStateAction<ReviewDraft | null>>;
} | null>(null);

function ReviewDraftSession({ children }: { children: ReactNode }) {
  const [draft, setDraft] = useState<ReviewDraft | null>(null);
  return <ReviewDraftContext.Provider value={{ draft, setDraft }}>{children}</ReviewDraftContext.Provider>;
}

export function MedicalDocumentDraftProvider({ children }: { children: ReactNode }) {
  const { member } = useAuth();
  // 로그인한 회원의 화면 이동 동안만 원본과 편집 내용을 메모리에 유지한다.
  return <ReviewDraftSession key={member?.member_id}>{children}</ReviewDraftSession>;
}

function OriginalDocumentImage({ file }: { file: File }) {
  const image = useRef<HTMLImageElement>(null);
  useEffect(() => {
    const element = image.current;
    if (!element) return;
    const url = URL.createObjectURL(file);
    element.src = url;
    return () => URL.revokeObjectURL(url);
  }, [file]);
  return <img ref={image} alt="검수할 원본 의료문서" />;
}

const imageTypes: Record<string, string> = {
  jpg: "image/jpeg", jpeg: "image/jpeg", png: "image/png", webp: "image/webp",
};
const fields = [
  ["systolic", "수축기 혈압 (mmHg)", "1"],
  ["diastolic", "이완기 혈압 (mmHg)", "1"],
  ["glucose", "혈당 (mg/dL)", "0.001"],
  ["egfr", "eGFR (mL/min/1.73m²)", "0.001"],
] as const;

function makeId() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) =>
    byte.toString(16).padStart(2, "0"),
  ).join("");
}

async function requestJson(path: string, token: string, contentType: string, body: BodyInit, signal: AbortSignal) {
  const response = await fetch(path, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}`, "Content-Type": contentType },
    body,
    signal,
  });
  if (response.status === 401) throw new Error("다시 로그인해 주세요.");
  if (response.status === 404) {
    const message = path.endsWith("/matches")
      ? "3060 서버에 진단·약품 코드 조회 API가 아직 연결되지 않았어요."
      : "3060 서버에 요청한 의료문서 API가 아직 연결되지 않았어요.";
    throw new Error(message);
  }
  const data: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = asObject(data).detail;
    throw new Error(typeof detail === "string" ? detail : "요청에 실패했어요. 잠시 후 다시 시도해 주세요.");
  }
  return data;
}

async function matchCandidate(row: Row, auth: string, signal: AbortSignal): Promise<Row> {
  try {
    const data = await requestJson("/api/documents/review/matches", auth, "application/json",
      JSON.stringify({
        kind: row.kind,
        term: row.code ?? row.term,
        ...(row.kind === "drug" && { include_review_candidates: true }),
      }), signal);
    if (!Array.isArray(data)) throw new Error("코드 조회 결과를 읽을 수 없어요.");
    const matches = data as Match[];
    const selected = matches.length === 1 && (row.kind === "drug" || !matches[0].requires_review)
      ? matches[0] : undefined;
    let message: string | undefined;
    if (matches.length === 0) {
      message = "일치하는 코드가 없어요. 인식된 이름이나 코드를 수정하거나 항목을 제외해 주세요.";
    } else if (!selected) {
      message = row.kind === "drug"
        ? "원본의 약품명과 함량·제형을 대조한 뒤 저장할 코드를 선택해 주세요."
        : "원본의 진단 코드와 대조한 뒤 저장할 코드를 선택해 주세요.";
    }
    return { ...row, matches, selected, message };
  } catch (error) {
    if (signal.aborted) throw error;
    return {
      ...row, matches: [], selected: undefined,
      message: error instanceof Error ? error.message : "코드를 조회하지 못했어요. 다시 조회해 주세요.",
    };
  }
}

function ReviewItemSummary({ row }: { row: Row }) {
  const isDrug = row.kind === "drug";
  const code = row.selected?.code ?? row.code;
  const diagnosisCode = code?.replace(/^([A-Z]\d{2})([A-Z0-9]+)$/i, "$1.$2");
  // HIRA의 포장 설명은 상세 코드 선택에 표시하고, 목록에서는 제품명을 먼저 보여 준다.
  const name = isDrug ? row.selected?.name.split(/_\s*\(/)[0].trim() || row.term : row.selected?.name;
  const heading = isDrug ? name : diagnosisCode || row.term;
  const frequency = row.frequency?.trim();
  const details = isDrug ? [
    code && `${row.selected ? "약품 코드" : "인식 코드"} ${code}`,
    row.dose?.trim() && `용량 ${row.dose.trim()}`,
    frequency && (/^\d+(?:\.\d+)?\s*회?$/.test(frequency)
      ? `1일 ${frequency.replace(/\s*회$/, "")}회` : frequency),
    row.duration && `${row.duration}일`,
  ].filter(Boolean).join(" · ") : name;

  return (
    <summary className="ocr-review__item-summary">
      <span className="ocr-review__item-heading">
        <strong>{heading || (isDrug ? "약품" : "진단")}</strong>
        {!row.selected && <small className="ocr-review__pending">코드 확인 필요</small>}
      </span>
      {details && <span className="ocr-review__item-meta">{details}</span>}
    </summary>
  );
}

export default function ReviewedMedicalDocumentPage() {
  const { token } = useAuth();
  const review = useContext(ReviewDraftContext);
  if (!review) throw new Error("의료문서 검수 화면의 상태가 초기화되지 않았어요.");
  const { draft, setDraft } = review;
  const [file, setFile] = useState<File>();
  const [confirmed, setConfirmed] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<"ocr" | "lookup" | "save" | "">("");
  const active = useRef<AbortController | null>(null);
  const { rows = [], readings = emptyMeasurements, visitDate = "", measuredAt = "" } = draft ?? {};
  const isMeasuring = Object.values(readings).some(Boolean);
  const pendingMatches = rows.some((row) => !row.selected);
  const groups = [
    { title: "진단", rows: rows.filter(({ kind }) => kind === "diagnosis") },
    { title: "처방", rows: rows.filter(({ kind }) => kind === "drug") },
  ];

  useEffect(() => () => active.current?.abort(), []);

  function clearReview() {
    setDraft(null);
    setFile(undefined);
    setConfirmed(false);
    setSaved(false);
    setError("");
  }

  function updateDraft(update: (previous: ReviewDraft) => ReviewDraft) {
    setConfirmed(false);
    setDraft((previous) => previous ? update(previous) : null);
  }

  function updateRow(key: string, changes: Partial<Row>) {
    updateDraft((previous) => ({
      ...previous,
      rows: previous.rows.map((row) => row.key === key ? { ...row, ...changes } : row),
    }));
  }

  async function run(task: "ocr" | "lookup" | "save", action: (token: string, signal: AbortSignal) => Promise<void>) {
    if (active.current) return;
    if (!token) {
      setError("다시 로그인해 주세요.");
      return;
    }
    const controller = new AbortController();
    active.current = controller;
    setError("");
    setBusy(task);
    try {
      await action(token, controller.signal);
    } catch (reason) {
      if (!controller.signal.aborted) {
        setError(reason instanceof Error ? reason.message : "요청에 실패했어요.");
      }
    } finally {
      active.current = null;
      if (!controller.signal.aborted) setBusy("");
    }
  }

  function recognize(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (draft || !file || active.current) return;
    setSaved(false);
    const extension = file.name.split(".").pop()?.toLowerCase() ?? "";
    const contentType = imageTypes[extension];
    if (!contentType || file.size < 1 || file.size > 10 * 1024 * 1024) {
      setError("비어 있지 않은 10MB 이하 JPG, PNG, WebP 사진을 선택해 주세요.");
      return;
    }
    void run("ocr", async (auth, signal) => {
      const data = await requestJson("/api/documents/ocr", auth, contentType, file, signal);
      const extracted = extractMedicalOcr(data);
      if (!extracted.text) throw new Error("읽을 수 있는 글자가 없어요. 사진을 다시 선택해 주세요.");

      const candidates = extracted.candidates.map((candidate) => ({ ...candidate, key: makeId(), matches: [] }));
      const matched: Row[] = [];
      // 여러 약품이 있는 문서도 기존 코드 조회 API에 한꺼번에 부하를 주지 않는다.
      for (let i = 0; i < candidates.length; i += 4) {
        const batch = await Promise.all(candidates.slice(i, i + 4).map((row) => matchCandidate(row, auth, signal)));
        matched.push(...batch);
      }
      if (signal.aborted) return;
      setDraft({
        id: makeId(),
        file,
        text: extracted.text,
        qualityWarning: asObject(asObject(data).quality).status === "WARNING",
        rows: matched,
        readings: extracted.readings,
        visitDate: extracted.visitDate,
        measuredAt: extracted.measuredAt,
      });
      setFile(undefined);
    });
  }

  function lookup(row: Row) {
    void run("lookup", async (auth, signal) => {
      const matched = await matchCandidate(row, auth, signal);
      if (!signal.aborted) updateRow(row.key, matched);
    });
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!draft || !confirmed || pendingMatches || (!rows.length && !isMeasuring) || saved) return;
    const payload = {
      review_id: draft.id,
      confirmed,
      visit_date: visitDate,
      diagnosis_ids: rows.filter((row) => row.kind === "diagnosis").map((row) => row.selected?.id),
      prescriptions: rows.filter((row) => row.kind === "drug").map((row) => ({
        drug_id: row.selected?.id,
        dose: row.dose?.trim() || null,
        frequency: row.frequency?.trim() || null,
        duration_days: row.duration ? Number(row.duration) : null,
      })),
      measurement: isMeasuring ? {
        measured_at: `${measuredAt}:00+09:00`,
        systolic: readings.systolic ? Number(readings.systolic) : null,
        diastolic: readings.diastolic ? Number(readings.diastolic) : null,
        glucose: readings.glucose || null,
        egfr: readings.egfr || null,
      } : null,
    };
    void run("save", async (auth, signal) => {
      const data = await requestJson("/api/documents/review", auth, "application/json",
        JSON.stringify(payload), signal);
      if (!Number.isInteger(asObject(data).encounter_id)) throw new Error("저장 응답을 확인할 수 없어요. 같은 내용으로 다시 시도해 주세요.");
      if (signal.aborted) return;
      clearReview();
      setSaved(true);
    });
  }

  return (
    <section className="health-records ocr-review" aria-labelledby="medical-document-title">
      <Link to="/records" className="health-records__back"><ArrowLeft size={18} aria-hidden="true" />건강기록</Link>
      <h1 id="medical-document-title">의료문서 등록</h1>
      <Link to="/records/documents/history" className="health-records__back">검수 기록 보기</Link>
      {!draft && (
        <form className="ocr-review__panel" onSubmit={recognize} aria-busy={busy === "ocr"}>
          <label htmlFor="medical-document-file">처방전·진단서·검사결과지 사진</label>
          <small id="medical-document-formats">JPG, PNG, WebP · 최대 10MB</small>
          <input id="medical-document-file" type="file" accept=".jpg,.jpeg,.png,.webp"
            aria-describedby="medical-document-formats" disabled={Boolean(busy)}
            onChange={(event) => {
              setFile(event.target.files?.[0]);
              setSaved(false);
              setError("");
            }} />
          <button type="submit" disabled={!file || Boolean(busy) || saved}>
            {busy === "ocr" ? "인식 중…" : "문서 인식하기"}
          </button>
        </form>
      )}
      {busy === "ocr" && <p role="status">사진에서 항목을 추출하고 진단·약품 코드를 조회하고 있어요.</p>}
      {error && !draft && <p role="alert" className="ocr-review__error">{error}</p>}
      {saved && <p role="status" className="ocr-review__panel">검수한 항목을 저장했어요.</p>}
      {draft && !rows.length && !isMeasuring && (
        <section className="ocr-review__panel" aria-labelledby="ocr-empty-title">
          <h2 id="ocr-empty-title">저장할 항목이 없어요</h2>
          <p>원본과 인식 텍스트를 확인할 수 있어요. 새로 인식하려면 이 검수를 취소해 주세요.</p>
          <details>
            <summary>원본 사진과 인식 텍스트 보기</summary>
            <OriginalDocumentImage file={draft.file} />
            <pre>{draft.text}</pre>
          </details>
          <button type="button" onClick={clearReview}>검수 취소</button>
        </section>
      )}
      {draft && (rows.length > 0 || isMeasuring) && (
        <form className="ocr-review__panel" onSubmit={save} aria-labelledby="review-title"
          onInvalid={(event) => {
            let details = (event.target as HTMLElement).closest("details");
            while (details) {
              details.open = true;
              details = details.parentElement?.closest("details") ?? null;
            }
          }}>
          <h2 id="review-title">인식 결과 검수</h2>
          {draft.qualityWarning && <p role="status">사진 품질이 낮을 수 있어요. 인식 결과를 원본과 꼼꼼히 비교해 주세요.</p>}
          <p>이 문서를 저장하거나 검수를 취소하면 새 문서를 인식할 수 있어요.</p>
          <details>
            <summary>원본 사진과 인식 텍스트 보기</summary>
            <OriginalDocumentImage file={draft.file} />
            <pre>{draft.text}</pre>
          </details>
          <fieldset disabled={Boolean(busy)}>
            <label>진료일
              {!visitDate && <small>문서에서 진료일을 확정하지 못했어요. 원본에 적힌 날짜를 확인해 주세요.</small>}
              <input type="date" required value={visitDate} onChange={(event) => {
                const date = event.target.value;
                updateDraft((previous) => ({ ...previous, visitDate: date }));
              }} />
            </label>
            {groups.filter((group) => group.rows.length > 0).map((group) => (
              <details key={group.title} className="ocr-review__group" open>
                <summary className="ocr-review__group-summary">{group.title} {group.rows.length}건</summary>
                <div className="ocr-review__items">
                  {group.rows.map((row) => (
                    <details key={row.key} className="ocr-review__item">
                      <ReviewItemSummary row={row} />
                      <div className="ocr-review__item-editor">
                        {row.code && row.code !== row.term && <small>인식된 코드 {row.code}</small>}
                        <label>인식된 이름 또는 코드
                          <input value={row.term} maxLength={200}
                            onChange={(event) => updateRow(row.key, { term: event.target.value, code: undefined, matches: [], selected: undefined, message: undefined })} />
                        </label>
                        <div className="ocr-review__actions">
                          <button type="button" disabled={!row.term.trim()} onClick={() => lookup(row)}>코드 조회</button>
                          <button type="button" onClick={() => updateDraft((previous) => ({
                            ...previous, rows: previous.rows.filter(({ key }) => key !== row.key),
                          }))}>항목 제외</button>
                        </div>
                        {row.message && <small role="status">{row.message}</small>}
                        {row.matches.length > 0 && (
                          <label>저장할 코드
                            <select value={row.selected?.id ?? ""}
                              onChange={(event) => updateRow(row.key, {
                                selected: row.matches.find((item) => String(item.id) === event.target.value),
                                message: undefined,
                              })}>
                              <option value="">선택해 주세요</option>
                              {row.matches.map((item) => <option value={item.id} key={item.id}>{item.code} · {item.name}</option>)}
                            </select>
                          </label>
                        )}
                        {row.kind === "drug" && (
                          <>
                            <label>용량 <input value={row.dose ?? ""} maxLength={50} onChange={(event) => updateRow(row.key, { dose: event.target.value })} /></label>
                            <label>복용 횟수 <input value={row.frequency ?? ""} maxLength={50} onChange={(event) => updateRow(row.key, { frequency: event.target.value })} /></label>
                            <label>투약일수 <input type="number" min={1} max={32767} step="1" value={row.duration ?? ""} onChange={(event) => updateRow(row.key, { duration: event.target.value })} /></label>
                          </>
                        )}
                      </div>
                    </details>
                  ))}
                </div>
              </details>
            ))}
            {isMeasuring && <fieldset>
              <legend>측정값</legend>
              <p>원본에 표시된 단위와 측정 시각을 확인해 주세요. 아래 값은 같은 시각으로 기록돼요.</p>
              {fields.filter(([key]) => readings[key] || (key === "systolic" && readings.diastolic) || (key === "diastolic" && readings.systolic)).map(([key, label, step]) => (
                <label key={key}>{label}
                  <input type="number" min={step === "1" ? "1" : "0"} step={step}
                    required={key === "systolic" ? Boolean(readings.diastolic) : key === "diastolic" && Boolean(readings.systolic)}
                    value={readings[key]}
                    onChange={(event) => {
                      const value = event.target.value;
                      updateDraft((previous) => ({
                        ...previous, readings: { ...previous.readings, [key]: value },
                      }));
                    }} />
                </label>
              ))}
              <label>측정·채취 날짜와 시각 (한국시간)
                {!measuredAt && <small>문서에서 시각을 찾지 못했어요. 원본에 적힌 실제 시각을 확인해 주세요.</small>}
                <input required type="datetime-local" value={measuredAt}
                  onChange={(event) => {
                    const time = event.target.value;
                    updateDraft((previous) => ({ ...previous, measuredAt: time }));
                  }} />
              </label>
            </fieldset>}
            <label className="ocr-review__confirm">
              <input type="checkbox" required checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />
              원본과 저장할 항목을 비교해 확인했어요.
            </label>
            {pendingMatches && <small>코드를 선택하거나 매칭되지 않은 항목을 제외해 주세요.</small>}
          </fieldset>
          {error && <p role="alert" className="ocr-review__error">{error}</p>}
          <div className="ocr-review__review-actions">
            <button type="button" disabled={Boolean(busy)} onClick={clearReview}>검수 취소</button>
            <button type="submit" disabled={!confirmed || pendingMatches || Boolean(busy)}>
              {busy === "save" ? "저장 중…" : "검수 완료 및 저장"}
            </button>
          </div>
        </form>
      )}
    </section>
  );
}
