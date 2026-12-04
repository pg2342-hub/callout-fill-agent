"""Run the agent and the call-down-the-list scheduler over many made-up weeks of call-outs on the
same agency and roads, with every text read correctly (the oracle), to compare the two ways of
working without the luck of one week. The featured week is then run with live Claude reads."""

from __future__ import annotations

import statistics

from . import agency as A
from . import agent as G
from . import scenario as S
from .oracle import OracleLLM, patch_reply_truth


def summarize(rows: list[dict], scheduler_calls: int | None = None) -> dict:
    filled = [r for r in rows if r["status"] == "filled"]
    on_time = [r for r in filled if r["late_min"] <= 30]
    out = {"open_visits": len(rows), "filled": len(filled), "covered_on_time": len(on_time),
           "covered_90_min_late": len(filled) - len(on_time),
           "fill_rate": round(len(filled) / len(rows), 3) if rows else 0,
           "median_drive_min": round(statistics.median(r["drive_min"] for r in filled), 1) if filled else None,
           "mean_drive_min": round(statistics.mean(r["drive_min"] for r in filled), 1) if filled else None,
           "familiar": sum(1 for r in filled if r["knows_client"]),
           "ot_hours": round(sum(r["ot_hours"] for r in filled), 1),
           "late_arrivals": sum(1 for r in filled if r["late_min"] > 0),
           "median_minutes_to_fill": statistics.median(r["minutes_to_fill"] for r in filled) if filled else None}
    if scheduler_calls is not None:
        out["scheduler_calls"] = scheduler_calls
    return out


def run_weeks(seeds=range(100, 130)) -> dict:
    ag = A.build()
    a_rows, b_rows, esc = [], [], 0
    for seed in seeds:
        cos = S.pick_callouts(ag, seed)
        r = G.Run(ag, OracleLLM(cos), cos)
        patch_reply_truth(r)
        res = r.run()
        a_rows += [x for x in res["rows"] if x["status"] != "unmatched"]
        esc += sum(1 for x in res["rows"] if x.get("escalated"))
        b_rows += G.baseline(ag, cos)["rows"]
    a = summarize(a_rows)
    a["escalated_to_on_call"] = esc
    b = summarize(b_rows, sum(x["calls"] for x in b_rows))
    return {"weeks": len(list(seeds)), "agent": a, "baseline": b}
