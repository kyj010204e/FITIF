
import { useAuth } from "../auth/useAuth";

export default function ProfilePage() {
  const { member, logout } = useAuth();
  return (
    <section className="care-page">
      <h1>내 정보</h1>
      <p>{member?.name ?? member?.login_id}</p>
      <button type="button" onClick={logout}>로그아웃</button>
    </section>
  );
}
