"""Automatic checks. Run with:  python -m pytest"""
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
import assistant as A
import dashboard as D
import engine as E
import governance as G

SCENES = [E.Disruption("shutdown"), E.Disruption("shortage", severity=0.8, target="BMS", duration=6),
          E.Disruption("capacity", severity=0.6, target="PUNE"), E.Disruption("logistics", duration=3),
          E.Disruption("surge", severity=0.7, target="EV", duration=6), E.Disruption("quality", duration=3),
          E.Disruption("imbalance", target="PUNE"), E.Disruption("cost", severity=0.3)]


@pytest.fixture(scope="module")
def d():
    return E.load_data()


@pytest.fixture(scope="module")
def base(d):
    return E.solve_plan(d)


@pytest.fixture(scope="module", params=SCENES, ids=lambda s: s.kind)
def result(request, d, base):
    return request.param, *E.evaluate_all(d, request.param, request.param.start, base)


def test_normal_weeks_are_steady(d, base):
    w = E.weekly(base)
    assert E.kpis(base)["service"] == pytest.approx(1)
    assert w.stock_CELL.tolist() == pytest.approx([4000] * 12)
    assert w.make_PUNE.tolist() == pytest.approx([600] * 12)
    # by hand: (550 x 5,500 + 300 x 11,450 + 150 x 4,500) x 12 weeks
    assert E.kpis(base)["net"] == pytest.approx((550 * 5500 + 300 * 11450 + 150 * 4500) * 12)


def test_every_plan_adds_up(result):
    for plan in result[2].values():
        assert E.reconcile(plan).ok.all(), plan.combo


def test_disrupted_plans_never_beat_normal_supply(result, base):
    if result[0].kind != "surge":
        assert result[1].net.max() <= E.kpis(base)["net"] + 1


def test_smart_split_never_loses_to_simple_rules(result):
    dis, table, plans = result
    for combo in ((), table.iloc[0].combo):
        ours = E.kpis(plans[combo])
        for rule in ("pro_rata", "fcfs"):
            orders = E.simple_rule(plans[combo], rule)
            assert (orders.on_time + orders.late + orders.lost + orders.open_end).sum() == pytest.approx(orders.demand.sum())
            assert orders.delivered.sum() <= E.deliveries(plans[()]).demand.sum() + 1e-6
            assert ours["decision_value"] >= E.kpis(plans[combo], orders)["decision_value"] - 1000


def test_simple_rules_lose_even_with_their_best_build_timing(result, d, base):
    dis, table, plans = result
    for combo in ((), table.iloc[0].combo):
        for rule in ("pro_rata", "fcfs"):
            plan, orders = E.best_simple_rule(d, dis, combo, dis.start, base, rule, plans[combo])
            assert E.reconcile(plan).ok.all()
            assert E.kpis(plans[combo])["decision_value"] >= E.kpis(plan, orders)["decision_value"] - 1000


def test_one_step_choice_matches_testing_every_combination(result, d, base):
    dis, table, _ = result
    pick = E.solve_plan(d, dis, tuple(d.levers.index), dis.start, base, choose=True)
    assert E.kpis(pick)["decision_value"] == pytest.approx(table.iloc[0].decision_value, abs=5000)


def test_nothing_changes_before_the_disruption(result, base):
    dis, _, plans = result
    for plan in plans.values():
        for w in range(1, dis.start):
            assert E.weekly(plan).fg[w] == pytest.approx(E.weekly(base).fg[w])


def test_shutdown_reaches_the_plant_after_the_transit_time(d, base):
    arrive = E.weekly(E.solve_plan(d, E.Disruption("shutdown"), (), 3, base)).arrive_CELL
    assert arrive[5] == pytest.approx(4000)
    assert [round(arrive[t]) for t in (6, 7, 8, 9)] == [0, 0, 0, 0]   # shut in weeks 3 to 6, three weeks at sea


def test_every_number_in_the_excel_file_has_a_reason(d):
    covered = {(r.sheet, i, r.column) for r in d.reasons.itertuples() for i in r.rows.split(";")}
    for sheet in ("materials", "plants", "inventory", "customers", "levers", "delivery_lanes"):
        df = getattr(d, sheet).df
        for col in df.columns:
            for row in df.index:
                if isinstance(df[col][row], (int, float)):
                    assert (sheet, row, col) in covered
    assert all(("lever_limits", l, "max_units_per_week") in covered for l, _ in d.limits)
    both = pd.concat([d.reasons, d.assumptions])
    assert both.reason.str.len().min() > 20
    assert both[both.evidence == "Public source"].link.str.startswith("https://").all()


def test_twelve_kpis_match_a_separate_count(result, d, base):
    dis, table, plans = result
    best = table.iloc[0]
    plan, nothing = plans[best.combo], plans[()]
    orders, base_orders = E.deliveries(plan), E.deliveries(base)
    today = E.best_simple_rule(d, dis, (), dis.start, base, "pro_rata", nothing)
    equal = E.kpis(*today)
    t = E.kpi_values(plan, orders, base, base_orders, equal, best.net)
    k = {(r.number, r.measure): r.value for r in t.itertuples()}
    assert set(t.number) == set(range(1, 13))
    undelivered = orders.late + orders.lost + orders.open_end
    assert k[1, "Total"] == pytest.approx(sum(u * d.price(c) for u, c in zip(undelivered, orders.customer)))
    assert k[2, "Total"] <= k[1, "Total"] + 1
    assert k[3, "Share of packs"] == pytest.approx(undelivered.sum() / orders.demand.sum())
    assert k[4, "OTIF"] == pytest.approx((undelivered < 0.01).mean())
    assert k[4, "Packs on time"] == pytest.approx(1 - k[3, "Share of packs"])
    assert k[6, "Of which alternate supplier"] == pytest.approx(E.recovery_cost(plan).get("ALT", 0))
    assert k[5, "Total"] - k[6, "Total"] == pytest.approx(best.net)
    assert k[7, "Total"] == pytest.approx(best.net - equal["net"])
    assert k[7, "Total"] > -1000
    assert (k[6, "Of which premium freight"] > 0) == ("FAST" in plan.combo)
    assert 0 <= k[8, "Without Pune stock"] <= k[8, "With Pune stock"] + 1e-6
    assert 0 <= k[9, "Pune plant"] <= 1.0001
    assert sum(E.delivered_by_week(orders).values()) == pytest.approx(orders.delivered.sum())
    assert k[11, "Plan adherence"] == pytest.approx(orders.delivered.sum() / base_orders.delivered.sum())
    assert dis.kind == "surge" or k[11, "Plan adherence"] <= 1.0001
    assert k[11, "Supply gap"] == pytest.approx((orders.lost + orders.open_end).sum(), abs=0.01)
    assert (k[12, "Weeks in breach"] == 0) == (k[12, "Packs missed"] < 0.5)
    worst = E.kpi_values(*today, base, base_orders, equal, E.kpis(nothing)["net"])
    assert worst[worst.number == 7].value.iloc[0] == pytest.approx(0, abs=1)


def test_normal_weeks_give_clean_kpis(d, base):
    o = E.deliveries(base)
    t = E.kpi_values(base, o, base, o, E.kpis(base), E.kpis(base)["net"])
    k = {(r.number, r.measure): r.value for r in t.itertuples()}
    assert k[4, "OTIF"] == pytest.approx(1) and k[11, "Plan adherence"] == pytest.approx(1)
    assert k[10, "Total"] == 0 and k[12, "Packs missed"] == pytest.approx(0)
    # by hand: 400 finished - 40 hospital + 1,600 Chennai cells / 4 = 760. Pune adds 2,400 / 4 = 600
    assert k[8, "Without Pune stock"] == pytest.approx(760, abs=0.5)
    assert k[8, "With Pune stock"] == pytest.approx(1360, abs=0.5)


def test_dashboard_agrees_with_the_engine(result, base):
    dis, table, plans = result
    for combo in ((), table.iloc[0].combo):
        plan = plans[combo]
        orders = E.deliveries(plan)
        k, x, w = E.kpis(plan, orders), D.weekly_numbers(plan, orders), E.weekly(plan)
        assert sum(x["revenue"]) == pytest.approx(k["revenue"])
        assert sum(x["margin"]) == pytest.approx(k["margin"])
        assert x["risk"][-1] == pytest.approx(k["revenue_at_risk"])
        for t in range(1, E.WEEKS):   # what is one week away on the map must land next week
            due = sum(q for m, kind, q, share, left in D.shipments(plan, t) if m == "CELL" and left == 1)
            assert due == pytest.approx(w.arrive_CELL[t + 1] + w.extra_CELL[t + 1], abs=1.5)
        if k["hard_breach"] < 0.5:
            assert not any("escalate" in a[2] for a in D.alerts(plan, orders, base, E.WEEKS, {}))


def test_every_place_has_a_location(d):
    needed = [*d.materials.index, *d.plants.index, *d.customers.index, "HUB", "BACKUP"]
    assert set(needed) <= set(d.locations.index)


def test_lever_that_lands_after_the_horizon_adds_nothing(d, base):
    dis = E.Disruption("shutdown", start=8)
    plan = E.solve_plan(d, dis, ("SUB",), 12, base)
    assert E.lever_units(plan, "SUB") == 0


def test_hard_commitment_is_reported_when_impossible(d, base):
    d2 = E.load_data()
    d2.customers.demand_per_week["HOSP"] = 1300.0
    plan = E.solve_plan(d2)
    assert E.kpis(plan)["hard_breach"] > 0


def test_hand_example(d):
    promised = {"EV": 55, "IND": 30, "DIST": 15}
    assert E.split_one_week(d, 70, promised, "value") == {"EV": 55, "IND": 15, "DIST": 0}
    assert E.split_one_week(d, 70, promised, "pro_rata") == pytest.approx({"EV": 38.5, "IND": 21, "DIST": 10.5})


def test_log_spots_tampering(tmp_path):
    f = tmp_path / "log.jsonl"
    for i in range(3):
        G.write_event("note", "D001", "A", "Finance", {"i": i}, f)
    assert G.verify(f) is None
    f.write_text(f.read_text().replace('"i": 1', '"i": 9'))
    assert G.verify(f) == 2


# ---------------------------------------------------------------- version 4
def test_every_disruption_hurts_and_a_bigger_one_never_helps(d, base):
    for dis in SCENES:
        k = [E.kpis(E.solve_plan(d, E.replace(dis, severity=s, delay_weeks=w), (), dis.start, base))["decision_value"]
             for s, w in ((0.1, 1), (1.0, 5))]
        assert k[1] < k[0] - 1000 or dis.kind == "surge", dis.kind
    start = E.kpis(base)
    for dis in SCENES:
        today = E.kpis(*E.best_simple_rule(d, dis, (), dis.start, base, "pro_rata", E.solve_plan(d, dis, (), dis.start, base)))
        if dis.kind == "surge":    # extra sales can hide the harm, so compare with serving the surge in full
            assert E.kpis(E.solve_plan(d, dis, (), dis.start, base))["service"] < 0.99
            continue
        assert today["service"] < 0.99 or today["net"] < start["net"] - 1e5, dis.kind


def test_price_rise_by_hand(d, base):
    """Ordering as usual through a 30% rise: 4 weeks x 4,000 cells x 6,400 x 30%."""
    dis = E.Disruption("cost", severity=0.3)
    plan, orders = E.best_simple_rule(d, dis, (), 3, base, "pro_rata", E.solve_plan(d, dis, (), 3, base))
    k = E.kpis(plan, orders)
    assert k["service"] == pytest.approx(1)
    assert k["part_cost"] == pytest.approx(4 * 4000 * 6400 * 0.3)
    assert k["net"] == pytest.approx(E.kpis(base)["net"] - k["part_cost"])


def test_misplaced_parts_move_but_none_vanish(d, base):
    dis = E.Disruption("imbalance", target="PUNE")
    plan = E.solve_plan(d, dis, (), 3, base)
    now, usual = E.weekly(plan), E.weekly(base)
    assert E.reconcile(plan).ok.all()
    assert now.arrive_CELL[3] == pytest.approx(usual.arrive_CELL[3])
    fixed = E.solve_plan(d, dis, ("XFER",), 3, base)
    assert E.lever_units(fixed, "XFER") > 0
    assert E.kpis(fixed)["net"] > E.kpis(plan)["net"]


def test_renegotiation_never_touches_hospitals_and_needs_leadership(d, base):
    dis = E.Disruption("quality", duration=3)
    plan = E.solve_plan(d, dis, ("RENEG",), 3, base)
    o = E.deliveries(plan)
    assert (o[o.customer == "HOSP"].discount == 0).all()
    assert E.order_terms(d, ("RENEG",), 3, "HOSP", 8) == E.order_terms(d, (), 3, "HOSP", 8)
    assert E.order_terms(d, ("RENEG",), 3, "EV", 3)[0] == 1    # signed orders keep the old terms until the talks are done
    assert E.order_terms(d, ("RENEG",), 3, "EV", 4)[0] == 2
    assert E.recovery_cost(plan)["RENEG"] == pytest.approx(d.fixed_cost(("RENEG",)) + o.discount.sum())
    s = E.renegotiation_scores(d).set_index("customer")
    assert s.score["HOSP"] == 0 and "Never" in s.verdict["HOSP"]
    good = dict(hard_breach=0, recovery_cost=0)
    assert "Senior leadership" in G.needed_reviewers(d, ("RENEG",), good, False, 0)
    assert "Legal/Commercial" in G.needed_reviewers(d, ("RENEG",), good, False, 0)
    assert not G.could_auto_approve(d, ("RENEG",), good, False, 0)
    assert G.could_auto_approve(d, ("XFER",), good, False, 0)


def test_preparing_costs_money_up_front_and_unprepared_matches_reacting(result, d):
    dis, table, _ = result
    p = E.prepare_options(d, dis, dis.start)
    assert len(p) == 8
    react = p[p.prepared.map(len) == 0].iloc[0]
    assert react["rank"] == pytest.approx(table.iloc[0].decision_value, abs=5000)
    # by hand: 4,000 cells x 6,400 x 20% a year x 12 / 52
    assert d.preparation_cost(("SAFETY",))["SAFETY"] == pytest.approx(4000 * 6400 * 0.2 * 12 / 52)
    assert d.inventory.opening_stock["CELL"] == 4000 and d.prepare(("SAFETY",)).inventory.opening_stock["CELL"] == 8000
    assert d.prepare(("BACKUP",)).setup_weeks("ALT") == 0 and d.setup_weeks("ALT") > 0


def test_every_input_is_marked_fixed_or_changeable(d):
    both = pd.concat([d.reasons, d.assumptions])
    assert set(both.control) == {"Fixed", "Changeable"}


def test_action_tracking_and_overdue(tmp_path):
    f = tmp_path / "log.jsonl"
    acts = [dict(what="Start", owner="Logistics", due="2026-01-10"), dict(what="Tell", owner="Sales", due="2026-01-05")]
    G.write_event("submitted", "D001", "P", "Supply Planning", dict(plan="x", reviewers=["Sales"], actions=acts), f)
    G.write_event("sign-off", "D001", "S", "Sales", dict(answer="Approve", comment=""), f)
    new = lambda what, status: G.write_event("action updated", "D001", "P", "Action owner", dict(
        action=what, status=status, owner="New owner", due="2026-01-10", note="n"), f)
    new("Start", "In progress")
    x = G.decisions(f)["D001"]
    assert [t["status"] for t in G.tasks(x, "2026-01-07")] == ["In progress", "Overdue"]
    assert [t["status"] for t in G.tasks(x, "2026-01-10")] == ["In progress", "Overdue"]
    assert x["status"] == "Approved" and G.tasks(x)[0]["owner"] == "New owner"
    new("Start", "Done"), new("Tell", "Done")
    assert G.decisions(f)["D001"]["status"] == "Closed" and G.verify(f) is None


def test_old_logs_still_open(tmp_path):
    f = tmp_path / "log.jsonl"
    G.write_event("submitted", "D001", "P", "Supply Planning", dict(plan="x", reviewers=[], actions=["Start"]), f)
    assert G.decisions(f)["D001"]["status"] == "Approved"
    G.write_event("action closed", "D001", "P", "Action owner", dict(action="Start", note=""), f)
    assert G.decisions(f)["D001"]["status"] == "Closed"


@pytest.mark.parametrize("text, want", [
    (A.EXAMPLES[0], ("shutdown", "CELL", 3, 4, 1.0)),
    (A.EXAMPLES[1], ("logistics", "BMS", 4, 3, 1.0)),
    (A.EXAMPLES[2], ("capacity", "PUNE", 3, 3, 0.6)),
    (A.EXAMPLES[3], ("cost", "CELL", 3, 4, 0.3)),
    (A.EXAMPLES[4], ("surge", "EV", 4, 5, 0.5)),
    ("Control board supplier can supply only 40% of our order for 21 days", ("shortage", "BMS", 3, 3, 0.6)),
    ("Housing supplier on strike from week 5 to 7", ("shutdown", "HOUSING", 5, 3, 1.0)),
    ("Parts for Chennai were sent to the wrong plant", ("imbalance", "CHENNAI", 3, 4, 1.0)),
    ("A batch of cells failed inspection and is on hold for two weeks", ("quality", "CELL", 3, 2, 1.0)),
    ("Chennai plant is running at 30% capacity", ("capacity", "CHENNAI", 3, 4, 0.7)),
])
def test_assistant_reads_alerts(d, text, want):
    s = A.read_alert(d, text)
    assert (s["kind"], s["target"], s["start"], s["duration"], s["severity"]) == want


def test_assistant_admits_what_it_does_not_know(d):
    assert A.read_alert(d, "Good morning, please call me back") is None
    s = A.read_alert(d, "The supplier has closed")
    assert len(s["assumed"]) == 4
    assert A.read_alert(d, "Port delay of 2 weeks for cells")["delay"] == 2
    assert A.read_alert(d, "Cell supplier shut for 20 weeks")["duration"] == 6


def test_delivery_days_fit_the_weekly_model(d):
    t = E.delivery_days(d)
    assert len(t) == len(d.plants.index) * len(d.customers.index)
    assert t.days.max() <= 7
    assert t[(t.plant == "CHENNAI") & (t.customer == "EV")].days.iloc[0] == 2    # 331 km / 300 km a day


def test_assistant_says_when_a_plan_cancels_on_purpose(d, base):
    dis = E.Disruption("cost", severity=0.3)
    best = E.kpis(E.solve_plan(d, dis, (), 3, base))
    today = E.kpis(*E.best_simple_rule(d, dis, (), 3, base, "pro_rata", E.solve_plan(d, dis, (), 3, base)))
    assert best["lost"] > today["lost"]
    text = " ".join(A.explain(d, dis, "Cells", {**best, "combo": (), "name": ""}, today, E.kpis(base), ["Sales"], str))
    assert "on purpose" in text and "does not fix" not in text
