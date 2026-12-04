"""Real geography: Census 2020 block group centers in Spartanburg County, SC, and OpenStreetMap
driving times between them (fetched by scripts/fetch_geo.py and committed to data/)."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data"


@lru_cache(maxsize=1)
def places() -> list[dict]:
    return json.loads((DATA / "places.json").read_text())["places"]


@lru_cache(maxsize=1)
def _table() -> tuple[dict, list]:
    d = json.loads((DATA / "drive_minutes.json").read_text())
    return {pid: i for i, pid in enumerate(d["ids"])}, d["minutes"]


def meta() -> dict:
    return json.loads((DATA / "places.json").read_text())["meta"]


def drive(a: str, b: str) -> float:
    """Driving minutes from place a to place b on the real road network."""
    if a == b:
        return 0.0
    idx, m = _table()
    v = m[idx[a]][idx[b]]
    if v is None:
        raise ValueError(f"no route {a} -> {b}")
    return float(v)
