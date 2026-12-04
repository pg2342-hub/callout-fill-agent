"""A stand-in for Claude that answers from the truth labels, for tests and for building the scenario.
It shows what the agent does when every text is read correctly; the recorded Claude run shows what it
does with real reads."""

from __future__ import annotations

import re

from . import agency as A


class OracleLLM:
    def __init__(self, callouts: list[dict]):
        self.by_text = {c["text"]: c for c in callouts}

    def _call(self, kind: str, system: str, schema: dict, payload: str) -> dict:
        if kind == "callout":
            text = payload.split("\n\nText: ", 1)[1]
            c = self.by_text[text]
            return {"shift_ids": c["truth_shifts"], "confident": True, "language": c["lang"]}
        if kind == "reply":
            raise RuntimeError("oracle replies come through truth; use reply_truth")
        if kind == "family":
            fam = re.search(r"Family member: (\S+)", payload).group(1)
            who = re.search(r"Covering caregiver: (\S+)", payload).group(1)
            when = re.search(r"Visit: [^,]+, ([^ ]+ [ap]m)", payload).group(1)
            return {"text": f"Hi {fam}, {who} will be there at {when}. - the office"}
        raise KeyError(kind)


def patch_reply_truth(run) -> None:
    """Make the oracle read replies from the truth label the scenario attaches to each reply event."""
    orig = run.on_reply

    def on_reply(t, oid, cid, offer, text, truth, follow=None):
        from . import llm as L
        saved = L.parse_reply
        tr = dict(truth)
        out = {"intent": tr["intent"], "arrive_time": A.tod(tr["arrive"]) if tr.get("arrive") else ""}
        L.parse_reply = lambda llm, payload: out
        try:
            orig(t, oid, cid, offer, text, truth, follow)
        finally:
            L.parse_reply = saved
    run.on_reply = on_reply
