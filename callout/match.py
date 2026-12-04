"""Who should cover an open shift. Pure rules; the model never ranks anyone.

Hard rules come from agency.blockers (training, language, client preferences, pets, availability,
double booking, real drive time between back-to-back visits, 12 hours a day). Among the people left,
the order trades off three costs a scheduler weighs at night:

- drive minutes on real roads from wherever the caregiver will be (home, or the visit before),
- overtime: hours past 40 in the week cost time and a half, so each overtime hour counts as 20 minutes,
- continuity: someone the client already knows saves the client a stranger at the door (worth 30 minutes).
"""

from __future__ import annotations

from dataclasses import dataclass

from . import agency as A
from . import geo

OT_MIN_PER_HOUR = 20
KNOWN_BONUS = 30


@dataclass
class Candidate:
    cid: str
    name: str
    drive_min: float
    from_where: str
    ot_hours: float
    knows_client: bool
    score: float


def start_place(ag: A.Agency, cid: str, s: A.Shift) -> tuple[str, str]:
    before, _ = A.neighbors(ag, cid, s)
    if before and before.day == s.day and s.start - before.end <= 120:
        return ag.clients[before.client].place, f"after {ag.clients[before.client].name}"
    return ag.caregivers[cid].place, "from home"


def candidate(ag: A.Agency, cid: str, s: A.Shift) -> Candidate:
    cl = ag.clients[s.client]
    place, where = start_place(ag, cid, s)
    d = geo.drive(place, cl.place)
    ot = max(0.0, ag.week_hours(cid) + s.hours - A.MAX_WEEK_H) - max(0.0, ag.week_hours(cid) - A.MAX_WEEK_H)
    knows = cid in cl.regulars
    score = d + OT_MIN_PER_HOUR * ot - (KNOWN_BONUS if knows else 0)
    return Candidate(cid, ag.caregivers[cid].name, round(d, 1), where, round(ot, 1), knows, round(score, 1))


def rank(ag: A.Agency, s: A.Shift, exclude: set) -> tuple[list[Candidate], dict]:
    """Eligible caregivers best first, plus a count of why the others were ruled out."""
    out, why = [], {}
    for cid in ag.caregivers:
        if cid in exclude:
            continue
        b = A.blockers(ag, cid, s)
        if b:
            key = b[0].split(" (")[0]
            key = "already booked or cannot get there" if key.startswith(("already", "cannot get", "would be late")) else key
            key = "not available that day or time" if key.startswith(("not available", "available ")) else key
            why[key] = why.get(key, 0) + 1
            continue
        out.append(candidate(ag, cid, s))
    out.sort(key=lambda c: (c.score, c.cid))
    return out, why
