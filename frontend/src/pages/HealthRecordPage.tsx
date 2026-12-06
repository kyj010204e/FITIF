import { Link } from "react-router";

export default function HealthRecordPage() {
  return (
    <section className="care-page">
      <h1>내 건강기록</h1>
      <nav className="care-actions" aria-label="측정 기록 관리">
        <Link className="primary-button" to="/glucose">혈당 기록</Link>
        <Link className="primary-button" to="/blood-pressure">혈압 기록</Link>
      </nav>
    </section>
  );
}