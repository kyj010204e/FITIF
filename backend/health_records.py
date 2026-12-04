"""Patient-owned measurement persistence with fixed table and column names."""

from contextlib import closing, contextmanager
from enum import Enum

import psycopg2
from fastapi import HTTPException

from .database import cgm_relation, get_connection, get_write_connection


class Series(Enum):
    GLUCOSE = ("glucose_reading_manual", ("glucose_mg_dl", "measured_at", "measurement_context",
                                          "measurement_method", "note", "input_method"))
    PRESSURE = ("blood_pressure_reading_manual", ("systolic_mm_hg", "diastolic_mm_hg", "measured_at", "note"))
    CGM = ("cgm_reading_old", ("glucose_mg_dl", "measured_at", "device", "is_interpolated"))

    @property
    def columns(self):
        return ("reading_id", *self.value[1], *(() if self is Series.CGM else ("recorded_at",)))

    @property
    def table(self):
        return cgm_relation() if self is Series.CGM else "public." + self.value[0]


@contextmanager
def record_cursor(*, write=False):
    try:
        connect = get_write_connection if write else get_connection
        with closing(connect()) as conn, conn, conn.cursor() as cursor:
            yield cursor
    except (psycopg2.Error, RuntimeError, ValueError) as exc:
        raise HTTPException(503, "측정 기록을 처리할 수 없습니다.") from exc


def list_records(series, member_id, limit, *, start=None, before=None, include_notes=True):
    columns = tuple(column for column in series.columns if include_notes or column != "note")
    with record_cursor() as cursor:
        cursor.execute(
            f"SELECT {', '.join(columns)} FROM {series.table} WHERE member_id = %s "
            "AND (%s::timestamptz IS NULL OR measured_at >= %s::timestamptz) "
            "AND (%s::timestamptz IS NULL OR measured_at < %s::timestamptz) "
            "ORDER BY measured_at DESC NULLS LAST, reading_id DESC LIMIT %s",
            (member_id, start, start, before, before, limit),
        )
        return [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]


def record_by_id(series, member_id, reading_id, *, updates=None, delete=False):
    columns = ", ".join(series.columns)
    predicate = "WHERE member_id = %s AND reading_id = %s"
    params = (member_id, reading_id)
    if delete:
        statement = f"DELETE FROM {series.table} {predicate} RETURNING {columns}"
    elif updates is not None:
        fields = [name for name in series.value[1] if name in updates]
        assignment = ", ".join(f"{name} = %s" for name in fields)
        statement = f"UPDATE {series.table} SET {assignment} {predicate} RETURNING {columns}"
        params = (*(updates[name] for name in fields), *params)
    else:
        statement = f"SELECT {columns} FROM {series.table} {predicate}"
    with record_cursor(write=delete or updates is not None) as cursor:
        cursor.execute(statement, params)
        row = cursor.fetchone()
        if row is None:
            raise HTTPException(404, "측정 기록을 찾을 수 없습니다.")
        return dict(zip(series.columns, row, strict=True))


def create_record(series, member_id, values):
    with record_cursor(write=True) as cursor:
        return _insert_record(cursor, series, member_id, values)


def _insert_record(cursor, series, member_id, values):
    fields = series.value[1]
    placeholders = ", ".join(["%s"] * (len(fields) + 1))
    cursor.execute(
        f"INSERT INTO {series.table} (member_id, {', '.join(fields)}) VALUES ({placeholders}) "
        f"RETURNING {', '.join(series.columns)}",
        (member_id, *(values[name] for name in fields)),
    )
    return dict(zip(series.columns, cursor.fetchone(), strict=True))


def confirm_record(series, member_id, values, confirmation_id):
    """Reserve a confirmation and write the record in one transaction."""
    with record_cursor(write=True) as cursor:
        cursor.execute(
            "INSERT INTO public.measurement_tool_receipt (member_id, confirmation_id) "
            "VALUES (%s, %s) ON CONFLICT (member_id, confirmation_id) DO NOTHING RETURNING confirmation_id",
            (member_id, confirmation_id),
        )
        if cursor.fetchone() is None:
            cursor.execute(
                "SELECT reading_id FROM public.measurement_tool_receipt WHERE member_id = %s AND confirmation_id = %s",
                (member_id, confirmation_id),
            )
            return {"reading_id": cursor.fetchone()[0], "replayed": True}
        created = _insert_record(cursor, series, member_id, values)
        cursor.execute(
            "UPDATE public.measurement_tool_receipt SET reading_id = %s "
            "WHERE member_id = %s AND confirmation_id = %s",
            (created["reading_id"], member_id, confirmation_id),
        )
        return {"reading_id": created["reading_id"], "replayed": False}
