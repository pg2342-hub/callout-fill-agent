"""Live run: the featured week with Claude reading every text and writing the family texts.
Saves every call to runs/claude/calls.json (for replay) and the week's outcome to runs/claude/week.json.
Run in GitHub Actions with ANTHROPIC_API_KEY. About 80 short calls.

  python scripts/record.py --replay   rebuild week.json from the recorded calls after a code-side change
                                      (no API calls; keeps the recorded usage)"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from callout import agency as A, agent as G, llm as L, scenario as S  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "runs" / "claude"


def main() -> None:
    ag = A.build()
    cos = S.pick_callouts(ag)
    if "--replay" in sys.argv:
        usage = json.loads((OUT / "week.json").read_text())["usage"]
        res = G.Run(ag, L.ReplayLLM(), cos).run()
        res["usage"] = usage
        (OUT / "week.json").write_text(json.dumps(res, indent=1, ensure_ascii=False, default=list))
        print(json.dumps(res["checks"]))
        return
    llm = L.ClaudeLLM()
    res = G.Run(ag, llm, cos).run()
    llm.save()
    calls = list(llm.calls.values())
    res["usage"] = {"calls": len(calls), "cost_usd": round(sum(c["cost_usd"] for c in calls), 4),
                    "median_latency_s": sorted(c["latency_s"] for c in calls)[len(calls) // 2],
                    "model": calls[0]["model"] if calls else None}
    (OUT / "week.json").write_text(json.dumps(res, indent=1, ensure_ascii=False, default=list))
    print(json.dumps(res["usage"]), json.dumps(res["checks"]))


if __name__ == "__main__":
    main()
