type Props =
  | { status: "loading" | "empty" | "unavailable" }
  | { status: "error"; retry: () => void; label: string };

export default function HealthSummaryStatus(props: Props) {
  const messages = {
    loading: "불러오는 중",
    empty: "기록 없음",
    unavailable: "연동 전",
    error: "조회 실패",
  };

  return (
    <div className="home-card-feedback">
      <span className="home-card-status" role="status">{messages[props.status]}</span>
      {props.status === "error" && (
        <button
          className="home-card-retry"
          type="button"
          aria-label={`${props.label} 다시 조회`}
          onClick={props.retry}
        >
          다시 조회
        </button>
      )}
    </div>
  );
}
