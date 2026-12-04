"""Fetch the real geography the agency is placed on. Runs in GitHub Actions (the hosts are not
reachable from every machine), and the results are committed to data/ so everything else runs offline.

1. Census 2020 population-weighted centers of every block group in Spartanburg County, SC.
2. Pick 80 of them, weighted by population, as the neighborhoods caregivers and clients live in.
3. Ask OpenStreetMap routing (the public OSRM server) for driving times between all 80.
"""

from __future__ import annotations

import csv
import io
import json
import random
import sys
import time
import urllib.request
from datetime import date
from pathlib import Path

CENSUS = "https://www2.census.gov/geo/docs/reference/cenpop2020/blkgrp/CenPop2020_Mean_BG45.txt"
OSRM = "https://router.project-osrm.org/table/v1/driving/{coords}?annotations=duration"
COUNTY = "083"  # Spartanburg County, SC
N_PLACES = 80
OUT = Path(__file__).resolve().parents[1] / "data"
UA = {"User-Agent": "callout-fill-agent demo (github.com/pg2342-hub/callout-fill-agent)"}


def get(url: str, tries: int = 4) -> bytes:
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            if i == tries - 1:
                raise
            print("retry", url[:80], e, file=sys.stderr)
            time.sleep(5 * (i + 1))
    raise RuntimeError("unreachable")


def main() -> None:
    raw = get(CENSUS).decode("utf-8-sig")
    rows = [r for r in csv.DictReader(io.StringIO(raw)) if r["COUNTYFP"] == COUNTY and int(r["POPULATION"]) > 0]
    print(len(rows), "block groups in the county")
    rng = random.Random(7)
    pool = rows[:]
    picked = []
    while len(picked) < N_PLACES:
        r = rng.choices(pool, weights=[int(x["POPULATION"]) for x in pool])[0]
        pool.remove(r)
        picked.append(r)
    places = [{
        "id": f"P{i:02d}",
        "geoid": f"45{COUNTY}{r['TRACTCE']}{r['BLKGRPCE']}",
        "lat": float(r["LATITUDE"]), "lon": float(r["LONGITUDE"]),
        "population": int(r["POPULATION"]),
    } for i, r in enumerate(picked)]
    coords = ";".join(f"{p['lon']:.6f},{p['lat']:.6f}" for p in places)
    table = json.loads(get(OSRM.format(coords=coords)))
    if table.get("code") != "Ok":
        raise SystemExit(f"OSRM error: {table.get('code')} {table.get('message')}")
    minutes = [[None if d is None else round(d / 60, 1) for d in row] for row in table["durations"]]
    OUT.mkdir(exist_ok=True)
    meta = {"fetched": date.today().isoformat(), "census": CENSUS, "routing": "OSRM public server, OpenStreetMap data",
            "county": "Spartanburg County, SC", "block_groups_in_county": len(rows)}
    (OUT / "places.json").write_text(json.dumps({"meta": meta, "places": places}, indent=1))
    (OUT / "drive_minutes.json").write_text(json.dumps({"meta": meta, "ids": [p["id"] for p in places], "minutes": minutes}))
    flat = [m for row in minutes for m in row if m]
    print(f"{len(places)} places, drive times {min(flat)} to {max(flat)} min, median {sorted(flat)[len(flat)//2]}")


if __name__ == "__main__":
    main()
