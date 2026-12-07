-- 진단·처방 원본은 그대로 보관하고, 사용자가 표시한 종료일만 별도로 기록한다.
CREATE TABLE IF NOT EXISTS public.profile_diagnosis_resolution (
    diagnosis_id BIGINT PRIMARY KEY REFERENCES public.diagnosis(diagnosis_id),
    resolved_on DATE NOT NULL DEFAULT ((CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Seoul')::date)
);

CREATE TABLE IF NOT EXISTS public.profile_medication_completion (
    prescription_id BIGINT PRIMARY KEY REFERENCES public.prescription(prescription_id),
    confirmed_on DATE NOT NULL DEFAULT ((CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Seoul')::date)
);
