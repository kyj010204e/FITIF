BEGIN;

-- 확인된 팀 DB 스키마와 일치할 때만 요청 중복 방지 테이블을 생성한다.
DO $$
DECLARE
    missing text;
BEGIN
    SELECT string_agg(expected.table_name || '.' || expected.column_name, ', ' ORDER BY expected.table_name, expected.column_name)
    INTO missing
    FROM (VALUES
        ('member', 'member_id'),
        ('encounter', 'encounter_id'), ('encounter', 'member_id'), ('encounter', 'visit_date'), ('encounter', 'source_type'),
        ('disease', 'disease_id'), ('disease', 'icd_code'), ('disease', 'disease_name'), ('disease', 'disease_name_ko'),
        ('drug', 'drug_id'), ('drug', 'edi_code'), ('drug', 'drug_name'),
        ('diagnosis', 'encounter_id'), ('diagnosis', 'disease_id'), ('diagnosis', 'diagnosed_date'),
        ('prescription', 'encounter_id'), ('prescription', 'drug_id'), ('prescription', 'dose'),
        ('prescription', 'frequency'), ('prescription', 'duration_days'),
        ('vital_sign', 'member_id'), ('vital_sign', 'encounter_id'), ('vital_sign', 'measured_at'),
        ('vital_sign', 'bp_systolic'), ('vital_sign', 'bp_diastolic'), ('vital_sign', 'source'),
        ('lab_result', 'member_id'), ('lab_result', 'encounter_id'), ('lab_result', 'test_code'),
        ('lab_result', 'test_value'), ('lab_result', 'unit'), ('lab_result', 'collected_at'),
        ('lab_result', 'available_at'), ('lab_result', 'source')
    ) AS expected(table_name, column_name)
    WHERE NOT EXISTS (
        SELECT 1 FROM information_schema.columns c
        WHERE c.table_schema = 'public'
          AND c.table_name = expected.table_name AND c.column_name = expected.column_name
    );
    IF missing IS NOT NULL THEN
        RAISE EXCEPTION 'OCR review schema mismatch: %', missing;
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS public.ocr_review_submission (
    member_id integer NOT NULL REFERENCES public.member(member_id),
    review_id uuid NOT NULL,
    encounter_id integer REFERENCES public.encounter(encounter_id) ON DELETE CASCADE,
    payload_hash char(64) NOT NULL,
    PRIMARY KEY (member_id, review_id)
);

COMMIT;
