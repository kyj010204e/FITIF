"""Descriptive measurement aggregates, independent of model and medical guidance."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal, DecimalException

from fastapi import HTTPException

from .health_records import Series, list_records


SOURCES = {
    "manual_glucose": (Series.GLUCOSE, "mg/dL", ("glucose_mg_dl",)),
    "cgm": (Series.CGM, "mg/dL", ("glucose_mg_dl",)),
    "blood_pressure": (Series.PRESSURE, "mmHg", ("systolic_mm_hg", "diastolic_mm_hg")),
}
MAX_WINDOW_ROWS = 50000


def summarize_window(rows, fields, *, start, end):
    ordered = sorted(
        (row for row in rows if row["measured_at"] is not None and start <= row["measured_at"] < end),
        key=lambda row: (row["measured_at"].astimezone(timezone.utc), row["reading_id"]),
    )
    result = {}
    for field in fields:
        try:
            values = [(row["measured_at"].astimezone(timezone.utc), Decimal(str(row[field])))
                      for row in ordered if row.get(field) is not None]
            if any(not value.is_finite() for _, value in values):
                raise ValueError("nonfinite measurement")
            average = float((sum(value for _, value in values) / len(values)).quantize(Decimal("0.01"))) if values else None
        except (DecimalException, ValueError, OverflowError):
            raise HTTPException(503, "측정값의 형식을 확인할 수 없습니다.") from None
        last = values[-1] if values else None
        enough = len(values) >= 3 and len({time for time, _ in values}) >= 3
        delta = last[1] - values[0][1] if enough else None
        result[field] = {
            "count": len(values), "missing": len(ordered) - len(values),
            "average": average,
            "min": float(min(value for _, value in values)) if values else None,
            "max": float(max(value for _, value in values)) if values else None,
            "latest": {"measured_at": last[0], "value": float(last[1])} if last else None,
            "trend": ("increasing" if delta > 0 else "decreasing" if delta < 0 else "unchanged") if enough else "insufficient",
            "delta": float(delta) if enough else None,
        }
    return {"count": len(ordered), "fields": result}


def load_summary(member_id, *, sources, days=(7, 30), now=None):
    now = now if now is not None else datetime.now(timezone.utc)
    if now.utcoffset() is None:
        raise ValueError("A timezone-aware reference time is required")
    now = now.astimezone(timezone.utc)
    if not days or any(type(day) is not int or day not in (7, 30) for day in days):
        raise ValueError("Only 7- and 30-day windows are supported")
    result = {}
    for source in sources:
        series, unit, fields = SOURCES[source]
        rows = list_records(series, member_id, MAX_WINDOW_ROWS + 1,
                            start=now - timedelta(days=max(days)), before=now, include_notes=False)
        if len(rows) > MAX_WINDOW_ROWS:
            raise HTTPException(503, "측정 기록 집계 한도를 초과했습니다.")
        rows = [row for row in rows if row["measured_at"] is not None]
        recent = rows[0] if rows else next(iter(list_records(
            series, member_id, 1, before=now, include_notes=False)), None)
        if recent is not None and recent["measured_at"] is None:
            recent = None
        if any(row["measured_at"].utcoffset() is None for row in rows) or (
            recent is not None and recent["measured_at"].utcoffset() is None
        ):
            raise HTTPException(503, "측정 시각의 시간대를 확인할 수 없습니다.")
        # Do not count interpolated or unclassified CGM points as measurements.
        eligible = [row for row in rows if source != "cgm" or row.get("is_interpolated") is False]
        windows = {}
        for day in days:
            start = now - timedelta(days=day)
            window = summarize_window(eligible, fields, start=start, end=now)
            if source == "cgm":
                window["excluded_cgm_points"] = sum(
                    start <= row["measured_at"] < now and row.get("is_interpolated") is not False for row in rows)
            if source == "manual_glucose":
                window["by_context"] = {
                    context: summarize_window(
                        [row for row in eligible if row.get("measurement_context") == context],
                        fields, start=start, end=now)
                    for context in ("fasting", "before_meal", "after_meal", "bedtime", "other")
                }
                window["unknown_context"] = sum(
                    start <= row["measured_at"] < now and row.get("measurement_context") not in window["by_context"]
                    for row in eligible)
            windows[str(day)] = window
        result[source] = {
            "unit": unit, "windows": windows,
            "last_record_at": recent["measured_at"] if recent is not None else None,
            "status": "missing" if recent is None else
            "stale" if now - recent["measured_at"] >= timedelta(days=7) else "recent",
        }
        if source == "cgm":
            result[source]["last_record_is_interpolated"] = recent.get("is_interpolated") if recent else None
    return {"as_of": now, "series": result}
