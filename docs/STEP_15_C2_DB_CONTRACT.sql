BEGIN READ ONLY;
SELECT current_setting('server_version');
SELECT table_name, ordinal_position, column_name, data_type, is_nullable, column_default, is_identity
FROM information_schema.columns
WHERE table_schema = 'public' AND table_name IN
('member', 'auth_refresh_session', 'cgm_reading', 'cgm_reading_old', 'glucose_reading_manual',
 'blood_pressure_reading_manual', 'measurement_tool_receipt', 'stress_checkin', 'condition_checkin',
 'encounter', 'disease', 'diagnosis', 'drug', 'prescription', 'vital_sign', 'lab_result', 'ocr_review_submission')
ORDER BY table_name, ordinal_position;
SELECT c.relname, r.rolname AS owner, k.conname, pg_catalog.pg_get_constraintdef(k.oid) AS definition
FROM pg_catalog.pg_constraint AS k
JOIN pg_catalog.pg_class AS c ON c.oid = k.conrelid
JOIN pg_catalog.pg_namespace AS n ON n.oid = c.relnamespace
JOIN pg_catalog.pg_roles AS r ON r.oid = c.relowner
WHERE n.nspname = 'public' AND c.relname IN
('member', 'auth_refresh_session', 'cgm_reading', 'cgm_reading_old', 'glucose_reading_manual',
 'blood_pressure_reading_manual', 'measurement_tool_receipt', 'stress_checkin', 'condition_checkin',
 'encounter', 'disease', 'diagnosis', 'drug', 'prescription', 'vital_sign', 'lab_result', 'ocr_review_submission')
ORDER BY c.relname, k.conname;
SELECT to_regclass('public.member_account_pseudo_code_seq') AS member_sequence,
       to_regclass('public.cgm_reading_old') AS legacy_cgm,
       to_regclass('public.cgm_reading') AS current_cgm;
ROLLBACK;
