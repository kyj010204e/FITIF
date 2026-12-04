import { useEffect, useRef, useState } from "react";
import { useAuth } from "../auth/useAuth";
import "./ProfileHealthRecords.css";

type Diagnosis = {
  id: number;
  name: string;
  code: string | null;
  recorded_on: string;
  resolved_on: string | null;
  status: "active" | "resolved" | "prior";
};

type Medication = {
  id: number;
  name: string;
  dose: string | null;
  frequency: string | null;
  started_on: string;
  ends_on: string | null;
  confirmed_on: string | null;
  status: "active" | "expired" | "finished" | "scheduled" | "unknown";
};

type HealthRecords = { diagnoses: Diagnosis[]; medications: Medication[] };
type Completion = { collection: "diagnoses" | "medications"; id: number; name: string };
const api = "/api/profile/health";

const medicationLabels = {
  active: "처방 기간 중",
  expired: "기간 지남",
  finished: "복용 종료",
  scheduled: "복용 예정",
  unknown: "복용 기간 미확인",
};

export default function ProfileHealthRecords() {
  const { token } = useAuth();
  const [records, setRecords] = useState<HealthRecords>();
  const [loadError, setLoadError] = useState(false);
  const [revision, setRevision] = useState(0);
  const [pending, setPending] = useState<Completion>();
  const [saving, setSaving] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const [feedback, setFeedback] = useState<{ message: string; error?: boolean }>();

  useEffect(() => {
    if (!token) return;
    const controller = new AbortController();

    async function load() {
      try {
        const response = await fetch(api, {
          headers: { Authorization: `Bearer ${token}` },
          signal: controller.signal,
        });
        if (!response.ok) throw new Error();
        const data: HealthRecords = await response.json();
        if (controller.signal.aborted) return;
        setRecords(data);
        setLoadError(false);
      } catch {
        if (!controller.signal.aborted) setLoadError(true);
      }
    }

    void load();
    return () => controller.abort();
  }, [revision, token]);

  useEffect(() => {
    if (pending && dialog.current && !dialog.current.open) {
      dialog.current.showModal();
    }
  }, [pending]);

  function selectCompletion(completion: Completion) {
    setFeedback(undefined);
    setPending(completion);
  }

  function retry() {
    setLoadError(false);
    setRevision((value) => value + 1);
  }

  async function complete() {
    if (!pending || !token || saving) return;
    setSaving(true);
    setFeedback(undefined);
    try {
      const response = await fetch(`${api}/${pending.collection}/${pending.id}/completion`, {
        method: "PUT",
        headers: { Authorization: `Bearer ${token}` },
      });
      if (response.status === 404 || response.status === 409) {
        setPending(undefined);
        retry();
        setFeedback({ error: true, message: "기록 상태가 바뀌었어요. 목록을 다시 확인해 주세요." });
        return;
      }
      if (!response.ok) throw new Error();
      setPending(undefined);
      // 서버에서 기록한 종료일과 상태를 조회한다.
      retry();
      setFeedback({ message: "저장했어요. 이전 기록에서 확인할 수 있어요." });
    } catch {
      setFeedback({ error: true, message: "상태를 저장하지 못했어요. 다시 시도해 주세요." });
    } finally {
      setSaving(false);
    }
  }

  const currentDiagnoses = records?.diagnoses.filter((item) => item.status === "active") ?? [];
  const pastDiagnoses = records?.diagnoses.filter((item) => item.status !== "active") ?? [];
  const currentMedications = records?.medications.filter((item) => item.status === "active") ?? [];
  const expiredMedications = records?.medications.filter((item) => item.status === "expired") ?? [];
  const otherMedications = records?.medications.filter((item) => item.status === "scheduled" || item.status === "unknown") ?? [];
  const pastMedications = records?.medications.filter((item) => item.status === "finished") ?? [];

  return (
    <section className="profile-health" aria-labelledby="profile-health-title">
      <h2 id="profile-health-title">질환·약물 정보</h2>
      {loadError && (
        <div className="profile-health__message" role="alert">
          건강 정보를 불러오지 못했어요.
          <button type="button" onClick={retry}>다시 불러오기</button>
        </div>
      )}
      {!records && !loadError && <p role="status">건강 정보를 불러오는 중이에요.</p>}
      {records && (
        <>
          <details className="profile-health__group" open>
            <summary>기저질환·진단 <span>{currentDiagnoses.length}건</span></summary>
            {currentDiagnoses.length ? (
              <DiagnosisList items={currentDiagnoses} onComplete={(item) => selectCompletion({ collection: "diagnoses", id: item.id, name: item.name })} />
            ) : <p className="profile-health__empty">현재 표시할 진단 기록이 없어요.</p>}
          </details>
          <details className="profile-health__group" open>
            <summary>복용 약물 <span>{currentMedications.length}건</span></summary>
            <p className="profile-health__note">진료일과 처방 일수로 계산한 기간이에요.</p>
            {currentMedications.length ? <MedicationList items={currentMedications} /> :
              <p className="profile-health__empty">현재 처방 기간에 해당하는 약물이 없어요.</p>}
            {expiredMedications.length > 0 && (
              <>
                <h3>기간이 지난 약물</h3>
                <MedicationList items={expiredMedications} onComplete={(item) => selectCompletion({ collection: "medications", id: item.id, name: item.name })} />
              </>
            )}
            {otherMedications.length > 0 && (
              <>
                <h3>예정·기간 미확인</h3>
                <MedicationList items={otherMedications} />
              </>
            )}
          </details>
          <details className="profile-health__group">
            <summary>이전 기록 <span>{pastDiagnoses.length + pastMedications.length}건</span></summary>
            {pastDiagnoses.length > 0 && <><h3>진단</h3><DiagnosisList items={pastDiagnoses} /></>}
            {pastMedications.length > 0 && <><h3>약물</h3><MedicationList items={pastMedications} /></>}
            {!pastDiagnoses.length && !pastMedications.length &&
              <p className="profile-health__empty">이전 기록이 없어요.</p>}
          </details>
        </>
      )}
      {feedback && !pending && <p role={feedback.error ? "alert" : "status"} className={feedback.error ? "profile-health__error" : undefined}>{feedback.message}</p>}
      {pending && (
        <dialog
          ref={dialog}
          className="profile-health__confirmation"
          aria-label="상태 변경 확인"
          onCancel={(event) => {
            event.preventDefault();
            if (!saving) setPending(undefined);
          }}
        >
          <p><strong>{pending.name}</strong></p>
          <p>{pending.collection === "diagnoses" ? "완치로 기록할까요?" : "복용 종료로 기록할까요?"} 이전 기록에서 다시 볼 수 있어요.</p>
          <div>
            <button type="button" onClick={() => setPending(undefined)} disabled={saving}>취소</button>
            <button type="button" onClick={() => void complete()} disabled={saving}>{saving ? "저장 중…" : "확인"}</button>
          </div>
          {feedback?.error && <p role="alert" className="profile-health__error">{feedback.message}</p>}
        </dialog>
      )}
    </section>
  );
}

function DiagnosisList({ items, onComplete }: { items: Diagnosis[]; onComplete?: (item: Diagnosis) => void }) {
  return (
    <ul>
      {items.map((item) => (
        <li key={item.id}>
          <strong>{item.name}</strong>
          <span>진단 {item.recorded_on}{item.code ? ` · ${item.code}` : ""}</span>
          {item.resolved_on && <span>완치로 기록 {item.resolved_on}</span>}
          {onComplete && <button type="button" onClick={() => onComplete(item)}>완치로 기록</button>}
        </li>
      ))}
    </ul>
  );
}

function MedicationList({ items, onComplete }: { items: Medication[]; onComplete?: (item: Medication) => void }) {
  return (
    <ul>
      {items.map((item) => (
        <li key={item.id}>
          <strong>{item.name}</strong>
          <span>{medicationLabels[item.status]} · {item.started_on}{item.ends_on ? ` ~ ${item.ends_on}` : ""}</span>
          {(item.dose || item.frequency) && <span>{[item.dose, item.frequency].filter(Boolean).join(" · ")}</span>}
          {item.confirmed_on && <span>종료 확인 {item.confirmed_on}</span>}
          {onComplete && <button type="button" onClick={() => onComplete(item)}>복용 종료</button>}
        </li>
      ))}
    </ul>
  );
}
