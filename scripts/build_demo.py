"""Build docs/index.html from the recorded live week (runs/claude/week.json), the 30-week comparison
(computed here with perfect reads, no API calls) and the real geography in data/.

  python scripts/build_demo.py           write docs/index.html
  python scripts/build_demo.py --check   fail if docs/index.html is out of date
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from callout import agency as A, geo, scenario as S, weeks  # noqa: E402
from callout.agent import parse_clock  # noqa: E402


def read_scores(reads: list) -> dict:
    co = [(t, g) for k, t, g in reads if k == "callout"]
    rp = [(t, g) for k, t, g in reads if k == "reply"]
    co_ok = sum(1 for t, g in co if sorted(t) == sorted(g))
    misses = []

    def reply_ok(t, g):
        if t["intent"] != g["intent"]:
            return False
        if t["intent"] == "counter":
            return parse_clock(g.get("arrive_time", ""), t["arrive"] // 1440) == t["arrive"]
        return True

    for t, g in rp:
        if not reply_ok(t, g):
            misses.append({"truth": t["intent"], "got": g["intent"]})
    return {"callouts": len(co), "callouts_ok": co_ok, "replies": len(rp), "replies_ok": len(rp) - len(misses),
            "reply_misses": misses}


def payload() -> dict:
    ag = A.build()
    cos = S.pick_callouts(ag)
    week = json.loads(Path(os.environ.get("WEEK_JSON", ROOT / "runs/claude/week.json")).read_text())
    pl = {p["id"]: p for p in geo.places()}
    cg_name = {c.name: c for c in ag.caregivers.values()}
    opens = []
    for r in week["rows"]:
        if r.get("status") == "unmatched":
            continue
        s = ag.shifts[r["shift"]]
        cl = ag.clients[s.client]
        log = [e for e in week["log"] if e["open"] == r["id"]]
        offered = []
        for e in log:
            if e["kind"] == "offer" and e["to"] in cg_name:
                c = cg_name[e["to"]]
                offered.append({"name": c.name, "place": c.place, "t": e["t"]})
        answers = {}
        for e in log:
            if e["kind"] == "reply":
                answers[e["from"]] = e["text"]
        opens.append({**r, "client_place": cl.place, "needs": sorted(A.SKILLS[n] for n in cl.needs),
                      "spanish": cl.spanish, "wants_female": cl.wants_female, "dog": cl.has_dog,
                      "end": s.end, "orig": ag.caregivers[ag.shifts[r["shift"]].caregiver].name if False else None,
                      "offered": offered, "answers": answers,
                      "by_place": cg_name[r["by"]].place if r.get("by") else None,
                      "log": [{"t": e["t"], "clock": A.clock(e["t"]), "from": e["from"], "to": e["to"],
                               "text": e["text"], "kind": e["kind"]} for e in log]})
    callouts = []
    for c in sorted(cos, key=lambda c: c["sent"]):
        cg = ag.caregivers[c["caregiver"]]
        mine = [o for o in opens if o["callout"] == c["id"]]
        inbound = [e for e in week["log"] if e["kind"] == "inbound" and e["text"] == c["text"]]
        ack = [e for e in week["log"] if e["open"] is None and e["kind"] == "text" and e["to"] == cg.name
               and e["t"] == c["sent"]]
        callouts.append({"id": c["id"], "sent": c["sent"], "clock": A.clock(c["sent"]), "who": cg.name,
                         "home": cg.place, "text": c["text"], "opens": [o["id"] for o in mine],
                         "ack": ack[0]["text"] if ack else "", "unmatched": not mine,
                         "escalate": [e["text"] for e in week["log"] if e["kind"] == "escalate" and e["open"] is None
                                      and c["text"] in e["text"]]})
    for o in opens:
        o["start_clock"] = A.clock(o["start"])
        o["end_clock"] = A.tod(o["end"])
    summary = weeks.run_weeks()
    meta = geo.meta()
    return {"places": [{"id": p["id"], "lat": p["lat"], "lon": p["lon"]} for p in pl.values()],
            "callouts": callouts, "opens": opens, "summary": summary, "reads": read_scores(week["reads"]),
            "checks": week["checks"], "usage": week["usage"], "meta": meta,
            "agency": {"caregivers": len(ag.caregivers), "clients": len(ag.clients), "visits": len(ag.shifts)}}


def build() -> str:
    data = payload()
    html = (ROOT / "docs/template.html").read_text()
    html = html.replace("/*DATA*/null", json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    return html


def main() -> None:
    html = build()
    out = ROOT / "docs/index.html"
    if "--check" in sys.argv:
        tmp = ROOT / "docs/.check.html"
        tmp.write_text(html)
        subprocess.run([sys.executable, str(ROOT / "scripts/demo_chrome.py"), str(tmp), "--repo", "callout-fill-agent"],
                       check=True, capture_output=True)
        same = tmp.read_text() == out.read_text()
        tmp.unlink()
        if not same:
            raise SystemExit("docs/index.html is out of date; run python scripts/build_demo.py")
        print("demo page up to date")
        return
    out.write_text(html)
    subprocess.run([sys.executable, str(ROOT / "scripts/demo_chrome.py"), str(out), "--repo", "callout-fill-agent"],
                   check=True)
    print("wrote", out)


if __name__ == "__main__":
    main()
