BEGIN;

CREATE TABLE IF NOT EXISTS public.glucose_reading_manual (
    reading_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    member_id integer NOT NULL REFERENCES public.member(member_id),
    glucose_mg_dl numeric(6,1) NOT NULL CHECK (glucose_mg_dl > 0 AND glucose_mg_dl <= 1000),
    measured_at timestamptz NOT NULL,
    measurement_context text NOT NULL CHECK (measurement_context IN
        ('fasting', 'before_meal', 'after_meal', 'bedtime', 'other', 'unknown')),
    measurement_method text NOT NULL CHECK (measurement_method IN ('fingerstick', 'other', 'unknown')),
    input_method text NOT NULL CHECK (input_method IN ('manual', 'voice')),
    note varchar(500),
    recorded_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS public.blood_pressure_reading_manual (
    reading_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    member_id integer NOT NULL REFERENCES public.member(member_id),
    systolic_mm_hg smallint NOT NULL CHECK (systolic_mm_hg BETWEEN 1 AND 500),
    diastolic_mm_hg smallint NOT NULL CHECK (diastolic_mm_hg >= 1 AND diastolic_mm_hg < systolic_mm_hg),
    measured_at timestamptz NOT NULL,
    note varchar(500),
    recorded_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS member_manual_glucose_history_idx
    ON public.glucose_reading_manual (member_id, measured_at DESC, reading_id DESC);
CREATE INDEX IF NOT EXISTS member_manual_pressure_history_idx
    ON public.blood_pressure_reading_manual (member_id, measured_at DESC, reading_id DESC);

COMMIT;
