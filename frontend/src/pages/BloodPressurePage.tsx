import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { useAuth } from "../auth/useAuth";
import { errorMessage, patientRequest, RECORDS_CHANGED } from "../measurementApi";

type Reading = { reading_id: number; systolic_mm_hg: number; diastolic_mm_hg: number; measured_at: string; note: string | null };
const endpoint = "/api/blood-pressure/readings";

function localInput(iso: string) {
  const date = new Date(iso);
  return new Date(date.getTime() - date.getTimezoneOffset() * 60_000).toISOString().slice(0, 19);
}

export default function BloodPressurePage() {
  const { token } = useAuth();
  const [rows, setRows] = useState<Reading[]>([]);
  const [refresh, setRefresh] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [editing, setEditing] = useState<number | null>(null);
  const [deleting, setDeleting] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [time, setTime] = useState(() => localInput(new Date().toISOString()));
  const [systolic, setSystolic] = useState("");
  const [diastolic, setDiastolic] = useState("");
  const [note, setNote] = useState("");
  const mutation = useRef<AbortController | null>(null);
  const firstField = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!token) return;
    const controller = new AbortController();
    patientRequest<{readings: Reading[]}>(token, endpoint, {signal: controller.signal})
      .then(data => { if (!controller.signal.aborted) setRows(data.readings); })
      .catch(reason => { if (!controller.signal.aborted) setError(errorMessage(reason)); })
      .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [token, refresh]);

  useEffect(() => () => mutation.current?.abort(), [token]);

  function reset() {
    setEditing(null); setSystolic(""); setDiastolic(""); setNote("");
    setTime(localInput(new Date().toISOString()));
  }

  async function update(method: string, id: number | null, body?: object) {
    if (!token || mutation.current) return;
    const controller = new AbortController();
    mutation.current = controller;
    setBusy(true); setError(""); setNotice("");
    try {
      await patientRequest(token, id === null ? endpoint : endpoint + "/" + id, {
        method, body: body ? JSON.stringify(body) : undefined, signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      setDeleting(null);
      if (method !== "DELETE" || editing === id) reset();
      setNotice(method === "DELETE" ? "기록을 삭제했습니다." : "혈압 기록을 저장했습니다.");
      setLoading(true); setRefresh(value => value + 1);
      window.dispatchEvent(new Event(RECORDS_CHANGED));
    } catch (reason) {
      if (!controller.signal.aborted) setError(errorMessage(reason));
    } finally {
      if (mutation.current === controller) mutation.current = null;
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const upper = Number(systolic), lower = Number(diastolic), date = new Date(time);
    if (!Number.isInteger(upper) || !Number.isInteger(lower) || lower < 1 || upper > 500 ||
        upper <= lower || !Number.isFinite(date.getTime()) || date.getTime() > Date.now() ||
        localInput(date.toISOString()).slice(0, time.length) !== time) {
      setError("수축기·이완기 혈압과 현재보다 늦지 않은 측정 시각을 확인해 주세요.");
      return;
    }
    void update(editing === null ? "POST" : "PUT", editing, {
      systolic_mm_hg: upper, diastolic_mm_hg: lower, measured_at: date.toISOString(), note: note.trim() || null,
    });
  }

  return <section className="care-page">
    <h1>혈압 기록</h1>
    <Link to="/records">건강기록과 기간별 통계</Link>
    <form className="care-card care-form" onSubmit={submit}>
      <h2>{editing === null ? "새 혈압 기록" : "혈압 기록 수정"}</h2>
      <label>수축기 (mmHg)<input ref={firstField} type="number" required min="1" max="500" step="1" value={systolic} onChange={e => setSystolic(e.target.value)} /></label>
      <label>이완기 (mmHg)<input type="number" required min="1" max="500" step="1" value={diastolic} onChange={e => setDiastolic(e.target.value)} /></label>
      <label>측정 시각 (기기 현지 시간)<input type="datetime-local" step="1" required value={time} onChange={e => setTime(e.target.value)} /></label>
      <label>메모 (선택)<input maxLength={500} value={note} onChange={e => setNote(e.target.value)} /></label>
      <div className="care-actions">
        <button type="submit" disabled={busy}>혈압 기록 저장</button>
        {editing !== null && <button type="button" disabled={busy} onClick={reset}>수정 취소</button>}
      </div>
    </form>
    {error && <p role="alert">{error}</p>}
    <p role="status">{notice || (loading ? "기록을 불러오는 중입니다." : "")}</p>
    <h2>최근 기록</h2>
    <button type="button" disabled={loading || busy} onClick={() => { setError(""); setLoading(true); setRefresh(n => n + 1); }}>기록 새로고침</button>
    {!loading && !error && rows.length === 0 && <p>저장된 혈압 기록이 없습니다.</p>}
    {rows.map(row => <article className="care-card" key={row.reading_id}>
      <h3>{row.systolic_mm_hg} / {row.diastolic_mm_hg} mmHg</h3>
      <p>{new Date(row.measured_at).toLocaleString("ko-KR")}</p>
      {row.note && <p>{row.note}</p>}
      <div className="care-actions">
        {deleting === row.reading_id ? <>
          <span>이 기록을 삭제할까요?</span>
          <button type="button" disabled={busy} onClick={() => void update("DELETE", row.reading_id)}>삭제 확인</button>
          <button type="button" disabled={busy} onClick={() => setDeleting(null)}>삭제 취소</button>
        </> : <>
          <button type="button" disabled={busy} onClick={() => {
            setEditing(row.reading_id); setSystolic(String(row.systolic_mm_hg)); setDiastolic(String(row.diastolic_mm_hg));
            setTime(localInput(row.measured_at)); setNote(row.note ?? ""); firstField.current?.focus();
          }}>수정</button>
          <button type="button" disabled={busy} onClick={() => setDeleting(row.reading_id)}>삭제</button>
        </>}
      </div>
    </article>)}
  </section>;
}
