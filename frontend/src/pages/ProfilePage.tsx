import { useState } from "react";

import { useAuth } from "../auth/useAuth";

export default function ProfilePage() {
  const { member, logout } = useAuth();
  const [error, setError] = useState("");
  return (
    <section className="care-page">
      <h1>내 정보</h1>
      <p>{member?.name ?? member?.login_id}</p>
      <button type="button" onClick={() => { setError(""); void logout().catch(reason => setError(reason.message)); }}>로그아웃</button>
      {error && <p role="alert">{error}</p>}
    </section>
  );
}
