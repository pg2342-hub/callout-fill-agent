import json
from pathlib import Path

import pytest

from callout import agency as A, agent as G, geo, match as M, scenario as S
from callout.oracle import OracleLLM, patch_reply_truth

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def ag():
    return A.build()


def test_real_geography_is_loaded():
    ps = geo.places()
    assert len(ps) == 80 and all(34.6 < p["lat"] < 35.3 and -82.4 < p["lon"] < -81.6 for p in ps)
    assert geo.drive(ps[0]["id"], ps[0]["id"]) == 0
    assert 1 < geo.drive(ps[0]["id"], ps[1]["id"]) < 90


def test_agency_is_fully_staffed_and_legal(ag):
    assert all(s.caregiver for s in ag.shifts.values())
    for cid in ag.caregivers:
        mine = ag.shifts_of(cid)
        assert all(a.end <= b.start for a, b in zip(mine, mine[1:]))


def test_hard_rules(ag):
    spanish = next(c for c in ag.clients.values() if c.spanish)
    english_only = next(c for c in ag.caregivers.values() if not c.spanish)
    assert "client speaks Spanish" in A.fits(english_only, spanish)
    dog = next(c for c in ag.clients.values() if c.has_dog)
    nopets = next((c for c in ag.caregivers.values() if c.no_pets), None)
    if nopets:
        assert any("dogs" in r for r in A.fits(nopets, dog))


def test_rank_excludes_caller_and_blocked(ag):
    s = next(iter(ag.shifts.values()))
    ranked, why = M.rank(ag, s, exclude={s.caregiver})
    assert s.caregiver not in {c.cid for c in ranked}
    assert all(not A.blockers(ag, c.cid, s) for c in ranked)
    assert [c.score for c in ranked] == sorted(c.score for c in ranked)


def test_quiet_hours():
    s = A.Shift("x", "K01", 1, 1440 + 8 * 60, 1440 + 12 * 60, None)
    assert G.quiet(23 * 60, s) == 1440 + 5 * 60 + 30        # 11 PM about an 8 AM visit: wait for 5:30 AM
    assert G.quiet(1440 + 4 * 60, s) is None                 # 4 AM, visit in 4 hours: text now


def test_parse_clock():
    assert G.parse_clock("7:30 AM", 2) == 2 * 1440 + 450
    assert G.parse_clock("9 pm", 0) == 21 * 60
    assert G.parse_clock("soon", 0) is None


def test_family_text_check(ag):
    cl = next(iter(ag.clients.values()))
    ok, _ = G.family_ok("Hi Linda, Maria will be there at 8 am. - the office", "Maria", 480, "Rosa", cl, ag)
    assert ok
    bad, why = G.family_ok("Hi Linda, Rosa is sick so Maria will be there at 8 am.", "Maria", 480, "Rosa", cl, ag)
    assert not bad and "why" in why


def test_featured_week_with_perfect_reads(ag):
    cos = S.pick_callouts(ag)
    run = G.Run(ag, OracleLLM(cos), cos)
    patch_reply_truth(run)
    res = run.run()
    for r in res["rows"]:
        assert r["status"] == "filled" or r.get("escalated")
    for cid in run.ag.caregivers:  # nobody double booked after the week
        mine = run.ag.shifts_of(cid)
        assert all(a.end <= b.start for a, b in zip(mine, mine[1:]))
    fam = [e for e in res["log"] if e["kind"] == "family"]
    assert len(fam) == sum(r["status"] == "filled" for r in res["rows"])


@pytest.mark.skipif(not (ROOT / "runs/claude/calls.json").exists(), reason="no recorded Claude run yet")
def test_recorded_claude_week_replays(ag):
    from callout.llm import ReplayLLM
    cos = S.pick_callouts(ag)
    res = G.Run(ag, ReplayLLM(), cos).run()
    rec = json.loads((ROOT / "runs/claude/week.json").read_text())
    strip = lambda rows: [{k: v for k, v in r.items() if k != "why_not"} for r in rows]
    assert strip(res["rows"]) == strip(rec["rows"])
