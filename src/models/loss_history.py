"""Coverage required for the demo's October renewal loss-history window."""

from collections.abc import Iterable, Mapping
from datetime import date, timedelta


def coverage_gap(cutoff: date, rows: Iterable[Mapping[str, object]]) -> str | None:
    end = date(cutoff.year, 10, 31)
    if cutoff < end:
        end = end.replace(year=end.year - 1)
    cursor = date(end.year - 3, 11, 1)
    intervals = sorted(
        (
            date.fromisoformat(str(row["covered_from"])),
            date.fromisoformat(str(row["covered_through"])),
        )
        for row in rows
    )
    for start, through in intervals:
        if start > cursor:
            break
        if through >= end and through >= cursor:
            return None
        cursor = max(cursor, through + timedelta(days=1))
    return f"Carrier evidence is missing from {cursor} in the loss window ending {end}."
