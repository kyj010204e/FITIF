-- 적용 전 필수 확인사항
-- 1. 운영 public.member의 identity 기본키, pseudo_code VARCHAR(20) NOT NULL UNIQUE,
--    기존 외래 키와 기본값을 확인한다. 인증 컬럼, 동명 객체, 또는 별도 가명 코드
--    기본값이 이미 있다면 운영 스키마와 대조하여 이 파일을 검토한 뒤 적용한다.
-- 2. A와 숫자 19자리 조합을 이 시퀀스 전용으로 예약한다. 적재 작업과 수동
--    INSERT가 이 형식의 값을 직접 쓰거나 시퀀스를 재설정하지 않는지 확인한다.
-- 3. 적용 역할의 테이블 소유권과 스키마 CREATE 권한, 새 시퀀스의 소유자를
--    확인한다. 가입용 역할이 시퀀스 소유자가 아니라면 실제 역할 이름으로
--    GRANT USAGE ON SEQUENCE public.member_account_pseudo_code_seq TO 역할;
--    을 적용하고, 가입 INSERT 및 RETURNING에 필요한 컬럼 권한을 확인한다.
-- 4. 잠금 대기와 제약 검사·고유 인덱스 구축에 필요한 시간을 합성 환경에서
--    측정한다. 적용 도구는 첫 SQL 오류에서 중단하고 트랜잭션을 롤백해야 한다.
-- 5. 회원가입 코드가 password_hash에 Argon2id 해시만 전달하는지 확인한다.
--    해시 접두사 CHECK는 형식 검사이며, 안전한 해시 생성은 애플리케이션 책임이다.

BEGIN;

SET LOCAL lock_timeout = '5s';

-- 충돌 검사부터 기본값 설정까지 동시 쓰기를 차단한다.
LOCK TABLE public.member IN ACCESS EXCLUSIVE MODE;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM pg_catalog.pg_attribute
        WHERE attrelid = 'public.member'::regclass
          AND attnum > 0
          AND NOT attisdropped
          AND attname IN ('login_id', 'password_hash', 'name')
    ) THEN
        RAISE EXCEPTION 'public.member에 인증 대상 컬럼이 이미 있습니다';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM pg_catalog.pg_attribute
        WHERE attrelid = 'public.member'::regclass
          AND attname = 'pseudo_code'
          AND NOT attisdropped
          AND atthasdef
    ) THEN
        RAISE EXCEPTION 'public.member.pseudo_code에 기본값이 이미 있습니다';
    END IF;

    IF EXISTS (
        SELECT 1
        FROM public.member
        WHERE pseudo_code COLLATE "C" ~ '^A[0-9]{19}$'
    ) THEN
        RAISE EXCEPTION '기존 가명 코드가 신규 발급 형식과 충돌합니다';
    END IF;
END;
$$;

-- 1부터 bigint 양수 최댓값까지 발급한다. 한도에 도달하면 재사용 없이
-- 오류가 발생한다. 번호 누락이 가능하며 가명 코드는 인증 수단이 아니다.
CREATE SEQUENCE public.member_account_pseudo_code_seq
    AS bigint
    MINVALUE 1
    MAXVALUE 9223372036854775807
    START WITH 1
    NO CYCLE;

-- 기존 행의 인증 컬럼은 NULL이다. 기존 환자 기록을 계정에 연결하지 않는다.
ALTER TABLE public.member
    ADD COLUMN login_id varchar(20),
    ADD COLUMN password_hash text,
    ADD COLUMN name varchar(50),
    ADD CONSTRAINT member_login_id_uk UNIQUE (login_id),
    ADD CONSTRAINT member_login_id_format_ck CHECK (
        login_id IS NULL OR login_id COLLATE "C" ~ '^[a-z0-9]{4,20}$'
    ),
    ADD CONSTRAINT member_auth_fields_ck CHECK (
        (login_id IS NULL AND password_hash IS NULL AND name IS NULL)
        OR
        (
            login_id IS NOT NULL
            AND password_hash IS NOT NULL
            AND password_hash LIKE '$argon2id$%'
            AND name IS NOT NULL
            AND btrim(name) <> ''
        )
    );

-- SET DEFAULT는 기존 가명 코드를 변경하지 않으며 컬럼을 생략한 신규 삽입에 적용된다.
ALTER TABLE public.member
    ALTER COLUMN pseudo_code SET DEFAULT (
        'A' || lpad(
            nextval('public.member_account_pseudo_code_seq'::regclass)::text,
            19,
            '0'
        )
    );

COMMIT;
