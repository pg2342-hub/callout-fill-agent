"""The three jobs Claude does, all on text. It never ranks caregivers and never books anything.

1. read a caregiver's call-out text and say which of their upcoming visits it drops,
2. read a reply to a cover offer (yes, no, "I can be there at 8", a question, or unclear),
3. write the text to the client's family in their language.

Every answer is checked in code before it is used (see agent.py). ClaudeLLM records each call to
runs/claude/calls.json; ReplayLLM serves those recordings so CI and the demo run without an API key.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

MODEL = os.environ.get("CALLOUT_MODEL", "claude-opus-5-5")
PRICE_IN, PRICE_OUT = 4.0 / 1e6, 20.0 / 1e6
RUNS = Path(__file__).resolve().parents[1] / "runs" / "claude"

CALLOUT_SYSTEM = """You work the after-hours line for a home care agency. A caregiver has texted the agency. Their upcoming visits are listed with ids. Decide which visits the text says they will miss.

Rules:
- Use the text and the current time. "Tomorrow" means the calendar day after the current time. "Tonight" means this evening or overnight. "In the morning" means visits starting before noon.
- If they say they cannot come in or work on a day, every visit that day is dropped.
- If they name a client or a start time, drop only the matching visit.
- Only use ids from the list. If you cannot tell which visit they mean, return an empty list and set confident to false.
- language is the language the caregiver wrote in."""

CALLOUT_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["shift_ids", "confident", "language"],
                  "properties": {"shift_ids": {"type": "array", "items": {"type": "string"}},
                                 "confident": {"type": "boolean"},
                                 "language": {"type": "string", "enum": ["en", "es"]}}}

REPLY_SYSTEM = """You work the after-hours line for a home care agency. You texted a caregiver an offer to cover an open visit. Read their reply and classify it.

- accept: they will take the visit at the offered start time.
- decline: they will not take it.
- counter: they will take it only if they can start later; give the start time they name in arrive_time as H:MM AM/PM.
- question: they ask something about the visit before deciding.
- unclear: anything else (maybe, a thumbs up with no yes, "call me", "let me check").
A thumbs-up emoji alone is unclear. Leave arrive_time empty unless the intent is counter."""

REPLY_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["intent", "arrive_time"],
                "properties": {"intent": {"type": "string", "enum": ["accept", "decline", "counter", "question", "unclear"]},
                               "arrive_time": {"type": "string"}}}

FAMILY_SYSTEM = """You text a client's family member for a home care agency after a schedule change. Write one short, warm text (under 280 characters) in the language given.

Say who is coming and at what time, using only the facts given. Do not say why the usual caregiver is out; that is the caregiver's private business. Do not mention other clients. Sign it "- the office". No emoji."""

FAMILY_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["text"],
                 "properties": {"text": {"type": "string"}}}


def key(kind: str, payload: str) -> str:
    return hashlib.sha256(f"{kind}\n{payload}".encode()).hexdigest()[:16]


class ClaudeLLM:
    """Live calls. Each call is recorded (input, output, cost, latency) for replay."""

    def __init__(self):
        import anthropic

        self.client = anthropic.Anthropic()
        self.calls: dict = {}

    def _call(self, kind: str, system: str, schema: dict, payload: str) -> dict:
        k = key(kind, payload)
        if k in self.calls:
            return self.calls[k]["out"]
        t0 = time.time()
        msg = self.client.beta.messages.create(
            model=MODEL, max_tokens=4000,
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
            messages=[{"role": "user", "content": payload}],
        )
        if msg.stop_reason == "refusal":
            raise RuntimeError("model declined")
        out = json.loads(next(b.text for b in msg.content if b.type == "text"))
        u = msg.usage
        self.calls[k] = {"kind": kind, "input": payload, "out": out, "model": msg.model,
                         "latency_s": round(time.time() - t0, 2),
                         "cost_usd": round(u.input_tokens * PRICE_IN + u.output_tokens * PRICE_OUT, 5)}
        return out

    def save(self, path: Path = RUNS / "calls.json") -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.calls, indent=1, ensure_ascii=False))


class ReplayLLM:
    def __init__(self, path: Path = RUNS / "calls.json"):
        self.calls = json.loads(path.read_text())

    def _call(self, kind: str, system: str, schema: dict, payload: str) -> dict:
        k = key(kind, payload)
        if k not in self.calls:
            raise KeyError(f"no recorded {kind} call for this input; rerun scripts/record.py")
        return self.calls[k]["out"]


def parse_callout(llm, payload: str) -> dict:
    return llm._call("callout", CALLOUT_SYSTEM, CALLOUT_SCHEMA, payload)


def parse_reply(llm, payload: str) -> dict:
    return llm._call("reply", REPLY_SYSTEM, REPLY_SCHEMA, payload)


def family_text(llm, payload: str) -> dict:
    return llm._call("family", FAMILY_SYSTEM, FAMILY_SCHEMA, payload)
