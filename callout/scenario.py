"""The week's call-outs and how each caregiver answers when asked to cover.

Both are made up but fixed: the same caregiver gives the same answer, after the same delay, to the
agent and to the baseline scheduler, so the comparison is about who gets asked and in what order.
Every reply carries a truth label, so the agent's reading of free text can be checked.
"""

from __future__ import annotations

import hashlib
import random

from . import agency as A

# (caregiver's shift picked by rule below, minutes before the shift the text arrives, message template, language)
# {client} is the client's last name with title, {t} the start time, {day} the weekday.
CALLOUT_TEXTS = [
    ("hey its {first}. my son has a fever and I cant leave him, I wont make it to {client} tomorrow at {t}. so sorry", "en"),
    ("Car wont start again. not gonna be able to do my {t} {day}. im sorry", "en"),
    ("Buenas noches, soy {first}. Mañana no puedo ir con {client}, tengo que llevar a mi mamá al hospital. Lo siento mucho.", "es"),
    ("I have been throwing up all evening, I can't come in tomorrow", "en"),
    ("This is {first}, I fell on the steps and my ankle is swollen. Can't do {client} {day}", "en"),
    ("cant make {client} tonight, my babysitter canceled", "en"),
    ("{first} here. Family emergency out of town, I need to miss {day}. Very sorry to do this", "en"),
    ("Hola, no voy a poder trabajar mañana en la mañana, estoy enferma. Perdón", "es"),
    ("Not feeling well. Going to urgent care. I won't make my shift with {client} at {t}", "en"),
    ("Hi, sorry so late. my daughter's daycare closed tomorrow, I can't do {client} in the morning", "en"),
    ("Power is out and the road by my house is flooded, I can't get out for my {t}", "en"),
    ("{first} - my grandmother passed this morning and I have to drive to Columbia. Can't work {client} today", "en"),
]

REPLIES = {
    "accept": [("Yes I can take it", "en"), ("yes", "en"), ("Sure, I'll be there", "en"), ("I can do that one", "en"),
               ("ok send me the address", "en"), ("Sí, yo lo cubro", "es"), ("I got it", "en"),
               ("Yes ma'am I can go", "en")],
    "decline": [("No sorry", "en"), ("Can't, I'm with my kids", "en"), ("not this time", "en"),
                ("No puedo mañana, lo siento", "es"), ("I'm already at 40 this week, gonna pass", "en"),
                ("Sorry I'm out of town", "en"), ("no", "en"), ("Wish I could but no", "en")],
    "counter_30": [("I can but I can't get there till {t30}", "en"), ("Can do it if {t30} is ok", "en"),
                   ("Puedo llegar a las {t30}", "es")],
    "counter_90": [("I could come at {t90} but not before", "en"), ("only if I can start at {t90}", "en")],
    "question": [("is that the lady with the dog?", "en"), ("how long is the shift?", "en"),
                 ("where is it?", "en"), ("¿Dónde es?", "es")],
    "unclear": [("Let me check with my husband and get back to you", "en"), ("maybe", "en"),
                ("👍", "en"), ("call me", "en")],
}
FOLLOW = {"question": [("ok I'll take it", "accept", "en"), ("too far for me, sorry", "decline", "en"),
                       ("Ok sí, voy", "accept", "es")],
          "unclear": [("ok yes I can do it", "accept", "en"), ("can't, sorry", "decline", "en")]}


def _rng(*parts) -> random.Random:
    return random.Random(int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:12], 16))


def pick_callouts(ag: A.Agency, seed: int = 41) -> list[dict]:
    """Twelve call-outs spread over the week, chosen to cover the cases that make nights hard:
    Spanish-speaking clients, dementia, Hoyer lifts, a client who asks for a woman, dogs, an overnight,
    weekends, and a caregiver who drops a whole day of visits with one vague text."""
    rng = random.Random(seed)
    taken, out = set(), []
    shifts = sorted((s for s in ag.shifts.values() if s.caregiver), key=lambda s: s.start)

    def take(pred, n=1):
        pool = [s for s in shifts if s.id not in taken and s.caregiver not in {o["caregiver"] for o in out} and pred(s)]
        rng.shuffle(pool)
        return pool[:n]

    wants = [
        lambda s: s.day == 0 and s.start % 1440 <= 8 * 60,
        lambda s: s.day == 1 and (s.end - s.start) <= 300,
        lambda s: ag.clients[s.client].spanish,
        lambda s: s.day == 2 and len([x for x in ag.shifts_of(s.caregiver) if x.day == s.day]) >= 2,
        lambda s: "dementia" in ag.clients[s.client].needs and s.day == 2,
        lambda s: s.end - s.start >= 600,
        lambda s: s.day == 3 and ag.clients[s.client].wants_female,
        lambda s: ag.caregivers[s.caregiver].spanish and s.day == 4 and s.start % 1440 < 12 * 60,
        lambda s: "hoyer" in ag.clients[s.client].needs,
        lambda s: s.day == 5 and s.start % 1440 < 12 * 60,
        lambda s: ag.clients[s.client].has_dog and s.day == 5,
        lambda s: s.day == 6,
    ]
    for i, w in enumerate(wants):
        got = take(w) or take(lambda s: s.day == i % 7)
        s = got[0]
        taken.add(s.id)
        text, lang = CALLOUT_TEXTS[i]
        cg = ag.caregivers[s.caregiver]
        if lang == "es" and not cg.spanish:
            text, lang = "Sorry, family emergency, I can't come in tomorrow for my {t}", "en"
        same_day_tonight = "tonight" in text
        lead = rng.choice([90, 150, 300, 420, 540]) if not same_day_tonight else 150
        if "tomorrow" in text.lower() or "mañana" in text.lower():
            sent = (s.day * 1440) - rng.choice([60, 120, 150, 210])  # the evening before, 8:30 to 11 PM
        else:
            sent = s.start - lead
        # one vague text drops every visit that day
        drop = [s.id]
        if i == 3:
            drop = [x.id for x in ag.shifts_of(s.caregiver) if x.day == s.day]
        last = ag.clients[s.client].name
        msg = text.format(first=cg.first, client=last, t=A.tod(s.start % 1440).replace(":00 ", " ").lower(),
                          day=A.DAYS[s.day])
        out.append({"id": f"CO{i + 1:02d}" if seed == 41 else f"W{seed}-{i + 1:02d}", "caregiver": s.caregiver, "sent": sent, "text": msg, "lang": lang,
                    "truth_shifts": drop})
        taken.update(drop)
    return out


def reply(ag: A.Agency, cid: str, callout_id: str, shift: A.Shift, sent_at: int) -> dict:
    """How caregiver cid answers an offer for this shift: intent, text, delay in minutes, truth label."""
    r = _rng(cid, callout_id, shift.id)
    cg = ag.caregivers[cid]
    late_night = (sent_at % 1440) >= 22 * 60 or (sent_at % 1440) < 5 * 60
    x = r.random()
    if x < 0.2:  # never answers
        return {"intent": "none"}
    x = r.random()
    hours = ag.week_hours(cid)
    p_yes = 0.42 if hours < 30 else 0.22
    if x < p_yes:
        intent = "accept"
    elif x < p_yes + 0.08:
        intent = "counter_30"
    elif x < p_yes + 0.12:
        intent = "counter_90"
    elif x < p_yes + 0.20:
        intent = "question"
    elif x < p_yes + 0.25:
        intent = "unclear"
    else:
        intent = "decline"
    opts = REPLIES[intent]
    es = [o for o in opts if o[1] == "es"]
    en = [o for o in opts if o[1] == "en"]
    text, lang = r.choice(es) if (cg.spanish and es and r.random() < 0.5) else r.choice(en or opts)
    t30 = A.tod(shift.start + 30).replace(":00 ", " ").lower()
    t90 = A.tod(shift.start + 90).replace(":00 ", " ").lower()
    text = text.format(t30=t30, t90=t90)
    delay = r.choice([2, 4, 6, 9, 14, 22, 35, 50]) if not late_night else r.choice([4, 10, 25, 60, 180, 420])
    out = {"intent": intent, "text": text, "lang": lang, "delay": delay}
    if intent.startswith("counter"):
        out["truth"] = {"intent": "counter", "arrive": shift.start + (30 if intent == "counter_30" else 90)}
    else:
        out["truth"] = {"intent": intent}
    if intent in FOLLOW:
        ft, fi, fl = r.choice([f for f in FOLLOW[intent] if f[2] == "en" or cg.spanish])
        out["follow"] = {"text": ft, "truth": {"intent": fi}, "delay": r.choice([3, 6, 12])}
    return out
