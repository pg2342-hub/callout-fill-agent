"""A made-up home care agency placed on real Spartanburg County neighborhoods.

People, needs and the schedule are invented (seeded, so every run builds the same agency). Where people
live is a real Census block group center, and every drive time comes from OpenStreetMap routing.
Times are minutes from Monday 2026-12-07 00:00.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from . import geo

WEEK_START = "2026-12-07"
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
DATES = ["Dec 7", "Dec 8", "Dec 9", "Dec 10", "Dec 11", "Dec 12", "Dec 13"]
SKILLS = {"dementia": "dementia care", "hoyer": "Hoyer lift transfers"}
MAX_WEEK_H = 40
MAX_DAY_H = 12
N_CLIENTS = 34

CG_FIRST = ["Maria", "Keisha", "Tamika", "Brenda", "Lucia", "Ashley", "Denise", "Rosa", "Latoya", "Crystal",
            "Gabriela", "Monique", "Shanice", "Carmen", "Tiffany", "Yolanda", "Angela", "Destiny", "Marcus",
            "Andre", "Paula", "Jasmine", "Erica", "Veronica", "Kayla", "Darnell", "Sonia", "Brittany",
            "Imani", "Teresa"]
CG_LAST = ["Alston", "Brice", "Cannon", "Dorsey", "Ellison", "Foster", "Gaines", "Hollis", "Ivey", "Jeter",
           "Kirby", "Lowry", "Mabry", "Nesbitt", "Ogle", "Pruitt", "Quarles", "Rhyne", "Sarratt", "Tolleson",
           "Upton", "Vinson", "Waldrop", "Yarbrough", "Zimmerman", "Bagwell", "Cash", "Gossett", "Lattimore",
           "Morrow"]
SPANISH_CG = {"Maria", "Lucia", "Rosa", "Gabriela", "Carmen", "Sonia", "Teresa", "Veronica"}
MALE_CG = {"Marcus", "Andre", "Darnell"}
CL_NAMES = [("Mrs.", "Howard"), ("Mr.", "Petty"), ("Mrs.", "Lancaster"), ("Mr.", "Burnett"), ("Mrs.", "Cothran"),
            ("Mrs.", "Bishop"), ("Mr.", "Fowler"), ("Mrs.", "Hammett"), ("Mrs.", "Gonzalez"), ("Mr.", "Sims"),
            ("Mrs.", "Turner"), ("Mr.", "Wofford"), ("Mrs.", "Easler"), ("Mrs.", "Pace"), ("Mr.", "Cudd"),
            ("Mrs.", "Ramirez"), ("Mrs.", "Bobo"), ("Mr.", "Lyles"), ("Mrs.", "Henderson"), ("Mr.", "Gilliam"),
            ("Mrs.", "Smith"), ("Mrs.", "Wingo"), ("Mr.", "Hughes"), ("Mrs.", "Mason"), ("Mrs.", "Hernandez"),
            ("Mr.", "Blackwell"), ("Mrs.", "Calvert"), ("Mrs.", "Dill"), ("Mr.", "Moss"), ("Mrs.", "Belcher"),
            ("Mr.", "Lee"), ("Mrs.", "Parris"), ("Mrs.", "Jolley"), ("Mr.", "Vaughn"), ("Mrs.", "Ruiz"),
            ("Mrs.", "Waddell"), ("Mr.", "Gosnell"), ("Mrs.", "Story"), ("Mrs.", "Harmon"), ("Mr.", "Splawn"),
            ("Mrs.", "Floyd"), ("Mrs.", "Earle"), ("Mr.", "Seay"), ("Mrs.", "Dobbins")]
SPANISH_CL = {"Gonzalez", "Ramirez", "Hernandez", "Ruiz"}
FAMILY = ["daughter", "son", "niece", "husband", "wife", "granddaughter"]
BLOCKS = [(7 * 60, 11 * 60), (8 * 60, 12 * 60), (9 * 60, 13 * 60), (12 * 60, 16 * 60), (16 * 60, 20 * 60),
          (17 * 60, 21 * 60)]
OVERNIGHT = (20 * 60, 32 * 60)  # 8 PM to 8 AM next day


@dataclass
class Caregiver:
    id: str
    name: str
    place: str
    female: bool
    spanish: bool
    skills: set
    no_pets: bool
    overnight_ok: bool
    work_days: set
    day_start: int  # earliest start, minutes after midnight
    day_end: int    # latest end
    phone_pref: str = "text"

    @property
    def first(self) -> str:
        return self.name.split()[0]


@dataclass
class Client:
    id: str
    name: str
    place: str
    needs: set
    spanish: bool
    wants_female: bool
    has_dog: bool
    family_name: str
    family_rel: str
    family_spanish: bool
    regulars: list = field(default_factory=list)  # caregiver ids who have served this client


@dataclass
class Shift:
    id: str
    client: str
    day: int
    start: int  # minutes from week start
    end: int
    caregiver: str | None

    @property
    def hours(self) -> float:
        return (self.end - self.start) / 60


@dataclass
class Agency:
    caregivers: dict
    clients: dict
    shifts: dict

    def shifts_of(self, cg: str) -> list:
        return sorted((s for s in self.shifts.values() if s.caregiver == cg), key=lambda s: s.start)

    def week_hours(self, cg: str) -> float:
        return sum(s.hours for s in self.shifts.values() if s.caregiver == cg)

    def day_hours(self, cg: str, day: int) -> float:
        return sum(s.hours for s in self.shifts.values() if s.caregiver == cg and s.day == day)


def clock(m: int) -> str:
    """Minutes from week start -> 'Tue 7:00 AM'."""
    d, r = divmod(m, 1440)
    h, mi = divmod(r, 60)
    ap = "AM" if h < 12 else "PM"
    h12 = h % 12 or 12
    return f"{DAYS[d % 7]} {h12}:{mi:02d} {ap}"


def tod(m: int) -> str:
    """Time of day only: '7:00 AM'."""
    return clock(m).split(" ", 1)[1]


def fits(cg: Caregiver, cl: Client) -> list[str]:
    """Reasons this caregiver cannot take this client at all (empty list = fits)."""
    out = []
    missing = cl.needs - cg.skills
    if missing:
        out.append("not trained for " + ", ".join(SKILLS[m] for m in sorted(missing)))
    if cl.spanish and not cg.spanish:
        out.append("client speaks Spanish")
    if cl.wants_female and not cg.female:
        out.append("client asks for a female caregiver")
    if cl.has_dog and cg.no_pets:
        out.append("caregiver cannot work in homes with dogs")
    return out


def build(seed: int = 12) -> Agency:
    rng = random.Random(seed)
    pl = [p["id"] for p in geo.places()]
    homes = rng.sample(pl, len(pl))
    cgs = {}
    for i, first in enumerate(CG_FIRST):
        cid = f"C{i + 1:02d}"
        skills = set()
        if rng.random() < 0.55:
            skills.add("dementia")
        if rng.random() < 0.35:
            skills.add("hoyer")
        days = set(range(7)) if rng.random() < 0.25 else set(rng.sample(range(7), rng.choice([5, 5, 6, 6])))
        start = rng.choice([6 * 60, 7 * 60, 7 * 60, 8 * 60, 8 * 60, 11 * 60])
        end = rng.choice([16 * 60, 20 * 60, 21 * 60, 21 * 60, 22 * 60])
        cgs[cid] = Caregiver(cid, f"{first} {CG_LAST[i]}", homes[i], first not in MALE_CG, first in SPANISH_CG,
                             skills, rng.random() < 0.12, rng.random() < 0.45, days, start, max(end, start + 8 * 60))
    clients = {}
    for j, (title, last) in enumerate(CL_NAMES[:N_CLIENTS]):
        kid = f"K{j + 1:02d}"
        needs = set()
        if rng.random() < 0.35:
            needs.add("dementia")
        if rng.random() < 0.15:
            needs.add("hoyer")
        sp = last in SPANISH_CL
        rel = rng.choice(FAMILY)
        fam_first = rng.choice(["Linda", "Robert", "Sharon", "James", "Donna", "Kevin", "Pam", "Greg", "Tonya", "Dale"])
        if sp:
            fam_first = rng.choice(["Ana", "Luis", "Elena", "Jorge"])
        clients[kid] = Client(kid, f"{title} {last}", homes[30 + j], needs, sp, title == "Mrs." and rng.random() < 0.4,
                              rng.random() < 0.3, f"{fam_first} {last}", rel, sp and rng.random() < 0.8)
    # schedule
    shifts: dict = {}
    n = 0
    plans = {}
    for kid, cl in clients.items():
        if rng.random() < 0.08:
            plans[kid] = [(d, OVERNIGHT) for d in sorted(rng.sample(range(7), 4))]
        else:
            k = rng.choice([3, 4, 4, 5, 5, 6])
            blk = rng.choice(BLOCKS)
            plans[kid] = [(d, blk) for d in sorted(rng.sample(range(7), k))]
            if rng.random() < 0.25:  # a second daily visit on some days
                blk2 = rng.choice([b for b in BLOCKS if b[0] >= blk[1] + 60] or [blk])
                if blk2 != blk:
                    plans[kid] += [(d, blk2) for d, _ in plans[kid][:2]]
    for kid, plan in plans.items():
        for d, (a, b) in sorted(plan):
            n += 1
            sid = f"S{n:03d}"
            shifts[sid] = Shift(sid, kid, d, d * 1440 + a, d * 1440 + b, None)
    ag = Agency(cgs, clients, shifts)
    # regulars: the nearest two caregivers who fit, then assign shifts to them where they can
    for kid, cl in clients.items():
        ok = [c for c in cgs.values() if not fits(c, cl)]
        ok.sort(key=lambda c: geo.drive(c.place, cl.place) + rng.random() * 8)
        cl.regulars = [c.id for c in ok[:2]]
    for s in sorted(shifts.values(), key=lambda s: (s.start, s.client)):
        cl = clients[s.client]
        regs = [c for c in cl.regulars if ag.week_hours(c) < 30]
        order = regs + [c.id for c in sorted(cgs.values(), key=lambda c: geo.drive(c.place, cl.place) + 0.8 * ag.week_hours(c.id))
                        if c.id not in regs]
        for cid in order:
            if not fits(cgs[cid], cl) and can_work(ag, cid, s, limit_week=MAX_WEEK_H - 2):
                s.caregiver = cid
                if cid not in cl.regulars:
                    cl.regulars.append(cid)
                break
    return ag


def neighbors(ag: Agency, cg: str, s: Shift) -> tuple:
    """The caregiver's shift before and after s (same caregiver, excluding s)."""
    mine = [x for x in ag.shifts_of(cg) if x.id != s.id]
    before = max((x for x in mine if x.end <= s.start), key=lambda x: x.end, default=None)
    after = min((x for x in mine if x.start >= s.end), key=lambda x: x.start, default=None)
    return before, after


def blockers(ag: Agency, cid: str, s: Shift) -> list[str]:
    """Why caregiver cid cannot work shift s, given their current schedule (empty = can work)."""
    cg = ag.caregivers[cid]
    cl = ag.clients[s.client]
    out = fits(cg, cl)
    day = s.day
    overnight = s.end - s.start >= 10 * 60
    if overnight and not cg.overnight_ok:
        out.append("does not work overnights")
    if day not in cg.work_days:
        out.append(f"not available on {DAYS[day]}")
    elif not overnight and ((s.start - day * 1440) < cg.day_start or (s.end - day * 1440) > cg.day_end):
        out.append(f"available {tod(cg.day_start)} to {tod(cg.day_end)} only")
    for x in ag.shifts_of(cid):
        if x.id != s.id and x.start < s.end and s.start < x.end:
            out.append(f"already working {ag.clients[x.client].name} {tod(x.start)} to {tod(x.end)}")
    before, after = neighbors(ag, cid, s)
    if before and before.end + geo.drive(ag.clients[before.client].place, cl.place) > s.start and before.end <= s.start:
        out.append(f"cannot get there in time from {ag.clients[before.client].name}")
    if after and s.end + geo.drive(cl.place, ag.clients[after.client].place) > after.start and after.start >= s.end:
        out.append(f"would be late to {ag.clients[after.client].name}")
    if ag.day_hours(cid, day) + s.hours > MAX_DAY_H:
        out.append("over 12 hours that day")
    return out


def can_work(ag: Agency, cid: str, s: Shift, limit_week: float = 99) -> bool:
    return not blockers(ag, cid, s) and ag.week_hours(cid) + s.hours <= limit_week
