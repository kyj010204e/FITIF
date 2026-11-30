
import { Link } from "react-router";
import { useEffect, useState } from "react";
import { useAuth } from "../auth/useAuth";
import MeasurementSummary, {type Summary} from "../components/MeasurementSummary";
import { errorMessage, patientRequest, RECORDS_CHANGED } from "../measurementApi";

export default function HealthRecordPage() {
  const { token } = useAuth();
  const [data, setData] = useState<Summary | null>(null);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    const refresh = () => setRevision(n => n + 1);
    window.addEventListener(RECORDS_CHANGED, refresh);
    return () => window.removeEventListener(RECORDS_CHANGED, refresh);
  }, []);
  useEffect(() => {
    if (!token) return;
    const controller = new AbortController();
    patientRequest<Summary>(token, "/api/patient/measurements/summary", {signal: controller.signal})
      .then(result => { if (!controller.signal.aborted) { setData(result); setError(""); } })
      .catch(reason => { if (!controller.signal.aborted) setError(errorMessage(reason)); });
    return () => controller.abort();
  }, [token, revision]);
  return (
    <section className="care-page">
      <h1>내 건강기록</h1>
      <nav className="care-actions" aria-label="측정 기록 관리">
        <Link className="primary-button" to="/glucose">혈당 기록</Link>
        <Link className="primary-button" to="/blood-pressure">혈압 기록</Link>
      </nav>
      {error ? <><p role="alert">{error}</p><button type="button" onClick={() => { setError(""); setRevision(n => n + 1); }}>다시 조회</button></>
        : data ? <MeasurementSummary data={data} /> : <p role="status">측정 통계를 불러오는 중입니다.</p>}
    </section>
  );
}
