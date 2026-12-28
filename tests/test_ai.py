"""Checks for the trained model and the planning assistant."""
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
import ai
import engine as E
import governance as G
import planner as P
import train_ai as T


@pytest.fixture(scope="module")
def d():
    return E.load_data()


@pytest.fixture(scope="module")
def desk(d):
    return P.Desk(d, *ai.load_advisor())


def test_quick_way_to_score_all_plans_matches_the_slow_way(d):
    for seed, pair in ((1, False), (4, True)):
        dd, dis, week, _ = ai.random_case(np.random.default_rng(seed), d, pair=pair)
        base = E.solve_plan(dd)
        slow = [ai.score(E.kpis(E.solve_plan(dd, dis, c, week, base))) for c in ai.COMBOS]
        assert ai.outcomes(dd, dis, week) == pytest.approx(slow, abs=50)


def test_saved_cases_come_from_the_published_script():
    z = np.load(ai.CASES_FILE)
    for name in ("train", "new", "pair"):
        x, y, guess, _, length, _ = T.one((name, 0))
        assert np.allclose(x, z[f"{name}_x"][0], rtol=1e-4, atol=1e-2) and np.allclose(y, z[f"{name}_y"][0], atol=50)
        assert guess == z[f"{name}_guess"][0] and length == z[f"{name}_length"][0]


def test_model_never_sees_the_true_length_or_the_hidden_facts(d):
    dis = E.Disruption("shutdown", duration=4)
    late = d.with_values(alt_setup_weeks=8)
    views = [{**ai.observe(x, y, 3, 4), **ai.look_ahead(x, y, 3, ai.reports(y, 3), d)}
             for x, y in ((d, dis), (d, E.replace(dis, duration=8)), (late, dis))]
    assert views[0] == views[1] == views[2]


def test_two_problems_at_once_still_add_up(d):
    dis = E.Disruption("shutdown", also=E.Disruption("logistics", target="BMS", start=4, delay_weeks=2))
    base = E.solve_plan(d)
    for combo in ((), ai.LEVERS):
        plan = E.solve_plan(d, dis, combo, 4, base)
        assert E.reconcile(plan).ok.all()
        single = E.solve_plan(d, E.replace(dis, also=None), combo, 4, base)
        assert E.kpis(plan)["decision_value"] <= E.kpis(single)["decision_value"] + 1


def test_two_cuts_of_half_leave_a_quarter():
    dis = E.Disruption("shutdown", severity=0.5, also=E.Disruption("shortage", severity=0.5))
    assert dis.cut(("shutdown", "shortage"), "CELL", 3) == pytest.approx(0.75)


def test_report_supports_what_the_app_says():
    r = ai.report()
    for test in ("new", "pair", "long"):
        t = r["tests"][test]
        assert t["ai"]["captured"] > t["engine"]["captured"] and t["lead_range"][0] > 0
    assert r["tests"]["unseen_type"]["ai"]["captured"] > r["tests"]["new"]["engine"]["captured"]


def test_whole_conversation(desk, tmp_path):
    log = tmp_path / "log.jsonl"
    t = P.Talk(desk, "Kavya", "Supply planner", log=log)
    assert "Hi Kavya" in t.hello().text
    a = t.reply("Hey, I would like to see if there are any issues or disruptions today")
    assert len(a.table) == 5 and a.table["No."][0] == "1"
    assert "Impact" in t.reply("Let's do a deep dive into 1").text
    a = t.reply("What are the alternatives?")
    assert {"Primary", "Secondary"} <= set(a.table.columns) and "primary" in a.text
    assert "worse than no action" in t.reply("what is the risk of the secondary?").text
    assert "reason" in t.reply("send the secondary for approval").text and not G.read_log(log)
    assert "D001" in t.reply("Air freight is fully booked").text
    x = G.decisions(log)["D001"]
    assert x["override"] and x["note"] == "Air freight is fully booked" and x["status"] == "Waiting for approval"
    assert "Senior leadership" in x["reviewers"]
    assert "not understand" in t.reply("tell me a joke").text


def test_cancel_sends_nothing(desk, tmp_path):
    t = P.Talk(desk, "A", "Supply planner", log=tmp_path / "log.jsonl")
    t.reply("1")
    t.reply("send the secondary")
    assert "nothing was sent" in t.reply("cancel").text and not G.read_log(tmp_path / "log.jsonl")


def test_role_changes_which_issue_comes_first(desk):
    first = {r: P.Talk(desk, "A", r).reply("any issues today?").table["No."][0] for r in P.ROLES}
    assert first["Logistics"] == "2" and first["Sales"] == "4" and first["Procurement"] == "1"


def test_planner_can_add_and_join_issues(desk):
    t = P.Talk(desk, "A", "Supply planner")
    a = t.reply("There is a strike at the housing supplier for 3 weeks")
    assert "issue 6" in a.text and t.now.issue.dis.target == "HOUSING" and t.now.issue.estimate == 3
    a = t.reply("What if 1 and 2 happen together?")
    assert t.now.issue.dis.also and "same time" in a.text
    assert "Be careful" in t.reply("alternatives").text
    assert "cannot run" in t.reply("what if 1 and 6 happen together").text


def test_shown_benefit_is_the_engines_own_number(desk):
    s = desk.study(P.read_issues()[0])
    plan = E.solve_plan(desk.d, P.with_length(s.issue.dis, s.lengths[1]), s.picks[0]["combo"], P.TODAY, desk.base)
    none = E.solve_plan(desk.d, P.with_length(s.issue.dis, s.lengths[1]), (), P.TODAY, desk.base)
    assert desk.gain(s, s.picks[0]["combo"], s.lengths[1]) == pytest.approx(E.kpis(plan)["net"] - E.kpis(none)["net"])
    assert E.reconcile(plan).ok.all()
