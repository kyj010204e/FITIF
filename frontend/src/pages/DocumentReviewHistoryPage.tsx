import { useEffect, useState } from "react";
import { ArrowLeft, ChevronRight, FileText } from "lucide-react";
import { Link, useParams, useSearchParams } from "react-router";
import { useAuth } from "../auth/AuthProvider";
import "./HealthRecordsPage.css";
import "./ReviewedMedicalDocumentPage.css";

type HistoryItem = { encounter_id: number; visit_date: string };
type HistoryList = { items: HistoryItem[]; has_more: boolean };
type CodedItem = { code: string | null; name: string | null };
type HistoryDetail = HistoryItem & {
  diagnoses: CodedItem[];
  prescriptions: (CodedItem & {
    dose: string | null;
    frequency: string | null;
    duration_days: number | null;
  })[];
  blood_pressure: { measured_at: string; systolic: number; diastolic: number }[];
  labs: { measured_at: string; code: "GLUCOSE" | "EGFR"; value: string; unit: string }[];
};
type HistoryData = HistoryList | HistoryDetail;
type HistoryState = { data?: HistoryData; error?: string };

const historyPath = "/records/documents/history";
const apiPath = "/api/documents/review/history";
const pageSize = 20;
const measuredDate = new Intl.DateTimeFormat("ko-KR", {
  timeZone: "Asia/Seoul", dateStyle: "medium", timeStyle: "short",
});

function pageQuery(offset: number) {
  return offset > 0 ? `?offset=${offset}` : "";
}

function HistorySummary({ data, offset }: { data: HistoryList; offset: number }) {
  return (
    <>
      {data.items.length ? (
        <ul className="health-records__list">
          {data.items.map(({ encounter_id, visit_date }) => (
            <li key={encounter_id}>
              <Link to={`${historyPath}/${encounter_id}${pageQuery(offset)}`} className="health-records__card">
                <span className="health-records__icon" aria-hidden="true"><FileText size={20} /></span>
                <span className="health-records__label">
                  <strong><time dateTime={visit_date}>{visit_date}</time></strong>
                  <span>진료 기록 {encounter_id}</span>
                </span>
                <ChevronRight size={20} aria-hidden="true" />
              </Link>
            </li>
          ))}
        </ul>
      ) : <p className="ocr-review__panel">{offset ? "이 페이지에 표시할 기록이 없어요." : "저장한 검수 기록이 없어요."}</p>}
      {(offset > 0 || data.has_more) && (
        <nav aria-label="검수 기록 페이지" className="ocr-review__actions">
          {offset > 0 && <Link to={historyPath + pageQuery(offset - pageSize)}>이전 페이지</Link>}
          {data.has_more && <Link to={historyPath + pageQuery(offset + pageSize)}>다음 페이지</Link>}
        </nav>
      )}
    </>
  );
}

function HistoryDetails({ data }: { data: HistoryDetail }) {
  return (
    <>
      <p>진료일 <time dateTime={data.visit_date}>{data.visit_date}</time></p>
      {data.diagnoses.length > 0 && (
        <section className="ocr-review__panel">
          <h2>진단 {data.diagnoses.length}건</h2>
          {data.diagnoses.map(({ name, code }, index) => (
            <p key={index}><strong>{name || "진단"}</strong>{code && <> · {code}</>}</p>
          ))}
        </section>
      )}
      {data.prescriptions.length > 0 && (
        <section className="ocr-review__panel">
          <h2>처방 {data.prescriptions.length}건</h2>
          {data.prescriptions.map(({ name, code, dose, frequency, duration_days }, index) => (
            <div key={index}>
              <p><strong>{name || "약품"}</strong>{code && <> · {code}</>}</p>
              <p>{[dose && `1회량 ${dose}`, frequency && `복용 횟수 ${frequency}`,
                duration_days && `${duration_days}일`].filter(Boolean).join(" · ")}</p>
            </div>
          ))}
        </section>
      )}
      {(data.blood_pressure.length > 0 || data.labs.length > 0) && (
        <section className="ocr-review__panel">
          <h2>측정값</h2>
          {data.blood_pressure.map(({ measured_at, systolic, diastolic }, index) => (
            <p key={index}>혈압 {systolic}/{diastolic} mmHg · <time dateTime={measured_at}>{measuredDate.format(new Date(measured_at))}</time></p>
          ))}
          {data.labs.map(({ measured_at, code, value, unit }, index) => (
            <p key={index}>{code === "GLUCOSE" ? "혈당" : "eGFR"} {value} {unit} · <time dateTime={measured_at}>{measuredDate.format(new Date(measured_at))}</time></p>
          ))}
        </section>
      )}
    </>
  );
}

function HistoryRequest({ token, url, offset }: { token: string; url: string; offset: number }) {
  const [state, setState] = useState<HistoryState>({});
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    async function load() {
      try {
        const response = await fetch(url, {
          headers: { Authorization: `Bearer ${token}` },
          cache: "no-store",
          signal: controller.signal,
        });
        if (response.status === 401) throw new Error("다시 로그인해 주세요.");
        if (response.status === 404) throw new Error("저장한 검수 기록을 찾지 못했어요.");
        if (!response.ok) throw new Error("검수 기록을 불러오지 못했어요.");
        const data: HistoryData = await response.json();
        if (!controller.signal.aborted) setState({ data });
      } catch (reason) {
        if (!controller.signal.aborted) {
          setState({ error: reason instanceof Error ? reason.message : "검수 기록을 불러오지 못했어요." });
        }
      }
    }
    void load();
    return () => controller.abort();
  }, [attempt, token, url]);

  if (state.error) {
    return (
      <div className="ocr-review__panel">
        <p role="alert">{state.error}</p>
        <button type="button" onClick={() => { setState({}); setAttempt((previous) => previous + 1); }}>다시 시도</button>
      </div>
    );
  }
  if (!state.data) return <p role="status">검수 기록을 불러오고 있어요.</p>;
  return "items" in state.data ? <HistorySummary data={state.data} offset={offset} /> : <HistoryDetails data={state.data} />;
}

export default function DocumentReviewHistoryPage() {
  const { token, member } = useAuth();
  const { encounterId } = useParams();
  const [params] = useSearchParams();
  const requestedOffset = Number(params.get("offset"));
  const offset = Number.isInteger(requestedOffset) && requestedOffset >= 0 && requestedOffset <= 2_147_483_647
    ? requestedOffset : 0;
  const url = encounterId
    ? `${apiPath}/${encodeURIComponent(encounterId)}`
    : `${apiPath}?limit=${pageSize}&offset=${offset}`;
  return (
    <section className="health-records ocr-review" aria-labelledby="document-history-title">
      <Link to={encounterId ? historyPath + pageQuery(offset) : "/records"} className="health-records__back">
        <ArrowLeft size={18} aria-hidden="true" />{encounterId ? "검수 기록 목록" : "건강기록"}
      </Link>
      <h1 id="document-history-title">{encounterId ? "의료문서 검수 상세" : "의료문서 검수 기록"}</h1>
      {token && member && <HistoryRequest key={`${member.member_id}:${url}`} token={token} url={url} offset={offset} />}
    </section>
  );
}
