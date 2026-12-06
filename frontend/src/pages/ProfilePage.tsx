import { useEffect, useState } from "react";
import { ChevronRight, ClipboardList, FilePlus2, LogOut, UserRound } from "lucide-react";
import { Link } from "react-router";
import { useAuth } from "../auth/useAuth";
import MeasurementSummary, { type Summary } from "../components/MeasurementSummary";
import { errorMessage, patientRequest, RECORDS_CHANGED } from "../measurementApi";
import ProfileHealthRecords from "./ProfileHealthRecords";
import SupplementProfileCard from "../components/SupplementProfileCard";
import "./ProfilePage.css";

export default function ProfilePage() {
  const { member, token, logout } = useAuth();
  const [isLoggingOut, setIsLoggingOut] = useState(false);
  const [logoutError, setLogoutError] = useState("");
  const [summary, setSummary] = useState<Summary | null>(null);
  const [summaryError, setSummaryError] = useState("");
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    const refresh = () => setRevision((n) => n + 1);
    window.addEventListener(RECORDS_CHANGED, refresh);
    return () => window.removeEventListener(RECORDS_CHANGED, refresh);
  }, []);

  useEffect(() => {
    if (!token) return;
    const controller = new AbortController();
    patientRequest<Summary>(token, "/api/patient/measurements/summary", { signal: controller.signal })
      .then((result) => {
        if (!controller.signal.aborted) {
          setSummary(result);
          setSummaryError("");
        }
      })
      .catch((reason) => {
        if (!controller.signal.aborted) {
          setSummaryError(errorMessage(reason));
        }
      });
    return () => controller.abort();
  }, [token, revision]);

  async function handleLogout() {
    if (isLoggingOut) return;

    setIsLoggingOut(true);
    setLogoutError("");
    try {
      // 로그아웃 성공 시 기존 보호 라우트가 로그인 화면으로 이동시킨다.
      await logout();
    } catch {
      setLogoutError("로그아웃하지 못했어요. 잠시 후 다시 시도해 주세요.");
      setIsLoggingOut(false);
    }
  }

  return (
    <section className="profile-page" aria-labelledby="profile-title">
      <h1 id="profile-title">내 정보</h1>

      <section className="profile-page__account" aria-label="계정 정보">
        <span className="profile-page__avatar" aria-hidden="true">
          <UserRound size={27} />
        </span>
        {member ? (
          <div className="profile-page__identity">
            <h2>{member.name?.trim() || "FITIF 회원"}</h2>
            <dl>
              <dt>아이디</dt>
              <dd>{member.login_id}</dd>
            </dl>
          </div>
        ) : (
          <p role="status">계정 정보를 확인할 수 없어요.</p>
        )}
      </section>

      {member && <ProfileHealthRecords key={member.member_id} />}

      {member && <SupplementProfileCard />}

      {member && (
        <div className="care-page" style={{ padding: 0, minHeight: "auto", background: "transparent", margin: "16px 0" }}>
          {summaryError ? (
            <>
              <p role="alert">{summaryError}</p>
              <button
                type="button"
                onClick={() => {
                  setSummaryError("");
                  setRevision((n) => n + 1);
                }}
              >
                다시 조회
              </button>
            </>
          ) : summary ? (
            <MeasurementSummary data={summary} />
          ) : (
            <p role="status">측정 통계를 불러오는 중입니다.</p>
          )}
        </div>
      )}

      <nav className="profile-page__shortcuts" aria-labelledby="profile-shortcuts-title">
        <h2 id="profile-shortcuts-title">바로가기</h2>
        <ul>
          <li>
            <Link to="/records">
              <ClipboardList size={22} aria-hidden="true" />
              <span>건강기록</span>
              <ChevronRight size={19} aria-hidden="true" />
            </Link>
          </li>
          <li>
            <Link to="/records/documents">
              <FilePlus2 size={22} aria-hidden="true" />
              <span>의료문서 등록</span>
              <ChevronRight size={19} aria-hidden="true" />
            </Link>
          </li>
        </ul>
      </nav>

      <div className="profile-page__session">
        <button type="button" onClick={() => void handleLogout()} disabled={isLoggingOut}>
          <LogOut size={20} aria-hidden="true" />
          {isLoggingOut ? "로그아웃 중…" : "로그아웃"}
        </button>
        {logoutError && <p role="alert">{logoutError}</p>}
      </div>
    </section>
  );
}