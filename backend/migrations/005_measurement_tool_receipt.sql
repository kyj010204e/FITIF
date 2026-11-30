BEGIN;

CREATE TABLE IF NOT EXISTS public.measurement_tool_receipt (
    member_id integer NOT NULL REFERENCES public.member(member_id),
    confirmation_id uuid NOT NULL,
    reading_id bigint,
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (member_id, confirmation_id)
);

COMMIT;
