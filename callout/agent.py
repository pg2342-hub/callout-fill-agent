"""The after-hours agent, run over a week of call-outs on one clock.

Inbound text -> Claude says which visits it drops (checked against the caregiver's real schedule) ->
rules rank who can cover -> offers go out three at a time, every 15 minutes -> Claude reads each reply ->
code rechecks the schedule and books the first real yes -> the family gets a text, checked before it
goes out -> anything still open 90 minutes before the visit goes to the on-call scheduler with the
best options left.

Quiet hours: between 10 PM and 5:30 AM no one is texted about a visit more than six hours away.
"""

from __future__ import annotations

import copy
import heapq
import re

from . import agency as A
from . import llm as L
from . import match as M
from . import scenario as S

WAVE = 3
WAVE_GAP = 15
DEADLINE = 90
QUIET_START, QUIET_END = 22 * 60, 5 * 60 + 30
LATE_OK = 30
PRIVATE = re.compile(r"\b(sick\w*|fever\w*|ill|illness|hospital\w*|car|flood\w*|funeral|passed away|throwing up|"
                     r"urgent care|emergenc\w*|babysitter|daycare|ankle|fell|enferm\w*|emergencia)\b", re.I)


def tshort(m: int) -> str:
    return A.tod(m).replace(":00 ", " ").lower()


def quiet(t: int, s: A.Shift) -> int | None:
    """If texting about shift s at time t would break quiet hours, return when to start instead."""
    tod_ = t % 1440
    if (tod_ >= QUIET_START or tod_ < QUIET_END) and s.start - t > 360:
        day0 = t - tod_ + (1440 if tod_ >= QUIET_START else 0)
        return day0 + QUIET_END
    return None


def parse_clock(txt: str, day: int) -> int | None:
    m = re.match(r"\s*(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m?\.?", txt.strip().lower())
    if not m:
        return None
    h, mi, ap = int(m.group(1)) % 12, int(m.group(2) or 0), m.group(3)
    return day * 1440 + (h + (12 if ap == "p" else 0)) * 60 + mi


class Run:
    def __init__(self, ag: A.Agency, llm, callouts: list[dict]):
        self.ag = copy.deepcopy(ag)
        self.base = ag
        self.llm = llm
        self.callouts = callouts
        self.q: list = []
        self.n = 0
        self.log: list[dict] = []
        self.opens: dict = {}
        self.checks = {"callout_ids_rejected": 0, "reply_rechecked": 0, "family_text_fallback": 0,
                       "double_booking_prevented": 0}
        self.model_reads: list = []  # (kind, truth, got) for scoring the text reading

    # --- plumbing -------------------------------------------------------------------------------
    def at(self, t: int, kind: str, **data) -> None:
        self.n += 1
        heapq.heappush(self.q, (t, self.n, kind, data))

    def say(self, t: int, open_id: str | None, frm: str, to: str, text: str, kind: str = "text") -> None:
        self.log.append({"t": t, "open": open_id, "from": frm, "to": to, "text": text, "kind": kind})

    def run(self) -> dict:
        for c in self.callouts:
            self.at(c["sent"], "inbound", c=c)
        while self.q:
            t, _, kind, d = heapq.heappop(self.q)
            getattr(self, "on_" + kind)(t, **d)
        return self.result()

    # --- events ---------------------------------------------------------------------------------
    def on_inbound(self, t: int, c: dict) -> None:
        cg = self.ag.caregivers[c["caregiver"]]
        self.say(t, None, cg.name, "agency", c["text"], "inbound")
        upcoming = [s for s in self.ag.shifts_of(cg.id) if t < s.start <= t + 36 * 60]
        listing = "\n".join(f"- {s.id} | {A.clock(s.start)} to {A.tod(s.end)} | {self.ag.clients[s.client].name}"
                            for s in upcoming)
        payload = (f"Current time: {A.clock(t)}\nCaregiver: {cg.name}\nTheir visits in the next 36 hours:\n"
                   f"{listing or '(none)'}\n\nText: {c['text']}")
        out = L.parse_callout(self.llm, payload)
        self.model_reads.append(("callout", sorted(c["truth_shifts"]), sorted(out["shift_ids"])))
        valid = {s.id for s in upcoming}
        ids = [i for i in out["shift_ids"] if i in valid]
        if len(ids) != len(out["shift_ids"]):
            self.checks["callout_ids_rejected"] += 1
        es = out.get("language") == "es"
        if not ids or not out["confident"]:
            self.say(t, None, "agent", "on-call", f"{cg.name} texted a call-out I could not match to a visit. "
                     f"Please call them. Their text: \"{c['text']}\"", "escalate")
            self.opens[c["id"]] = {"id": c["id"], "callout": c, "status": "unmatched"}
            return
        names = ", ".join(f"{self.ag.clients[self.ag.shifts[i].client].name} {A.DAYS[self.ag.shifts[i].day]} "
                          f"{tshort(self.ag.shifts[i].start)}" for i in ids)
        self.say(t, None, "agent", cg.name, (f"Gracias por avisar, {cg.first}. Buscamos quien cubra: {names}. Cuídese."
                                             if es else f"Thanks for letting us know, {cg.first}. We will find coverage "
                                             f"for {names}. Take care."))
        for k, sid in enumerate(ids):
            s = self.ag.shifts[sid]
            s.caregiver = None
            oid = c["id"] + ("" if len(ids) == 1 else "abcdefg"[k])
            ranked, why = M.rank(self.ag, s, exclude={cg.id})
            self.opens[oid] = {"id": oid, "callout": c, "shift": sid, "orig": cg.id, "opened": t, "ranked": ranked,
                               "why": why, "offered": [], "pending": set(), "status": "open", "fallback": None,
                               "wave_no": 0, "answers": {}}
            top = "; ".join(f"{x.name.split()[0]} {x.drive_min:g} min{' knows client' if x.knows_client else ''}"
                            f"{f' +{x.ot_hours:g}h OT' if x.ot_hours else ''}" for x in ranked[:5])
            self.say(t, oid, "agent", "log", f"Open: {self.ag.clients[s.client].name} {A.clock(s.start)} to "
                     f"{A.tod(s.end)}. {len(ranked)} can cover. Best: {top}.", "system")
            start = quiet(t, s)
            if start:
                self.say(t, oid, "agent", "log", f"Quiet hours: offers start at {A.clock(start)}.", "system")
            self.at(start or t, "wave", oid=oid)
            self.at(max(s.start - DEADLINE, min(t + 30, s.start - 15)), "deadline", oid=oid)

    def on_wave(self, t: int, oid: str) -> None:
        o = self.opens[oid]
        if o["status"] != "open" or t >= self.ag.shifts[o["shift"]].start:
            return
        s = self.ag.shifts[o["shift"]]
        sent = 0
        size = WAVE if s.start - t > 180 else WAVE + 2
        for c in o["ranked"]:
            if sent == size:
                break
            if c.cid in o["offered"]:
                continue
            if A.blockers(self.ag, c.cid, s):  # schedule changed since ranking
                o["offered"].append(c.cid)
                continue
            cg = self.ag.caregivers[c.cid]
            cl = self.ag.clients[s.client]
            fresh = M.candidate(self.ag, c.cid, s)
            txt = (f"Hi {cg.first}, can you cover {cl.name} {A.DAYS[s.day]} {tshort(s.start)} to {tshort(s.end)}? "
                   f"About {fresh.drive_min:.0f} min {fresh.from_where}. Reply YES or NO.")
            self.say(t, oid, "agent", cg.name, txt, "offer")
            o["offered"].append(c.cid)
            o["pending"].add(c.cid)
            sent += 1
            r = S.reply(self.base, c.cid, o["callout"]["id"], s, t)
            if r["intent"] != "none":
                self.at(t + r["delay"], "reply", oid=oid, cid=c.cid, offer=txt, text=r["text"], truth=r["truth"],
                        follow=r.get("follow"))
        o["wave_no"] += sent > 0
        if sent == 0:
            if not o["pending"] and not o.get("escalated"):
                self.escalate(t, oid, "no one left to ask")
            return
        self.at(t + (WAVE_GAP if s.start - t > 180 else 10), "wave", oid=oid)

    def on_reply(self, t: int, oid: str, cid: str, offer: str, text: str, truth: dict, follow=None) -> None:
        o = self.opens[oid]
        cg = self.ag.caregivers[cid]
        s = self.ag.shifts[o["shift"]]
        self.say(t, oid, cg.name, "agency", text, "reply")
        out = L.parse_reply(self.llm, f"Offer sent: {offer}\nReply: {text}")
        self.model_reads.append(("reply", truth, out))
        intent = out["intent"]
        arrive = None
        if intent == "counter":
            arrive = parse_clock(out.get("arrive_time", ""), s.day)
            if arrive is None or arrive <= s.start or arrive >= s.end:
                self.checks["reply_rechecked"] += 1
                intent = "unclear"
        o["answers"][cid] = intent
        if o["status"] != "open" or t >= s.start:
            if intent in ("accept", "counter"):
                self.say(t, oid, "agent", cg.name, "Thank you! That one is covered now.")
            o["pending"].discard(cid)
            return
        if intent == "accept" or (intent == "counter" and arrive - s.start <= LATE_OK):
            b = A.blockers(self.ag, cid, s)
            if b:
                self.checks["double_booking_prevented"] += 1
                self.say(t, oid, "agent", cg.name, f"Thank you, but that would clash with your schedule ({b[0]}). "
                         "We will keep looking.")
                o["pending"].discard(cid)
                return
            self.book(t, oid, cid, arrive or s.start)
        elif intent == "counter":
            o["fallback"] = (cid, arrive)
            o["pending"].discard(cid)
            self.say(t, oid, "agent", cg.name, f"Thanks {cg.first}. We need someone by {tshort(s.start)}, so I will "
                     "check with others first and come back to you.")
        elif intent in ("question", "unclear"):
            if intent == "question":
                cl = self.ag.clients[s.client]
                c = M.candidate(self.ag, cid, s)
                ans = (f"{A.DAYS[s.day]} {tshort(s.start)} to {tshort(s.end)} ({s.hours:g} hours), about "
                       f"{c.drive_min:.0f} min {c.from_where}. {'There is a dog in the home. ' if cl.has_dog else ''}"
                       "Can you take it?")
            else:
                ans = "Just to confirm, can you take it? Reply YES or NO."
            self.say(t + 1, oid, "agent", cg.name, ans)
            if follow:
                self.at(t + 1 + follow["delay"], "reply", oid=oid, cid=cid, offer=offer + " " + ans,
                        text=follow["text"], truth=follow["truth"])
        else:
            o["pending"].discard(cid)
            self.say(t, oid, "agent", cg.name, "No problem, thank you.")
            if not o["pending"]:
                self.at(t, "wave", oid=oid)

    def on_deadline(self, t: int, oid: str) -> None:
        o = self.opens[oid]
        if o["status"] == "open" and not o.get("escalated"):
            s = self.ag.shifts[o["shift"]]
            self.escalate(t, oid, f"{(s.start - t)} minutes before the visit")

    # --- outcomes -------------------------------------------------------------------------------
    def book(self, t: int, oid: str, cid: str, arrive: int) -> None:
        o = self.opens[oid]
        s = self.ag.shifts[o["shift"]]
        cl = self.ag.clients[s.client]
        cg = self.ag.caregivers[cid]
        c = M.candidate(self.ag, cid, s)  # before booking, for the record
        s.caregiver = cid
        o.update(status="filled", by=cid, at=t, arrive=arrive, cand=c)
        late = arrive - s.start
        self.say(t, oid, "agent", cg.name, f"You're booked: {cl.name} {A.DAYS[s.day]} {tshort(arrive)} to "
                 f"{tshort(s.end)}. Address and care notes are in the app. Thank you!", "booked")
        for other in sorted(o["pending"] - {cid}):
            self.say(t, oid, "agent", self.ag.caregivers[other].name, "Thanks, this one is covered now.")
        o["pending"] = set()
        fam_es = cl.family_spanish
        payload = (f"Language: {'Spanish' if fam_es else 'English'}\nFamily member: {cl.family_name.split()[0]} "
                   f"({cl.family_rel} of {cl.name})\nVisit: {A.DAYS[s.day]} {A.DATES[s.day]}, {tshort(arrive)} to "
                   f"{tshort(s.end)}\nCovering caregiver: {cg.first}\n"
                   f"Has {cg.first} visited {cl.name} before: {'yes' if c.knows_client else 'no'}\n"
                   f"Arrival is {late} minutes after the usual start time." if late else
                   f"Language: {'Spanish' if fam_es else 'English'}\nFamily member: {cl.family_name.split()[0]} "
                   f"({cl.family_rel} of {cl.name})\nVisit: {A.DAYS[s.day]} {A.DATES[s.day]}, {tshort(arrive)} to "
                   f"{tshort(s.end)}\nCovering caregiver: {cg.first}\n"
                   f"Has {cg.first} visited {cl.name} before: {'yes' if c.knows_client else 'no'}")
        out = L.family_text(self.llm, payload)["text"]
        ok, why = family_ok(out, cg.first, arrive, self.ag.caregivers[o["orig"]].first, cl, self.ag)
        if not ok:
            self.checks["family_text_fallback"] += 1
            out = (f"Hola {cl.family_name.split()[0]}, {cg.first} cuidará a {cl.name} a las {tshort(arrive)}. - the office"
                   if fam_es else f"Hi {cl.family_name.split()[0]}, {cg.first} will be with {cl.name} at "
                   f"{tshort(arrive)}. - the office")
            o["family_check"] = why
        self.say(t + 1, oid, "agent", f"{cl.family_name} ({cl.family_rel})", out, "family")
        if o.get("escalated"):
            self.say(t + 1, oid, "agent", "on-call", f"Update: {cg.name} took {cl.name} {A.clock(s.start)}. "
                     "No need to call around.", "system")

    def escalate(self, t: int, oid: str, reason: str) -> None:
        o = self.opens[oid]
        s = self.ag.shifts[o["shift"]]
        cl = self.ag.clients[s.client]
        o["escalated"] = t
        fb = ""
        if o["fallback"]:
            cid, arr = o["fallback"]
            fb = f" {self.ag.caregivers[cid].name} can come at {tshort(arr)} if the family agrees."
        left = [c for c in o["ranked"] if c.cid not in o["offered"] and not A.blockers(self.ag, c.cid, s)][:3]
        nxt = (" Not yet asked: " + ", ".join(f"{c.name} ({c.drive_min:.0f} min)" for c in left) + ".") if left else ""
        self.say(t, oid, "agent", "on-call", f"Still open ({reason}): {cl.name} {A.clock(s.start)}. Asked "
                 f"{len(o['offered'])}, no yes yet. I will keep the offers open and tell you if someone says yes.{fb}{nxt}",
                 "escalate")

    def result(self) -> dict:
        rows = []
        for oid, o in self.opens.items():
            if o["status"] == "unmatched":
                rows.append({"id": oid, "status": "unmatched"})
                continue
            s = self.ag.shifts[o["shift"]]
            row = {"id": oid, "callout": o["callout"]["id"], "shift": s.id, "client": self.ag.clients[s.client].name,
                   "start": s.start, "opened": o["opened"], "status": "filled" if o["status"] == "filled" else "unfilled",
                   "escalated": "escalated" in o, "offers": len(o["offered"]),
                   "eligible": len(o["ranked"]), "why_not": o["why"]}
            if o["status"] == "filled":
                c = o["cand"]
                row.update(by=self.ag.caregivers[o["by"]].name, filled_at=o["at"], minutes_to_fill=o["at"] - o["opened"],
                           drive_min=c.drive_min, ot_hours=c.ot_hours, knows_client=c.knows_client,
                           late_min=o["arrive"] - s.start)
            rows.append(row)
        return {"rows": rows, "log": sorted(self.log, key=lambda e: e["t"]), "checks": self.checks,
                "reads": self.model_reads}


def family_ok(text: str, first: str, arrive: int, orig_first: str, cl, ag) -> tuple[bool, str]:
    if first not in text:
        return False, "covering caregiver not named"
    h = tshort(arrive).split()[0].split(":")[0]
    if not re.search(rf"\b{h}(:\d\d)?\s*([ap]\.?m|\b)", text, re.I) and h not in text:
        return False, "arrival time missing"
    if PRIVATE.search(text):
        return False, "mentions why the usual caregiver is out"
    if orig_first in text:
        return False, "names the caregiver who called out"
    if any(c.name.split()[-1] in text for c in ag.clients.values() if c.id != cl.id):
        return False, "mentions another client"
    if len(text) > 320:
        return False, "too long"
    return True, ""


def baseline(ag: A.Agency, callouts: list[dict]) -> dict:
    """How a night scheduler does it without the agent: read the text, open the roster in last-name
    order, skip anyone the rules say cannot go, and call one person at a time (5 minutes a call).
    Someone who would have answered a text within 6 minutes picks up; anyone slower lets it go to
    voicemail and calls back after the same delay. Same people, same answers, same quiet hours. The
    scheduler keeps going until 15 minutes before the visit, reads every message correctly and knows
    every rule; what they cannot do at 11 PM is weigh drive time, overtime and who knows the client."""
    base, ag = ag, copy.deepcopy(ag)
    rows = []
    for c in sorted(callouts, key=lambda c: c["sent"]):
        for sid in c["truth_shifts"]:
            ag.shifts[sid].caregiver = None
        for sid in c["truth_shifts"]:
            s = ag.shifts[sid]
            t = quiet(c["sent"], s) or c["sent"]
            roster = [x for x in sorted(ag.caregivers.values(), key=lambda x: x.name.split()[-1]) if x.id != c["caregiver"]]
            calls, done, callbacks = 0, None, []

            def answer(r):
                it = r["intent"]
                if it in ("question", "unclear") and r.get("follow"):
                    it = r["follow"]["truth"]["intent"]
                return it

            def book(cid, it, when):
                late = 30 if it == "counter_30" else 90 if it == "counter_90" else 0
                cand = M.candidate(ag, cid, s)
                s.caregiver = cid
                return {"by": ag.caregivers[cid].name, "filled_at": when, "minutes_to_fill": when - c["sent"],
                        "drive_min": cand.drive_min, "ot_hours": cand.ot_hours, "knows_client": cand.knows_client,
                        "late_min": late}

            yes = ("accept", "counter_30", "counter_90")
            while t <= s.start - 15 and not done:
                due = sorted(cb for cb in callbacks if cb[0] <= t)
                for cb in due:
                    callbacks.remove(cb)
                    if cb[2] in yes and not A.blockers(ag, cb[1], s):
                        done = book(cb[1], cb[2], cb[0])
                        break
                if done:
                    break
                nxt = next((x for x in roster if not A.blockers(ag, x.id, s)), None)
                if nxt is None:
                    if not callbacks:
                        break
                    t = min(cb[0] for cb in callbacks)
                    continue
                roster.remove(nxt)
                calls += 1
                r = S.reply(base, nxt.id, c["id"], s, t)
                t += 5
                if r["intent"] == "none":
                    continue
                if r["delay"] <= 6:
                    if answer(r) in yes:
                        done = book(nxt.id, answer(r), t)
                else:
                    callbacks.append((t + r["delay"], nxt.id, answer(r)))
            row = {"id": c["id"] + sid, "callout": c["id"], "shift": sid, "client": ag.clients[s.client].name,
                   "start": s.start, "status": "filled" if done else "unfilled", "calls": calls}
            row.update(done or {})
            rows.append(row)
    return {"rows": rows}
