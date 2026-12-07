import { useEffect, useState } from "react";
import { useAuth } from "../auth/useAuth";
import { RECORDS_CHANGED } from "../measurementApi";

type RecordSource = "ocr" | "manual";

type Diagnosis = {
  id: number;
  source: RecordSource;
  name: string;
  code: string | null;
  recorded_on: string;
  resolved_on: string | null;
  status: "active" | "resolved" | "prior";
};

type Medication = {
  id: number;
  source: RecordSource;
  name: string;
  dose: string | null;
  frequency: string | null;
  started_on: string;
  ends_on: string | null;
  confirmed_on: string | null;
  status: "active" | "expired" | "finished" | "scheduled" | "unknown";
};

type HealthRecords = { diagnoses: Diagnosis[]; medications: Medication[] };

const API = "/api/profile/health";
const MEDICATION_STATUS: Record<Medication["status"], string> = {
  active: "복용 중",
  expired: "복용 기간 지남",
  finished: "복용 종료",
  scheduled: "복용 예정",
  unknown: "복용 기간 미확인",
};

export default function ProfileHealthRecords() {
  const { token } = useAuth();
  const [records, setRecords] = useState<HealthRecords | null>(null);
  const [loadError, setLoadError] = useState(false);
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState<{ text: string; isError?: boolean } | null>(null);

  const [diagName, setDiagName] = useState("");
  const [medName, setMedName] = useState("");
  const [medDose, setMedDose] = useState("");

  const loadRecords = async () => {
    if (!token) return;
    try {
      const res = await fetch(API, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!res.ok) throw new Error();
      const data: HealthRecords = await res.json();
      setRecords(data);
      setLoadError(false);
    } catch {
      setLoadError(true);
    }
  };

  useEffect(() => {
    void loadRecords();
  }, [token]);

  const notifyChanged = () => {
    window.dispatchEvent(new Event(RECORDS_CHANGED));
  };

  const handleAddDiagnosis = async () => {
    if (!token || !diagName.trim() || saving) return;
    setSaving(true);
    setFeedback(null);
    try {
      const res = await fetch(`${API}/diagnoses`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
        body: JSON.stringify({ name: diagName.trim() }),
      });
      if (!res.ok) throw new Error();
      setDiagName("");
      await loadRecords();
      setFeedback({ text: "기저질환을 등록했어요." });
    } catch {
      setFeedback({ text: "질환 저장에 실패했어요.", isError: true });
    } finally {
      setSaving(false);
    }
  };

  const handleAddMedication = async () => {
    if (!token || !medName.trim() || saving) return;
    setSaving(true);
    setFeedback(null);
    try {
      const res = await fetch(`${API}/medications`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
        body: JSON.stringify({
          name: medName.trim(),
          dose: medDose.trim() || null,
        }),
      });
      if (!res.ok) throw new Error();
      setMedName("");
      setMedDose("");
      await loadRecords();
      notifyChanged();
      setFeedback({ text: "복용 약물을 등록했어요. 신장·맞춤 식단에도 자동 연동됩니다." });
    } catch {
      setFeedback({ text: "약물 저장에 실패했어요.", isError: true });
    } finally {
      setSaving(false);
    }
  };

  const handleComplete = async (collection: "diagnoses" | "medications", record: Diagnosis | Medication) => {
    if (!token || saving) return;
    setSaving(true);
    setFeedback(null);
    try {
      const res = await fetch(`${API}/${collection}/${record.id}/completion?source=${record.source}`, {
        method: "PUT",
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!res.ok) throw new Error();
      await loadRecords();
      if (collection === "medications") notifyChanged();
      setFeedback({ text: collection === "diagnoses" ? "완치로 기록했어요." : "복용 종료로 기록했어요." });
    } catch {
      setFeedback({ text: "상태 변경에 실패했어요.", isError: true });
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (collection: "diagnoses" | "medications", id: number) => {
    if (!token || saving) return;
    setSaving(true);
    setFeedback(null);
    try {
      const res = await fetch(`${API}/${collection}/${id}?source=manual`, {
        method: "DELETE",
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!res.ok) throw new Error();
      await loadRecords();
      if (collection === "medications") notifyChanged();
    } catch {
      setFeedback({ text: "삭제하지 못했어요.", isError: true });
    } finally {
      setSaving(false);
    }
  };

  const activeDiagnoses = records?.diagnoses.filter((d) => d.status === "active") ?? [];
  const currentMeds = records?.medications.filter((m) => m.status !== "finished") ?? [];
  const pastDiagnoses = records?.diagnoses.filter((d) => d.status !== "active") ?? [];
  const pastMeds = records?.medications.filter((m) => m.status === "finished") ?? [];

  return (
    <section
      aria-labelledby="profile-health-title"
      style={{
        background: "#fff",
        border: "1px solid #e2e8f0",
        borderRadius: "16px",
        padding: "16px",
        marginTop: "14px",
        marginBottom: "14px",
      }}
    >
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "8px", marginBottom: "4px" }}>
        <h2 id="profile-health-title" style={{ margin: 0, fontSize: "16px", fontWeight: 800, color: "#0f172a" }}>
          질환·약물 정보
        </h2>
        <a href="/diet" style={{ fontSize: "12px", fontWeight: 700, color: "#0f766e", textDecoration: "none" }}>
          신장·병용 검사 →
        </a>
      </div>
      <p style={{ margin: "0 0 12px", fontSize: "12px", color: "#64748b" }}>
        등록한 복용 약물은 신장·맞춤 식단 분석과 약물 주의 검사에 자동 연동됩니다.
      </p>

      {loadError && (
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "8px", padding: "10px 12px", background: "#fef2f2", border: "1px solid #fecaca", borderRadius: "10px", marginBottom: "12px" }}>
          <span style={{ fontSize: "12.5px", color: "#b91c1c", fontWeight: 600 }}>건강 정보를 불러오지 못했어요.</span>
          <button
            type="button"
            onClick={() => void loadRecords()}
            style={{ padding: "5px 10px", borderRadius: "8px", border: "1px solid #cbd5e1", background: "#fff", fontSize: "12px", fontWeight: 700, cursor: "pointer" }}
          >
            다시 불러오기
          </button>
        </div>
      )}

      {/* 1. 기저질환·진단 */}
      <div style={{ marginBottom: "14px" }}>
        <div style={{ fontSize: "13px", fontWeight: 800, color: "#1e293b", marginBottom: "6px" }}>
          기저질환·진단 ({activeDiagnoses.length}건)
        </div>
        <div style={{ display: "flex", gap: "6px", marginBottom: "8px" }}>
          <input
            type="text"
            value={diagName}
            onChange={(e) => setDiagName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") void handleAddDiagnosis();
            }}
            placeholder="예: 제2형 당뇨병, 고혈압"
            style={{ flex: 1, minWidth: 0, padding: "8px 10px", borderRadius: "9px", border: "1px solid #cbd5e1", fontSize: "13px" }}
          />
          <button
            type="button"
            onClick={() => void handleAddDiagnosis()}
            disabled={saving || !diagName.trim()}
            style={{ padding: "8px 12px", borderRadius: "9px", border: "none", background: "#0f766e", color: "#fff", fontSize: "12.5px", fontWeight: 700, cursor: "pointer", whiteSpace: "nowrap" }}
          >
            + 추가
          </button>
        </div>
        {activeDiagnoses.length === 0 ? (
          <div style={{ fontSize: "12px", color: "#94a3b8", padding: "6px 2px" }}>등록된 기저질환이 없어요.</div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: "6px" }}>
            {activeDiagnoses.map((d) => (
              <div key={`${d.source}-${d.id}`} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "8px", padding: "8px 10px", background: "#f8fafc", border: "1px solid #e2e8f0", borderRadius: "10px" }}>
                <div>
                  <div style={{ fontSize: "13px", fontWeight: 700, color: "#0f172a" }}>{d.name}</div>
                  <div style={{ fontSize: "11px", color: "#64748b" }}>{d.source === "ocr" ? "의료문서" : "직접 입력"} · {d.recorded_on}</div>
                </div>
                <div style={{ display: "flex", gap: "5px" }}>
                  <button
                    type="button"
                    onClick={() => void handleComplete("diagnoses", d)}
                    style={{ padding: "4px 8px", borderRadius: "7px", border: "1px solid #cbd5e1", background: "#fff", fontSize: "11.5px", fontWeight: 700, color: "#334155", cursor: "pointer" }}
                  >
                    완치
                  </button>
                  {d.source === "manual" && <button
                    type="button"
                    onClick={() => void handleDelete("diagnoses", d.id)}
                    style={{ padding: "4px 8px", borderRadius: "7px", border: "1px solid #fecaca", background: "#fff", fontSize: "11.5px", fontWeight: 700, color: "#dc2626", cursor: "pointer" }}
                  >
                    삭제
                  </button>}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* 2. 복용 중인 약물 */}
      <div style={{ paddingTop: "12px", borderTop: "1px solid #f1f5f9" }}>
        <div style={{ fontSize: "13px", fontWeight: 800, color: "#1e293b", marginBottom: "6px" }}>
          약물 기록 ({currentMeds.length}건)
        </div>
        <div style={{ display: "flex", flexDirection: "column", gap: "6px", marginBottom: "8px" }}>
          <div style={{ display: "flex", gap: "6px" }}>
            <input
              type="text"
              value={medName}
              onChange={(e) => setMedName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") void handleAddMedication();
              }}
              placeholder="약물명 (예: 메트포르민, 텔미사르탄)"
              style={{ flex: 1, minWidth: 0, padding: "8px 10px", borderRadius: "9px", border: "1px solid #cbd5e1", fontSize: "13px" }}
            />
            <button
              type="button"
              onClick={() => void handleAddMedication()}
              disabled={saving || !medName.trim()}
              style={{ padding: "8px 12px", borderRadius: "9px", border: "none", background: "#0f766e", color: "#fff", fontSize: "12.5px", fontWeight: 700, cursor: "pointer", whiteSpace: "nowrap" }}
            >
              + 추가
            </button>
          </div>
          <input
            type="text"
            value={medDose}
            onChange={(e) => setMedDose(e.target.value)}
            placeholder="용량·복용법 (선택, 예: 500mg 아침·저녁)"
            style={{ width: "100%", boxSizing: "border-box", padding: "7px 10px", borderRadius: "9px", border: "1px solid #e2e8f0", fontSize: "12px", background: "#f8fafc" }}
          />
        </div>
        {currentMeds.length === 0 ? (
          <div style={{ fontSize: "12px", color: "#94a3b8", padding: "6px 2px" }}>등록된 복용 약물이 없어요.</div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: "6px" }}>
            {currentMeds.map((m) => (
              <div key={`${m.source}-${m.id}`} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "8px", padding: "8px 10px", background: "#f0fdfa", border: "1px solid #ccfbf1", borderRadius: "10px" }}>
                <div>
                  <div style={{ fontSize: "13px", fontWeight: 700, color: "#0f172a" }}>{m.name}</div>
                  <div style={{ fontSize: "11px", color: "#475569" }}>
                    {m.dose ? `${m.dose} · ` : ""}시작 {m.started_on}
                  </div>
                  <div style={{ fontSize: "11px", color: "#475569" }}>
                    {m.source === "ocr" ? "의료문서" : "직접 입력"} · {MEDICATION_STATUS[m.status]}
                  </div>
                </div>
                <div style={{ display: "flex", gap: "5px" }}>
                  {(m.source === "manual" || m.status === "expired") && <button
                    type="button"
                    onClick={() => void handleComplete("medications", m)}
                    style={{ padding: "4px 8px", borderRadius: "7px", border: "1px solid #cbd5e1", background: "#fff", fontSize: "11.5px", fontWeight: 700, color: "#334155", cursor: "pointer" }}
                  >
                    종료
                  </button>}
                  {m.source === "manual" && <button
                    type="button"
                    onClick={() => void handleDelete("medications", m.id)}
                    style={{ padding: "4px 8px", borderRadius: "7px", border: "1px solid #fecaca", background: "#fff", fontSize: "11.5px", fontWeight: 700, color: "#dc2626", cursor: "pointer" }}
                  >
                    삭제
                  </button>}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* 3. 이전 기록 (접이식) */}
      {(pastDiagnoses.length > 0 || pastMeds.length > 0) && (
        <details style={{ marginTop: "12px", paddingTop: "10px", borderTop: "1px solid #f1f5f9", fontSize: "12px", color: "#64748b" }}>
          <summary style={{ cursor: "pointer", fontWeight: 700 }}>
            이전 기록 ({pastDiagnoses.length + pastMeds.length}건)
          </summary>
          <div style={{ display: "flex", flexDirection: "column", gap: "4px", marginTop: "6px" }}>
            {pastDiagnoses.map((d) => (
              <div key={`pd-${d.source}-${d.id}`}>[{d.status === "resolved" ? "완치" : "이전 진단"}] {d.name} ({d.resolved_on ?? d.recorded_on})</div>
            ))}
            {pastMeds.map((m) => (
              <div key={`pm-${m.source}-${m.id}`}>[종료] {m.name} ({m.confirmed_on ?? m.started_on})</div>
            ))}
          </div>
        </details>
      )}

      {feedback && (
        <p style={{ margin: "10px 0 0", fontSize: "12px", fontWeight: 700, color: feedback.isError ? "#dc2626" : "#0f766e" }}>
          {feedback.text}
        </p>
      )}
    </section>
  );
}
