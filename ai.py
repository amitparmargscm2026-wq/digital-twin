"""The trained model that suggests recovery actions.

The engine needs to be told everything: what broke, how badly, and for how many weeks. In real life
nobody knows the length on the day it starts. This model is given only what a planner could see in the
decision week, and it learned from thousands of simulated disruptions which plans tend to work.

  1. `random_case` invents a disruption in a slightly different network, with facts that stay hidden.
  2. `outcomes` asks the engine how each of the 128 plans would have turned out in that case.
  3. `observe` writes down only what a planner could have seen in the decision week.
  4. `Advisor` is a random forest. For a new situation it finds the most similar past cases and asks
     which plans did best on average in them.
  5. `length_vote` learns from the same cases how long such disruptions last, and runs the twin for a
     short, a likely and a long one. The advice is the average of 4 and 5.

`train_ai.py` builds the cases and measures the model. This file never approves or starts anything.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

import engine as E

FOLDER = Path(__file__).parent
CASES_FILE = FOLDER / "data" / "ai_cases.npz"
REPORT_FILE = FOLDER / "data" / "ai_report.json"

LEVERS = ("ALT", "FAST", "HUB", "OT", "RENEG", "SUB", "XFER")
COMBOS = [tuple(l for i, l in enumerate(LEVERS) if n >> i & 1) for n in range(2 ** len(LEVERS))]
KINDS = tuple(E.SCENARIOS)
HOSPITAL_WEIGHT = 200_000      # rupees per hospital pack missed. Used for learning only, never shown as money
USUAL_LENGTH = dict(shutdown=4, shortage=5, capacity=4, logistics=3, surge=5, quality=3, imbalance=3, cost=4)
LOOK_AHEAD = (2, 4, 7)         # weeks
MIN_GAIN = 500_000             # rupees. Below this expected gain the model advises no action
VISIBLE_COSTS = ("air_cost_per_kg", "alt_premium_pct", "sub_premium_pct", "overtime_cost_per_pack",
                 "penalty_multiplier", "margin_multiplier", "fixed_cost_multiplier")


# ---------------------------------------------------------------- inventing cases
def random_problem(rng, d, kind, start, longer=False):
    group = d.customers if kind == "surge" else d.plants if kind in ("capacity", "imbalance") else d.materials
    ids = [c for c in group.index if not (kind == "surge" and d.is_hard(c))]
    length = USUAL_LENGTH[kind] * np.exp(rng.normal(0, 0.5))
    length = int(rng.integers(7, 11)) if longer else int(np.clip(round(length), 1, 8))
    low, high = dict(shutdown=(1, 1), cost=(0.1, 0.6)).get(kind, (0.2, 1.0))
    return E.Disruption(kind, start, length, float(rng.uniform(low, high)), str(rng.choice(ids)), int(rng.integers(1, 6)))


def random_network(rng, d):
    """The same network with other stock levels, prices, demand and capacity."""
    inv, mat, pla, cus, lev = (getattr(d, n).df.copy() for n in ("inventory", "materials", "plants", "customers", "levers"))
    inv = inv.astype({"opening_stock": float, "reserve_hub_stock": float})
    for item in inv.index:
        inv.loc[item, "opening_stock"] *= rng.uniform(0.5, 1.8)
        inv.loc[item, "reserve_hub_stock"] *= rng.uniform(0.0, 1.8)
    cus["demand_per_week"] = cus.demand_per_week * rng.uniform(0.85, 1.05)
    pla["capacity_per_week"] = pla.capacity_per_week * rng.uniform(0.95, 1.15)
    lev["setup_weeks"] = lev.setup_weeks.astype(object)
    lev.loc["SUB", "setup_weeks"] = int(rng.integers(2, 6))                      # hidden
    low, high = d.assumptions["low"], d.assumptions["high"]
    values = {k: float(np.exp(rng.uniform(np.log(low[k]), np.log(high[k])))) for k in VISIBLE_COSTS}
    values["alt_setup_weeks"] = int(rng.integers(2, 9))                          # hidden
    limits = {k: v * rng.uniform(0.7, 1.2) for k, v in d.limits.items()}         # hidden
    return E.replace(d, inventory=E.Table(inv), plants=E.Table(pla), customers=E.Table(cus), levers=E.Table(lev),
                     limits=limits).with_values(**values)


def random_case(rng, d, kinds=KINDS, pair=False, longer=False):
    """One invented disruption: (network, disruption, decision week, supplier's estimate of the length or None)."""
    kind, start = str(rng.choice(kinds)), int(rng.integers(2, 9))
    dis = random_problem(rng, d, kind, start, longer)
    if pair:
        other = str(rng.choice([k for k in KINDS if k != kind]))
        dis = E.replace(dis, also=random_problem(rng, d, other, start + int(rng.integers(0, 2)), longer))
    week = min(start + int(rng.choice([0, 1, 2, 3, 4], p=[0.4, 0.25, 0.15, 0.1, 0.1])), E.WEEKS)
    estimate = None if rng.random() < 0.5 else int(np.clip(round(dis.duration * np.exp(rng.normal(0, 0.35))), 1, 12))
    return random_network(rng, d), dis, week, estimate


# ---------------------------------------------------------------- what a planner can see
def reports(dis, week, rng=None):
    """The first reports of each problem that has started: (kind, target, size, weeks late). They can be wrong."""
    out = []
    for x in (dis, dis.also):
        if x and x.kind != "none" and x.start <= week:
            size, late = x.severity, x.delay_weeks
            if rng is not None:
                size = float(np.clip(size * rng.normal(1, 0.12), 0.05, 1.0))
                late = int(np.clip(late + rng.integers(-1, 2), 1, 6))
            out.append((x.kind, x.target, size, late))
    return out


def observe(d, dis, week, estimate=None, seen=None):
    """The situation as numbers. No name of the problem, no true length, no setup time of the backup supplier."""
    seen, f = reports(dis, week) if seen is None else seen, {}

    def size(kinds, target):
        return 1 - float(np.prod([1 - s for k, t, s, _ in seen if k in kinds and t == target]))

    per_week = d.customers.demand_per_week.sum()
    for m in d.materials.index:
        f[f"supply lost, {m}"] = size(("shutdown", "shortage"), m)
        f[f"weeks late, {m}"] = max([w for k, t, _, w in seen if k == "logistics" and t == m], default=0)
        f[f"stock on hold, {m}"] = size(("quality",), m)
        f[f"price rise, {m}"] = size(("cost",), m)
        f[f"weeks of stock, {m}"] = d.inventory.opening_stock[m] / (per_week * d.materials.qty_per_pack[m])
        f[f"weeks at the hub, {m}"] = d.inventory.reserve_hub_stock[m] / (per_week * d.materials.qty_per_pack[m])
    for p in d.plants.index:
        f[f"capacity lost, {p}"] = size(("capacity",), p)
        f[f"parts misrouted, {p}"] = size(("imbalance",), p)
    for c in d.customers.index:
        f[f"extra demand, {c}"] = size(("surge",), c)
    f["weeks of finished packs"] = d.inventory.opening_stock[E.FG] / per_week
    f["demand"] = per_week
    f["spare plant capacity"] = d.plants.capacity_per_week.sum() / per_week
    f["decision week"] = week
    f["weeks since it started"] = week - dis.start
    f["still going on"] = float(any(week in x.weeks for x in (dis, dis.also) if x))
    f["supplier's estimate of the length"] = -1 if estimate is None else estimate
    f.update({k: d.values[k] for k in VISIBLE_COSTS})
    return f


class Lengths:
    """What the cases say about how long a disruption lasts, given the source's guess and the weeks already gone."""

    def __init__(self, true_lengths, estimates):
        self.true, self.said = np.asarray(true_lengths), np.asarray(estimates)

    def range(self, estimate, weeks_gone):
        """Short, likely and long total length. About 8 in 10 cases lie between the first and the last."""
        fits = self.true > weeks_gone
        if estimate:
            fits &= np.abs(self.said - estimate) <= (0 if estimate <= 6 else 2)
        found = np.sort(self.true[fits if fits.sum() >= 20 else self.true > weeks_gone])
        return tuple(int(found[int(q * (len(found) - 1))]) for q in (0.1, 0.5, 0.9))


def length_vote(d, dis, week, seen, usual, lengths):
    """Gain of all 128 plans over no action, averaged over the three lengths. The likely one counts 40%."""
    done = {}
    for n in set(lengths):
        y = outcomes(*believed(d, dis, week, n, seen, usual), week)
        done[n] = y - y[0]
    return sum(share * done[n] for share, n in zip((0.3, 0.4, 0.3), lengths))


# ---------------------------------------------------------------- what each plan would have achieved
def score(k):
    return k["decision_value"] - HOSPITAL_WEIGHT * k["hard_breach"]


def outcomes(d, dis, week):
    """Score of all 128 plans, in the order of COMBOS.

    If the best plan with actions A, B and C never uses C, it is also the best plan with A and B alone,
    minus the fee for C. That saves most of the 128 runs and gives the same numbers.
    """
    base, out = E.solve_plan(d), {}
    for family in (True, False):
        for combo in sorted((c for c in COMBOS if ("RENEG" in c) == family), key=len, reverse=True):
            if combo in out:
                continue
            plan = E.solve_plan(d, dis, combo, week, base)
            value = score(E.kpis(plan)) + d.fixed_cost(combo)
            used = {"RENEG"} & set(combo) | {l for l in combo if l != "RENEG" and _used(plan, l)}
            for other in COMBOS:
                if used <= set(other) <= set(combo) and other not in out:
                    out[other] = value - d.fixed_cost(other)
    return np.array([out[c] for c in COMBOS])


def _used(plan, lever):
    key = {"OT": "overtime", "XFER": "MOVE"}.get(lever, lever)
    return any(q > 1e-6 for k, q in plan.x.items() if k[0] == key)


# ---------------------------------------------------------------- looking ahead with the twin
def believed(d, dis, week, length, seen, usual):
    """The network and disruption as a planner would type them in: first reports, a guessed length, usual setup times."""
    parts = []
    for (kind, target, size, late), x in zip(seen, [y for y in (dis, dis.also) if y and y.start <= week]):
        known = max(length or USUAL_LENGTH[kind], week - x.start + 1) if week in x.weeks or week <= x.start else x.duration
        parts.append(E.Disruption(kind, x.start, known, size, target, late))
    lev = d.levers.df.copy()
    lev["setup_weeks"] = usual.levers.df["setup_weeks"]
    dd = E.replace(d, levers=E.Table(lev), limits=usual.limits).with_values(alt_setup_weeks=usual.values["alt_setup_weeks"])
    return dd, E.replace(parts[0], also=parts[1]) if len(parts) > 1 else parts[0]


def engine_guess(d, dis, week, estimate, seen, usual):
    """What the version 4 engine advises when a planner types in a sensible guess for everything hidden."""
    dd, guess = believed(d, dis, week, estimate, seen, usual)
    return tuple(E.solve_plan(dd, guess, LEVERS, week, E.solve_plan(dd), choose=True).combo)


def look_ahead(d, dis, week, seen, usual):
    """Quick runs of the twin for a short, a medium and a long disruption, because the true length is unknown.

    They describe what the problem does to ABC and not what it is called. That is what lets the model
    cope with a type of problem it has not met before.
    """
    f, base = {}, None
    for length in LOOK_AHEAD:
        dd, guess = believed(d, dis, week, length, seen, usual)
        base = base or E.solve_plan(dd)
        usual_value = E.kpis(base)["decision_value"]
        nothing = E.solve_plan(dd, guess, (), week, base)
        full = E.solve_plan(dd, guess, LEVERS, week, base)
        k, best = E.kpis(nothing), E.kpis(full)
        name = f"if it lasts {length} weeks: "
        f[name + "loss with no action"] = (usual_value - k["decision_value"]) / 1e5
        f[name + "most that actions can win back"] = (score(best) + full.fixed_cost - score(k)) / 1e5
        f[name + "packs cancelled"] = k["lost"]
        f[name + "hospital packs missed"] = k["hard_breach"]
        for lever in LEVERS:
            f[name + f"use of {lever}"] = E.lever_units(full, lever)
    return f


# ---------------------------------------------------------------- the model
class Advisor:
    """A forest of 200 random trees. Cases that keep landing in the same leaf are treated as similar."""

    def __init__(self, x, y, weight=None):
        from sklearn.ensemble import ExtraTreesRegressor
        self.x, self.gain = np.asarray(x, np.float32), np.asarray(y - y[:, :1], np.float64)    # rupees better than no action
        self.weight = np.ones(len(x)) if weight is None else np.asarray(weight, float)
        # 128 plans move together, so ten summary columns are enough to grow the trees
        centred = self.gain - self.gain.mean(0)
        axes = np.linalg.eigh(centred.T @ centred)[1][:, -10:]
        self.forest = ExtraTreesRegressor(200, min_samples_leaf=5, n_jobs=-1, random_state=0)
        self.forest.fit(self.x, centred @ axes / 1e5, sample_weight=self.weight)
        self.leaf = self.forest.apply(self.x)

    def similar(self, x):
        """One row per situation, one column per learned case: how much that case counts. Each row adds up to 1."""
        out = np.zeros((len(x), len(self.x)), np.float32)
        for mine, theirs in zip(self.forest.apply(np.asarray(x, np.float32)).T, self.leaf.T):
            w = (mine[:, None] == theirs[None]) * self.weight
            out += w / w.sum(1, keepdims=True)
        return out / self.leaf.shape[1]

    def choose(self, x, vote=None):
        """Number of the best plan in COMBOS for each situation. Without `vote` the forest decides alone."""
        value = self.similar(x) @ self.gain
        value = value if vote is None else (value + vote) / 2
        value[:, 0] += MIN_GAIN
        return value.argmax(1)

    def advise(self, features, vote):
        """Every plan for one situation, best first, with what happened to it in the similar cases."""
        w = self.similar([list(features.values())])[0]
        use = w > 0
        w, gain = w[use] / w[use].sum(), self.gain[use]
        value = (w @ gain + vote) / 2
        rows = []
        for i in np.argsort(-value - MIN_GAIN * (np.arange(len(value)) == 0), kind="stable"):
            order = np.argsort(gain[:, i])
            low, high = gain[order, i][np.searchsorted(np.cumsum(w[order]), (0.1, 0.9)).clip(max=len(order) - 1)]
            rows.append(dict(combo=COMBOS[i], expected=float(value[i]), low=float(low), high=float(high),
                             worse=float(w[gain[:, i] < -1000].sum()), better=float(w[gain[:, i] > 1000].sum())))
        return rows, int(use.sum())

    def unusual(self, features, dis=None):
        """Reasons to trust the model less here."""
        names, out = list(features), []
        x, low, high = np.array(list(features.values())), self.x.min(0), self.x.max(0)
        for i in np.flatnonzero((x < low - 1e-3) | (x > high + 1e-3)):
            out.append(f"{names[i]} is {x[i]:.2f}, but the cases it learned from run from {low[i]:.2f} to {high[i]:.2f}")
        if dis is not None and dis.also:
            out.append("two problems at once. The cases it learned from have one problem each")
        return out


def alternatives(rows, how_many=2):
    """The best plan, then the best plan that works without the first one's most important action, and so on."""
    value, out, banned = {r["combo"]: r["expected"] for r in rows}, [], set()
    for _ in range(how_many):
        pick = next((r for r in rows if not banned & set(r["combo"]) and r["combo"] not in [o["combo"] for o in out]), None)
        if pick is None:
            break
        out.append(pick)
        if pick["combo"]:
            banned.add(max(pick["combo"], key=lambda l: value[pick["combo"]] - value[tuple(x for x in pick["combo"] if x != l)]))
    return out


def load_advisor():
    """Learns from the saved cases. It takes a few seconds, so nothing trained has to be stored."""
    z = np.load(CASES_FILE)
    return Advisor(z["train_x"], z["train_y"]), Lengths(z["train_length"], z["train_estimate"])


def report():
    return json.loads(REPORT_FILE.read_text(encoding="utf-8"))
