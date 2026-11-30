#!/usr/bin/env bash
# Starts a new socket-only PostgreSQL cluster. Requires initdb, pg_ctl and psql.
set -euo pipefail
root="$(cd "$(dirname "$0")/../.." && pwd)"
for binary in initdb pg_ctl psql; do
  command -v "$binary" >/dev/null || { printf '%s is required\n' "$binary" >&2; exit 2; }
done
scratch="$(mktemp -d /tmp/fitif-measurements.XXXXXXXX)"
cleanup() {
  pg_ctl -D "$scratch/data" -m immediate -w stop >/dev/null 2>&1 || true
  rm -r -- "$scratch"
}
trap cleanup EXIT
mkdir "$scratch/socket"
initdb -D "$scratch/data" --auth-local=trust --auth-host=reject >/dev/null
pg_ctl -D "$scratch/data" -l "$scratch/postgres.log" \
  -o "-c listen_addresses='' -c unix_socket_directories='$scratch/socket'" -w start >/dev/null
export PGHOST="$scratch/socket" PGPORT=5432 PGDATABASE=postgres PGUSER="$(id -un)"
unset PGSERVICE PGSERVICEFILE PGHOSTADDR PGOPTIONS
psql_test() { psql -X --no-password --set=ON_ERROR_STOP=1 "$@"; }
psql_test -q -c 'CREATE TABLE public.member (member_id integer PRIMARY KEY); INSERT INTO public.member VALUES (101), (102);'
psql_test -q -f "$root/backend/migrations/004_manual_measurements.sql" \
  -f "$root/backend/migrations/005_measurement_tool_receipt.sql"
psql_test -q <<'SQL'
CREATE FUNCTION public.confirm_fixture(owner integer, key uuid, upper_value integer)
RETURNS void LANGUAGE plpgsql AS $$
DECLARE new_id bigint;
BEGIN
    INSERT INTO public.measurement_tool_receipt (member_id, confirmation_id)
    VALUES (owner, key) ON CONFLICT (member_id, confirmation_id) DO NOTHING;
    IF NOT FOUND THEN
        RETURN;
    END IF;
    PERFORM pg_sleep(0.25);
    INSERT INTO public.blood_pressure_reading_manual
        (member_id, systolic_mm_hg, diastolic_mm_hg, measured_at)
    VALUES (owner, upper_value, 80, '2025-01-01T00:00:00Z')
    RETURNING reading_id INTO new_id;
    UPDATE public.measurement_tool_receipt SET reading_id = new_id
    WHERE member_id = owner AND confirmation_id = key;
END $$;
SQL
key="00000000-0000-0000-0000-000000000001"
rollback_key="00000000-0000-0000-0000-000000000002"
psql_test -q -c "SELECT public.confirm_fixture(101, '$key', 120);" >"$scratch/first.log" &
first=$!
psql_test -q -c "SELECT public.confirm_fixture(101, '$key', 120);" >"$scratch/duplicate.log" &
second=$!
wait "$first"
wait "$second"
if psql_test -q -c "SELECT public.confirm_fixture(101, '$rollback_key', 70);" \
  >"$scratch/rollback.log" 2>&1; then
  printf 'Expected a blood pressure constraint violation\n' >&2
  exit 1
fi
test "$(psql_test -Atc "SELECT count(*) FROM public.measurement_tool_receipt WHERE confirmation_id = '$rollback_key';")" = 0
test "$(psql_test -Atc 'SELECT count(*) FROM public.blood_pressure_reading_manual WHERE member_id = 101;')" = 1
test "$(psql_test -Atc 'SELECT count(*) FROM public.blood_pressure_reading_manual WHERE member_id = 102;')" = 0
test "$(psql_test -Atc 'SELECT count(*) FROM public.measurement_tool_receipt WHERE reading_id IS NOT NULL;')" = 1
printf 'Isolated migrations, concurrent duplicate prevention and rollback passed\n'
