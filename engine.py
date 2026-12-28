"""Calculation engine of the supply network digital twin.

Everything here is fixed arithmetic. There is no AI and no randomness in this file (the
trained model is in ai.py), so the same inputs always give the same answer. The engine:

  1. plans the normal weeks (baseline)
  2. applies one disruption from its start week onwards, keeping earlier weeks frozen
  3. finds the best feasible plan for each combination of recovery actions
  4. re-checks every plan with separate arithmetic (see reconcile)

"Best feasible plan" is a linear programme: a standard method that searches all plans
that respect stock, capacity and lead time, and picks the one with the highest value.
"""
from __future__ import annotations

import itertools
import math
from collections import defaultdict
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import Bounds, LinearConstraint, linprog, milp
from scipy.sparse import coo_matrix

DATA_FILE = Path(__file__).parent / "data" / "network_data.xlsx"
WEEKS = 12
FG = "FINISHED_PACK"

BREACH_COST = 1_000_000   # makes a hard commitment the last thing the plan gives up
SAFETY_WEIGHT = 0.0003    # gentle nudge to refill safety stock; planning only, never in rupees shown
TOL = 1e-4

SCENARIOS = {
    "shutdown": "Supplier shutdown",
    "shortage": "Material shortage",
    "capacity": "Plant capacity loss",
    "logistics": "Transport delay",
    "surge": "Demand surge",
    "quality": "Quality hold",
    "imbalance": "Stock in the wrong place",
    "cost": "Sudden cost rise",
}


# ---------------------------------------------------------------- inputs
@dataclass(frozen=True)
class Disruption:
    kind: str = "none"
    start: int = 3
    duration: int = 4
    severity: float = 1.0      # 0 to 1: share lost, held or added
    target: str = "CELL"       # material, plant or customer, depending on the kind
    delay_weeks: int = 3       # used by "logistics" only
    also: "Disruption | None" = None    # a second problem at the same time. It must not start before this one

    @property
    def weeks(self):
        if self.kind == "none":
            return range(0)
        return range(self.start, min(self.start + self.duration, WEEKS + 1))

    def hits(self, kinds, target, t):
        """The problems of these kinds that touch this part, plant or customer in week t."""
        return [x for x in (self, self.also) if x and x.kind in kinds and x.target == target and t in x.weeks]

    def cut(self, kinds, target, t):
        """Share lost in week t. Two cuts of 50% leave 25%."""
        return 1 - math.prod(1 - x.severity for x in self.hits(kinds, target, t))


class Column(dict):
    def sum(self):
        return sum(self.values())


class Table:
    """One Excel sheet, read as table.column[row_id]. Much faster than pandas for single values."""

    def __init__(self, df):
        self.df = df
        self.index = list(df.index)
        for col in df.columns:
            setattr(self, col, Column(df[col].to_dict()))


@dataclass
class Data:
    materials: Table
    plants: Table
    inventory: Table
    customers: Table
    levers: Table
    limits: dict
    assumptions: pd.DataFrame
    reasons: pd.DataFrame
    locations: Table
    preparations: Table
    delivery_lanes: Table
    values: dict = field(default_factory=dict)
    prepared: tuple = ()       # preparations already in place before the disruption

    def with_values(self, **changes):
        return replace(self, values={**self.values, **changes})

    def case(self, which):
        return self.with_values(**self.assumptions[which].to_dict())

    @property
    def pack_cost(self):
        m = self.materials
        return float(sum(m.unit_cost[k] * m.qty_per_pack[k] for k in m.index) + self.values["conversion_cost_per_pack"])

    def margin(self, customer):
        return (self.customers.price[customer] - self.pack_cost) * self.values["margin_multiplier"]

    def price(self, customer):
        return self.pack_cost + self.margin(customer)

    def penalty(self, customer):
        return self.customers.late_penalty_per_unit_week[customer] * self.values["penalty_multiplier"]

    def cancel_cost(self, customer, late=None):
        """Rupees paid out when an order is cancelled: late penalties, then the charge."""
        c = self.customers
        return ((c.max_wait_weeks[customer] * self.penalty(customer) if late is None else late)
                + c.cancellation_charge_per_unit[customer] * self.values["penalty_multiplier"])

    def is_hard(self, customer):
        return str(self.customers.commitment[customer]).lower().startswith("hard")

    def fixed_cost(self, combo):
        paid = {"BACKUP": "ALT", "FLEX": "RENEG"}    # already paid for in advance
        done = {paid.get(p) for p in self.prepared}
        return float(sum(self.levers.fixed_cost[l] for l in combo if l not in done) * self.values["fixed_cost_multiplier"])

    def prepare(self, names):
        """The same network with some preparations in place before week 1."""
        extra = sum(self.preparations.extra_cells[p] for p in names)
        df = self.inventory.df.copy()
        df["opening_stock"] = df["opening_stock"].astype(float)
        df.loc["CELL", "opening_stock"] += extra
        return replace(self, inventory=Table(df), prepared=tuple(names))

    def preparation_cost(self, names):
        """Rupees spent before anything happens, and spent even if nothing ever does."""
        out, m = {}, self.values["fixed_cost_multiplier"]
        for p in names:
            stock = self.preparations.extra_cells[p] * self.materials.unit_cost["CELL"] * self.values["holding_rate"] * WEEKS / 52
            fee = {"BACKUP": self.levers.fixed_cost["ALT"], "FLEX": 2 * self.levers.fixed_cost["RENEG"]}.get(p, 0)
            out[p] = float(stock + fee * m)
        return out

    def extra_cost(self, action, m):
        """Extra rupees per part. Freight is paid by weight, price premiums by part cost."""
        v = self.values
        if action in ("ALT", "SUB"):
            return v["alt_premium_pct" if action == "ALT" else "sub_premium_pct"] * self.materials.unit_cost[m]
        return v["air_cost_per_kg" if action == "FAST" else "road_cost_per_kg"] * self.materials.weight_kg[m]

    def setup_weeks(self, lever):
        if lever == "ALT" and "BACKUP" in self.prepared:
            return 0
        if lever == "RENEG" and "FLEX" in self.prepared:
            return 0
        return int(self.values["alt_setup_weeks"] if lever == "ALT" else self.levers.setup_weeks[lever])


def load_data(path=DATA_FILE):
    s = pd.read_excel(path, sheet_name=None)
    a = s["assumptions"].set_index("key")
    data = Data(
        materials=Table(s["materials"].set_index("material_id")),
        plants=Table(s["plants"].set_index("plant_id")),
        inventory=Table(s["inventory"].set_index("item_id")),
        customers=Table(s["customers"].set_index("customer_id")),
        levers=Table(s["levers"].set_index("lever_id")),
        limits={(r.lever_id, r.material_id): r.max_units_per_week for r in s["lever_limits"].itertuples()},
        assumptions=a, reasons=s["reasons"], locations=Table(s["locations"].set_index("location_id")),
        preparations=Table(s["preparations"].set_index("preparation_id")),
        delivery_lanes=Table(s["delivery_lanes"].set_index("lane_id")), values=a["base"].to_dict())
    problems = validate(data)
    if problems:
        raise ValueError("Please fix the Excel file:\n- " + "\n- ".join(problems))
    return data


def validate(d):
    out = []
    checks = [("materials", d.materials, ["qty_per_pack", "unit_cost", "weight_kg", "supplier_capacity_per_week",
                                         "lane_capacity_per_week", "transit_weeks"]),
              ("plants", d.plants, ["capacity_per_week", "overtime_capacity_per_week", "opening_stock_share"]),
              ("inventory", d.inventory, ["opening_stock", "reserve_hub_stock"]),
              ("customers", d.customers, ["demand_per_week", "price", "max_wait_weeks"]),
              ("assumptions", d.assumptions, ["low", "base", "high"])]
    for sheet, table, cols in checks:
        df = table.df if isinstance(table, Table) else table
        for col in cols:
            nums = pd.to_numeric(df[col], errors="coerce")
            for key in df.index[nums.isna() | (nums < 0)]:
                out.append(f"sheet '{sheet}', row {key}, column '{col}' must be a number that is zero or more")
    if not out and abs(d.plants.opening_stock_share.sum() - 1) > 1e-6:
        out.append("sheet 'plants': opening_stock_share must add up to 1")
    return out


# ---------------------------------------------------------------- linear programme helper
class Model:
    def __init__(self):
        self.cost, self.upper, self.index = [], [], {}
        self.rows = {"eq": [], "ub": []}
        self.names = {"eq": [], "ub": []}

    def var(self, key, cost=0.0, upper=None):
        self.index[key] = len(self.cost)
        self.cost.append(cost)
        self.upper.append(upper)

    def add(self, kind, name, terms, rhs):
        """terms is a list of (key, coefficient); keys that do not exist are ignored."""
        self.rows[kind].append(([(self.index[k], v) for k, v in terms if k in self.index], rhs))
        self.names[kind].append(name)

    def _matrix(self, kind):
        r, c, v, b = [], [], [], []
        for i, (terms, rhs) in enumerate(self.rows[kind]):
            b.append(rhs)
            for j, val in terms:
                r.append(i), c.append(j), v.append(val)
        return coo_matrix((v, (r, c)), shape=(len(b), len(self.cost))).tocsr(), np.array(b, float)

    def solve(self, fixed=None, switches=()):
        bounds = [[0, u] for u in self.upper]
        for key, val in (fixed or {}).items():
            if key in self.index:
                bounds[self.index[key]] = [val, val]
        A, b = self._matrix("eq")
        G, h = self._matrix("ub")
        if switches:    # some decisions are yes/no, so use the whole-number version of the solver
            whole = np.zeros(len(self.cost))
            whole[[self.index[k] for k in switches]] = 1
            res = milp(self.cost, integrality=whole, options={"mip_rel_gap": 1e-6},
                       bounds=Bounds([lo for lo, _ in bounds], [np.inf if u is None else u for _, u in bounds]),
                       constraints=[LinearConstraint(A, b, b), LinearConstraint(G, -np.inf, h)])
            if res.status != 0:
                raise RuntimeError(f"No feasible plan was found: {res.message}")
            return {k: float(res.x[i]) for k, i in self.index.items()}, {}
        res = linprog(self.cost, A_ub=G, b_ub=h, A_eq=A, b_eq=b, bounds=bounds, method="highs")
        if res.status != 0:
            raise RuntimeError(f"No feasible plan was found: {res.message}")
        x = {k: (0.0 if abs(res.x[i]) < 1e-7 else float(res.x[i])) for k, i in self.index.items()}
        duals = {n: -float(m) for n, m in zip(self.names["ub"], res.ineqlin.marginals)}
        return x, duals


# ---------------------------------------------------------------- the network plan
@dataclass
class Plan:
    data: Data
    disruption: Disruption
    combo: tuple
    decision_week: int
    x: dict
    duals: dict
    demand: dict
    fixed_cost: float

    def get(self, *key):
        return self.x.get(key, 0.0)


def takes_substitute(d, customer):
    return str(d.customers.accepts_substitute[customer]).strip().lower() == "yes"


def demand_table(d, dis):
    out = {}
    for c in d.customers.index:
        for t in range(1, WEEKS + 1):
            up = sum(x.severity for x in dis.hits(("surge",), c, t))
            out[c, t] = float(d.customers.demand_per_week[c] * (1 + up))
    return out


def arrival_week(d, dis, m, ship_week):
    """Normal route only. A transport delay catches anything due to land in its window."""
    due = ship_week + int(d.materials.transit_weeks[m])
    return due + max((x.delay_weeks for x in dis.hits(("logistics",), m, due)), default=0)


def pipeline(d, m, p, ship_week):
    """Parts already on the way when week 1 opens: one normal week of supply per week."""
    return float(d.customers.demand_per_week.sum() * d.materials.qty_per_pack[m] * d.plants.opening_stock_share[p])


def solve_plan(d, dis=Disruption(), combo=(), decision_week=None, frozen=None, choose=False, asap=False):
    """Best feasible plan. `frozen` is the baseline plan whose early weeks are locked.

    With choose=True the solver also picks which of the actions in `combo` to start.
    With asap=True it treats all customers alike and builds as early as it can, which is
    how a team without a planning tool would react. The simple rules start from that.
    """
    combo = tuple(sorted(combo))
    optional = [l for l in combo if l != "RENEG"]
    T = range(1, WEEKS + 1)
    mats, plants, custs = list(d.materials.index), list(d.plants.index), list(d.customers.index)
    v = d.values
    decide = decision_week or dis.start
    ready = {l: decide + d.setup_weeks(l) for l in combo}
    demand = demand_table(d, dis)
    M = Model()
    cost = d.materials.unit_cost

    # --- decisions: buying, moving, building
    for t in T:
        for p in plants:
            for m in mats:
                rise = 0 if asap else cost_rise(d, dis, m, t)    # a team without a tool keeps ordering as usual
                M.var(("ship", m, p, t), cost=rise)
                M.var(("stock", m, p, t), cost=1e-3)
                M.var(("short", m, p, t), cost=SAFETY_WEIGHT * cost[m])
                if "ALT" in combo and t >= ready["ALT"] and ("ALT", m) in d.limits:
                    M.var(("ALT", m, p, t), cost=d.extra_cost("ALT", m))
                if "FAST" in combo and t >= ready["FAST"] and ("FAST", m) in d.limits:
                    M.var(("FAST", m, p, t), cost=d.extra_cost("FAST", m) + rise)
                if "HUB" in combo and t >= ready["HUB"]:
                    M.var(("HUB", m, p, t), cost=d.extra_cost("HUB", m))
                if "XFER" in combo and t >= ready["XFER"]:
                    M.var(("MOVE", m, p, t), cost=d.extra_cost("MOVE", m))
            if "SUB" in combo and t >= ready["SUB"]:
                M.var(("SUB", p, t), cost=d.extra_cost("SUB", "CELL"))
            M.var(("offshare", p, t), cost=0.01)
            M.var(("substock", p, t), cost=1e-4)
            M.var(("make", "std", p, t), cost=1e-3)
            M.var(("make", "sub", p, t), cost=1e-3)
            ot_ready = "OT" in combo and t >= ready["OT"]
            M.var(("overtime", p, t), cost=v["overtime_cost_per_pack"],
                  upper=float(d.plants.overtime_capacity_per_week[p]) if ot_ready else 0)
        for g in ("std", "sub"):
            M.var(("fg", g, t), cost=1e-3)
        M.var(("fgshort", t), cost=SAFETY_WEIGHT * d.pack_cost)

    # --- decisions: who gets packs, and when
    for c in custs:
        for o in T:
            wait, late_cost, discount = order_terms(d, combo, decide, c, o)
            for t in range(o, min(WEEKS, o + wait) + 1):
                value = d.margin(c) - late_cost * (t - o) - (discount + 0.5) * (t > o)   # ties go to on-time
                if asap:
                    value = d.pack_cost - 1000 * (t - o) - 200 * t
                M.var(("deliver", "std", c, o, t), cost=-value)
                if takes_substitute(d, c):
                    M.var(("deliver", "sub", c, o, t), cost=-value)
            if asap:
                M.var(("lost", c, o))
            elif d.is_hard(c):
                M.var(("lost", c, o), cost=BREACH_COST)
            else:
                M.var(("lost", c, o), cost=d.cancel_cost(c, wait * late_cost) + d.customers.strategic_value_per_unit[c])
            if o + wait > WEEKS:
                M.var(("open", c, o), cost=late_cost * (WEEKS - o + 1))
            M.add("eq", ("order", c, o),
                  [(("deliver", g, c, o, t), 1) for g in ("std", "sub") for t in range(o, WEEKS + 1)]
                  + [(("lost", c, o), 1), (("open", c, o), 1)], demand[c, o])

    # --- rules: suppliers and lanes
    for t in T:
        for m in mats:
            cut = dis.cut(("shutdown", "shortage"), m, t)
            cap = d.materials.supplier_capacity_per_week[m] * (1 - cut)
            M.add("ub", ("Supplier capacity", m, t),
                  [((k, m, p, t), 1) for k in ("ship", "FAST") for p in plants], cap)
            M.add("ub", ("Lane capacity", m, t), [(("ship", m, p, t), 1) for p in plants],
                  d.materials.lane_capacity_per_week[m])
            for l in ("ALT", "FAST"):
                if (l, m) in d.limits:
                    M.add("ub", (f"{d.levers.name[l]} capacity", m, t),
                          [((l, m, p, t), 1) for p in plants], d.limits[l, m])
        M.add("ub", ("Substitute cell capacity", "CELL", t), [(("SUB", p, t), 1) for p in plants],
              d.limits["SUB", "CELL"])
        for p in plants:
            cut = dis.cut(("capacity",), p, t)
            M.add("ub", ("Plant capacity", p, t),
                  [(("make", "std", p, t), 1), (("make", "sub", p, t), 1), (("overtime", p, t), -1)],
                  d.plants.capacity_per_week[p] * (1 - cut))
    for m in mats:
        M.add("ub", ("Reserve stock", m, 0), [(("HUB", m, p, t), 1) for p in plants for t in T],
              d.inventory.reserve_hub_stock[m])

    # --- tidy-up: when nothing else matters, split the work between plants in the usual ratio
    for t in T:
        for p in plants:
            for sign in (1, -1):
                share = d.plants.opening_stock_share[p]
                M.add("ub", ("usual split", p, sign, t),
                      [(("make", g, q, t), sign * ((q == p) - share)) for g in ("std", "sub") for q in plants]
                      + [(("offshare", p, t), -1)], 0)

    # --- rules: parts stock at each plant (last week + arrivals - used = this week)
    for m in mats:
        for p in plants:
            open_stock = float(d.inventory.opening_stock[m] * d.plants.opening_stock_share[p])
            for t in T:
                terms, rhs = [(("stock", m, p, t), 1), (("stock", m, p, t - 1), -1)], 0.0
                if t == 1:
                    rhs += open_stock
                a_terms, a_const = _arrivals(d, dis, m, p, t)
                terms += [(k, -q) for k, q in a_terms]
                rhs += a_const
                for l in ("ALT", "FAST", "HUB"):
                    lag = int(d.levers.transit_weeks[l])
                    terms.append(((l, m, p, t - lag), -1))
                for q in plants:
                    if q != p:   # MOVE is labelled by the plant it leaves
                        terms.append((("MOVE", m, q, t - 1), -1))
                terms.append((("MOVE", m, p, t), 1))
                per_pack = float(d.materials.qty_per_pack[m])
                terms.append((("make", "std", p, t), per_pack))
                if m != "CELL":
                    terms.append((("make", "sub", p, t), per_pack))
                M.add("eq", ("parts", m, p, t), terms, rhs)
                M.add("ub", ("Safety stock", m, p, t), [(("stock", m, p, t), -1), (("short", m, p, t), -1)],
                      -open_stock)
                for hold in dis.hits(("quality",), m, t):
                    # stock on hold is still on the books but cannot be used until release
                    held = hold.severity
                    a_all, const = [(("stock", m, p, hold.start - 1), held)], 0.0
                    if hold.start == 1:
                        const += held * open_stock
                    for s in range(hold.start, t + 1):
                        at, ac = _arrivals(d, dis, m, p, s)
                        a_all += [(k, held * q) for k, q in at]
                        const += held * ac
                    M.add("ub", ("Quality hold", m, p, t),
                          a_all + [(("stock", m, p, t), -1)], -const)
    for p in plants:
        lag = int(d.levers.transit_weeks["SUB"])
        for t in T:
            M.add("eq", ("subparts", p, t),
                  [(("substock", p, t), 1), (("substock", p, t - 1), -1), (("SUB", p, t - lag), -1),
                   (("make", "sub", p, t), float(d.materials.qty_per_pack["CELL"]))], 0.0)

    # --- rules: finished packs
    fg0 = float(d.inventory.opening_stock[FG])
    for t in T:
        for g in ("std", "sub"):
            M.add("eq", ("finished", g, t),
                  [(("fg", g, t), 1), (("fg", g, t - 1), -1)]
                  + [(("make", g, p, t), -1) for p in plants]
                  + [(("deliver", g, c, o, t), 1) for c in custs for o in T],
                  fg0 if t == 1 and g == "std" else 0.0)
        M.add("ub", ("Safety stock", FG, "", t), [(("fg", g, t), -1) for g in ("std", "sub")] + [(("fgshort", t), -1)],
              -fg0)

    lock = {}
    if frozen is not None:
        lock = {k: val for k, val in frozen.x.items() if _week_decided(k) < dis.start}
    if choose:
        for l in optional:
            M.var(("start", l), cost=d.fixed_cost((l,)), upper=1)
            for k in list(M.index):
                if k[0] == {"OT": "overtime", "XFER": "MOVE"}.get(l, l):
                    M.add("ub", ("switch",) + k, [(k, 1), (("start", l), -_largest_use(d, k))], 0)
        picked, _ = M.solve(lock, switches=[("start", l) for l in optional])
        chosen = [l for l in combo if l not in optional or picked[("start", l)] > 0.5]
        best = solve_plan(d, dis, chosen, decision_week, frozen)
        if "RENEG" in combo:   # new terms change the orders themselves, so try with and without them
            other = solve_plan(d, dis, optional, decision_week, frozen, choose=True)
            best = max((other, best), key=lambda p: rank_key({**kpis(p), "combo": p.combo}))
        return best
    x, duals = M.solve(lock)
    return Plan(d, dis, combo, decide, x, duals, demand, d.fixed_cost(combo))


def cost_rise(d, dis, m, t):
    """Extra rupees per part bought from the main supplier during a sudden cost rise."""
    return sum(x.severity for x in dis.hits(("cost",), m, t)) * d.materials.unit_cost[m]


def delivery_days(d):
    """Days by road from each plant to each customer, rounded up. The model needs 7 or fewer."""
    t = d.delivery_lanes
    return pd.DataFrame([dict(plant=t.plant_id[i], customer=t.customer_id[i], km=t.road_km[i],
                              days=math.ceil(t.road_km[i] / d.values["truck_km_per_day"])) for i in t.index])


def order_terms(d, combo, decide, c, o):
    """(weeks the customer waits, penalty per week late, discount per late pack) for one order."""
    k = d.customers
    if "RENEG" in combo and o >= decide + d.setup_weeks("RENEG") and k.renegotiated_wait_weeks[c] > k.max_wait_weeks[c]:
        return int(k.renegotiated_wait_weeks[c]), d.penalty(c) * k.renegotiated_penalty_share[c], float(k.concession_per_late_unit[c])
    return int(k.max_wait_weeks[c]), d.penalty(c), 0.0


def _largest_use(d, key):
    """A ceiling on one weekly quantity of a recovery action."""
    if key[0] == "overtime":
        return float(d.plants.overtime_capacity_per_week[key[1]])
    if key[0] == "SUB":
        return float(d.limits["SUB", "CELL"])
    if key[0] == "HUB":
        return float(d.inventory.reserve_hub_stock[key[1]])
    if key[0] == "MOVE":
        return float(d.plants.capacity_per_week.sum() * d.materials.qty_per_pack[key[1]] * 2)
    return float(d.limits[key[0], key[1]])


def _arrivals(d, dis, m, p, t):
    """Normal-route parts landing at plant p in week t: (decision terms, fixed pipeline)."""
    terms, const = [], 0.0
    shares = {p: 1.0}
    for x in (y for q in d.plants.index for y in dis.hits(("imbalance",), q, t)):    # part of the target plant's parts land at the other plants
        others = [q for q in d.plants.index if q != x.target]
        shares = {p: 1 - x.severity} if p == x.target else {p: 1.0, x.target: x.severity / len(others)}
    for s in range(1 - int(d.materials.transit_weeks[m]), WEEKS + 1):
        if arrival_week(d, dis, m, s) == t:
            for q, share in shares.items():
                if s >= 1:
                    terms.append((("ship", m, q, s), share))
                else:
                    const += share * pipeline(d, m, q, s)
    return terms, const


def _week_decided(key):
    if key[0] in ("lost", "open"):
        return WEEKS + 1       # known only later, so never frozen
    return key[-1]


# ---------------------------------------------------------------- results
def deliveries(plan):
    """One row per customer order: what was asked, delivered on time, late, cancelled, still open."""
    d, rows = plan.data, []
    for (c, o), want in plan.demand.items():
        got = defaultdict(float)
        for k, q in plan.x.items():
            if k[0] == "deliver" and k[2] == c and k[3] == o and q > 0:
                got[k[4]] += q
        rows.append(_order_row(d, c, o, want, got, plan.get("lost", c, o), order_terms(d, plan.combo, plan.decision_week, c, o)))
    return pd.DataFrame(rows)


def _order_row(d, c, o, want, got, lost, terms):
    wait, late_cost, discount = terms
    on_time = got.get(o, 0.0)
    total = sum(got.values())
    open_end = max(want - total - lost, 0.0)
    penalty = (sum(q * (t - o) for t, q in got.items()) * late_cost + open_end * (WEEKS - o + 1) * late_cost
               + lost * d.cancel_cost(c, wait * late_cost))
    if d.is_hard(c):
        open_end = 0.0 if open_end < TOL else open_end
    return dict(customer=c, week=o, demand=want, on_time=on_time, late=total - on_time, lost=lost,
                open_end=open_end, delivered=total, revenue=total * d.price(c), margin=total * d.margin(c),
                penalty=penalty, revenue_at_risk=(want - on_time) * d.price(c),
                revenue_lost=lost * d.price(c), strategic_loss=lost * d.customers.strategic_value_per_unit[c], by_week=dict(got), discount=(total - on_time) * discount)


def recovery_cost(plan, orders=None):
    """Extra money spent on recovery actions, by action."""
    d, v = plan.data, plan.data.values
    out = {l: d.fixed_cost((l,)) for l in plan.combo}
    if "RENEG" in out:
        out["RENEG"] += float((deliveries(plan) if orders is None else orders).discount.sum())
    for k, q in plan.x.items():
        if q <= 0:
            continue
        if k[0] in ("ALT", "FAST", "HUB"):
            out[k[0]] += q * d.extra_cost(k[0], k[1])
        elif k[0] == "SUB":
            out["SUB"] += q * d.extra_cost("SUB", "CELL")
        elif k[0] == "MOVE":
            out["XFER"] += q * d.extra_cost("MOVE", k[1])
        elif k[0] == "overtime":
            out["OT"] += q * v["overtime_cost_per_pack"]
    return out


def extra_part_cost(plan):
    """Rupees added to the parts bill by a sudden cost rise."""
    return sum(q * cost_rise(plan.data, plan.disruption, k[1], k[3]) for k, q in plan.x.items() if k[0] in ("ship", "FAST"))


def summarise(orders, cost_total, part_cost=0.0):
    s = orders[["demand", "on_time", "late", "lost", "open_end", "delivered", "revenue", "margin", "penalty",
                "revenue_at_risk", "revenue_lost", "strategic_loss"]].sum().to_dict()
    hard = orders[orders.hard]
    s["hard_breach"] = float((hard.demand - hard.on_time).sum())
    s["recovery_cost"] = cost_total
    s["part_cost"] = part_cost
    s["contribution"] = s["margin"] - s["penalty"] - part_cost
    s["net"] = s["contribution"] - cost_total
    s["decision_value"] = s["net"] - s["strategic_loss"]
    s["service"] = s["on_time"] / s["demand"]
    s["fill"] = s["delivered"] / s["demand"]
    return s


def kpis(plan, orders=None):
    orders = deliveries(plan) if orders is None else orders
    orders = orders.assign(hard=[plan.data.is_hard(c) for c in orders.customer])
    return summarise(orders, sum(recovery_cost(plan, orders).values()), extra_part_cost(plan))


# ---------------------------------------------------------------- simple rules to beat
def simple_rule(plan, rule):
    """Share out the SAME weekly packs as `plan` with a simple rule. Returns order rows.

    "pro_rata": everyone gets the same percentage of what they are owed.
    "fcfs":     oldest order first; within a week, in the order the customers usually order.
    """
    d, T = plan.data, range(1, WEEKS + 1)
    owed, got, lost = dict(plan.demand), defaultdict(lambda: defaultdict(float)), defaultdict(float)
    have = {"std": float(d.inventory.opening_stock[FG]), "sub": 0.0}
    rank = d.customers.order_arrival_rank
    terms = {(c, o): order_terms(d, plan.combo, plan.decision_week, c, o) for c, o in owed}
    for t in T:
        for g in have:
            have[g] += sum(plan.get("make", g, p, t) for p in d.plants.index)
        live = [(c, o) for (c, o), q in owed.items()
                if q > 1e-9 and o <= t <= o + terms[c, o][0]]
        for g in ("sub", "std"):    # only some customers accept the substitute grade
            ok = [k for k in live if g == "std" or takes_substitute(d, k[0])]
            need = sum(owed[k] for k in ok)
            if rule == "pro_rata":
                share = min(1.0, have[g] / need) if need > 0 else 0
                gives = [(k, owed[k] * share) for k in ok]
            else:
                gives, left = [], have[g]
                for k in sorted(ok, key=lambda k: (k[1], rank[k[0]])):
                    q = min(owed[k], left)
                    gives.append((k, q))
                    left -= q
            for k, q in gives:
                owed[k] -= q
                have[g] -= q
                got[k][t] += q
        for (c, o) in live:
            if t == o + terms[c, o][0]:
                lost[c, o], owed[c, o] = owed[c, o], 0.0
    return pd.DataFrame([_order_row(d, c, o, want, got[c, o], lost[c, o], terms[c, o])
                         for (c, o), want in plan.demand.items()])


def best_simple_rule(d, dis, combo, decision_week, frozen, rule, plan):
    """Give a simple rule its best chance, with the same recovery actions as `plan`.

    It may build as early as possible or copy the plan's own build timing.
    Whichever is worth more is used, so the comparison is never tilted in our favour.
    """
    early = solve_plan(d, dis, combo, decision_week, frozen, asap=True)
    # Doing nothing about a price rise means ordering as usual, not cutting orders as the plan may do.
    plans = (early,) if plan.disruption.kind == "cost" and not combo else (early, plan)
    tries = [(p, simple_rule(p, rule)) for p in plans]
    return max(tries, key=lambda pair: kpis(*pair)["decision_value"])


def split_one_week(d, available, promised, rule):
    """The small hand-check: share `available` packs once. Used on the Proof page."""
    total = sum(promised.values())
    if rule == "pro_rata":
        return {c: q * min(1, available / total) for c, q in promised.items()}
    out, left = {}, available
    worth = {c: d.margin(c) + d.cancel_cost(c) + d.customers.strategic_value_per_unit[c]
             + (BREACH_COST if d.is_hard(c) else 0) for c in promised}
    for c in sorted(promised, key=worth.get, reverse=True):
        out[c] = min(promised[c], left)
        left -= out[c]
    return out


# ---------------------------------------------------------------- comparing options
def all_combos(d):
    ids = list(d.levers.index)
    return [c for n in range(len(ids) + 1) for c in itertools.combinations(ids, n)]


def combo_name(d, combo):
    return " + ".join(d.levers.name[l] for l in combo) if combo else "No recovery action"


def rank_key(row):
    """Hard commitments come first, then value. Never on margin alone."""
    return (-round(row["hard_breach"], 2), round(row["decision_value"]), -len(row["combo"]))


def evaluate_all(d, dis, decision_week, frozen, combos=None):
    rows, plans = [], {}
    for combo in combos or all_combos(d):
        plan = solve_plan(d, dis, combo, decision_week, frozen)
        plans[plan.combo] = plan
        used = {l: lever_units(plan, l) for l in plan.combo}
        rows.append(dict(combo=plan.combo, name=combo_name(d, plan.combo), **kpis(plan),
                         unused=[l for l, q in used.items() if q < 0.5]))
    df = pd.DataFrame(rows)
    order = sorted(range(len(df)), key=lambda i: rank_key(df.iloc[i]), reverse=True)
    return df.iloc[order].reset_index(drop=True), plans


def lever_units(plan, lever):
    """Units the action actually lands or builds inside the horizon."""
    if lever == "RENEG":
        return float(_renegotiated(plan).late.sum())
    if lever in ("OT", "XFER"):
        key, lag = ("overtime", 0) if lever == "OT" else ("MOVE", 1)
        return sum(q for k, q in plan.x.items() if k[0] == key and k[-1] + lag <= WEEKS)
    lag = int(plan.data.levers.transit_weeks[lever])
    return sum(q for k, q in plan.x.items() if k[0] == lever and k[-1] + lag <= WEEKS)


def first_arrival(plan, lever):
    if lever == "RENEG":
        weeks = [int(r.week) for r in _renegotiated(plan).itertuples() if r.late > 0.5]
        return min(weeks) if weeks else None
    lag, key = int(plan.data.levers.transit_weeks[lever]), {"OT": "overtime", "XFER": "MOVE"}.get(lever, lever)
    weeks = [k[-1] + lag for k, q in plan.x.items() if q > 0.5 and k[0] == key]
    return min(weeks) if weeks else None


def _renegotiated(plan):
    """Orders that fall under the new delivery terms."""
    d, o = plan.data, deliveries(plan)
    k, ready = d.customers, plan.decision_week + d.setup_weeks("RENEG")
    return o[[w >= ready and k.renegotiated_wait_weeks[c] > k.max_wait_weeks[c] for w, c in zip(o.week, o.customer)]]


def renegotiation_scores(d):
    """Who could be asked to wait? Each point runs from 0 (do not ask) to 5 (easy to ask). Margin is not used."""
    k, rows = d.customers, []
    top = lambda col: max(col.values()) or 1
    legal = {"hard": 0, "soft": 2, "strategic": 4, "commercial": 5}
    for c in k.index:
        kind = str(k.commitment[c]).split()[0].lower()
        points = {"Legal exposure": legal.get(kind, 3),
                  "Penalty": 5 * (1 - k.late_penalty_per_unit_week[c] / top(k.late_penalty_per_unit_week)),
                  "Strategic value": 5 * (1 - k.strategic_value_per_unit[c] / top(k.strategic_value_per_unit)),
                  "Customer impact": 5 * (1 - k.cancellation_charge_per_unit[c] / top(k.cancellation_charge_per_unit)),
                  "Extra weeks agreed": min(5.0, 2.5 * (k.renegotiated_wait_weeks[c] - k.max_wait_weeks[c]))}
        score = sum(points.values()) / len(points)
        extra = k.renegotiated_wait_weeks[c] > k.max_wait_weeks[c]
        rows.append({"customer": c, **points, "score": 0.0 if d.is_hard(c) else score,
                     "verdict": "Never ask. Hard commitment" if d.is_hard(c) else "No need. Already flexible" if not extra
                     else "Can be asked, with senior approval" if score >= 3 else "Last resort, with senior approval"})
    return pd.DataFrame(rows)


def prepare_options(d, dis, decision_week):
    """Best plan for every set of preparations. Value is after both recovery and preparation cost."""
    ids, rows = d.preparations.index, []
    for size in range(len(ids) + 1):
        for names in itertools.combinations(ids, size):
            dd = d.prepare(names)
            plan = solve_plan(dd, dis, tuple(dd.levers.index), decision_week, solve_plan(dd), choose=True)
            k, cost = kpis(plan), sum(d.preparation_cost(names).values())
            rows.append(dict(prepared=names, combo=plan.combo, preparation_cost=cost, value=k["net"] - cost,
                             rank=k["decision_value"] - cost, **{x: k[x] for x in (
                                 "service", "revenue_at_risk", "revenue_lost", "hard_breach", "recovery_cost", "lost")}))
    return pd.DataFrame(rows).sort_values(["hard_breach", "rank"], ascending=[True, False]).reset_index(drop=True)


def sensitivity(d, dis, decision_week, recommended):
    """Re-run all combinations at low and high values and see whether the advice changes."""
    keys = ["air_cost_per_kg", "alt_premium_pct", "penalty_multiplier", "margin_multiplier",
            "alt_setup_weeks", "fixed_cost_multiplier", "sub_premium_pct", "overtime_cost_per_pack"]
    cases = [("All assumptions", side, d.case(side)) for side in ("low", "high")]
    cases += [(d.assumptions.assumption[k], side, d.with_values(**{k: d.assumptions[side][k]}))
              for k in keys for side in ("low", "high")]
    rows = []
    for label, side, dd in cases:
        base = solve_plan(dd)
        best_plan = solve_plan(dd, dis, tuple(dd.levers.index), decision_week, base, choose=True)
        ours_plan = solve_plan(dd, dis, recommended, decision_week, base)
        best, ours = kpis(best_plan), kpis(ours_plan)
        gap = max(best["decision_value"] - ours["decision_value"], 0.0)
        same = set(best_plan.combo) == set(recommended) or gap < 1000
        rows.append(dict(assumption=label, case=side, same=same,
                         best=combo_name(dd, tuple(recommended) if same else best_plan.combo),
                         best_net=best["net"], our_net=ours["net"], hard_breach=ours["hard_breach"], regret=gap))
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- week-by-week views
def weekly(plan, orders=None):
    """Network state by week, for charts and the map."""
    d, rows = plan.data, []
    orders = deliveries(plan) if orders is None else orders
    for t in range(1, WEEKS + 1):
        r = {"week": t}
        for m in d.materials.index:
            r[f"stock_{m}"] = sum(plan.get("stock", m, p, t) for p in d.plants.index)
            r[f"arrive_{m}"] = sum(sum(plan.x.get(k, 0) * q for k, q in a) + c
                                   for a, c in (_arrivals(d, plan.disruption, m, p, t) for p in d.plants.index))
            r[f"extra_{m}"] = sum(plan.get(l, m, p, t - int(d.levers.transit_weeks[l]))
                                  for l in ("ALT", "FAST", "HUB") for p in d.plants.index)
            r[f"ship_{m}"] = sum(plan.get(k, m, p, t) for k in ("ship", "FAST") for p in d.plants.index)
        r["extra_CELL"] += sum(plan.get("SUB", p, t - int(d.levers.transit_weeks["SUB"])) for p in d.plants.index)
        for p in d.plants.index:
            r[f"make_{p}"] = plan.get("make", "std", p, t) + plan.get("make", "sub", p, t)
        r["fg"] = plan.get("fg", "std", t) + plan.get("fg", "sub", t)
        now = orders[orders.week == t].set_index("customer")
        for c in d.customers.index:
            r[f"service_{c}"] = now.on_time[c] / now.demand[c] if now.demand[c] else 1.0
        r["demand"] = now.demand.sum()
        r["on_time"] = now.on_time.sum()
        rows.append(r)
    return pd.DataFrame(rows).set_index("week")


LIMIT_NAMES = {"Safety stock"}


def binding_limits(plan):
    """Limits that are full AND worth money to relax by one unit."""
    d = plan.data
    names = {**d.materials.name, **d.plants.name}
    rows = [dict(limit=n[0], where=names.get(n[1], n[1]) + (f", {names[n[2]]}" if len(n) == 4 and n[2] else ""),
                 week=n[-1] or None, value=val)
            for n, val in plan.duals.items()
            if val > 1 and n[0] not in LIMIT_NAMES and not (n[-1] and n[-1] < plan.disruption.start)]
    return pd.DataFrame(rows, columns=["limit", "where", "week", "value"])


def supply_vs_need(plan):
    """Timing or total? Parts available over the whole horizon against parts needed."""
    d, need, rows = plan.data, sum(plan.demand.values()), []
    for m in d.materials.index:
        opening = d.inventory.opening_stock[m]
        capacity_in = 0.0
        for s in range(1 - int(d.materials.transit_weeks[m]), WEEKS + 1):
            if arrival_week(d, plan.disruption, m, s) <= WEEKS:
                if s < 1:
                    capacity_in += sum(pipeline(d, m, p, s) for p in d.plants.index)
                else:
                    dis = plan.disruption
                    cut = dis.cut(("shutdown", "shortage"), m, s)
                    capacity_in += min(d.materials.supplier_capacity_per_week[m] * (1 - cut),
                                       d.materials.lane_capacity_per_week[m])
        per = d.materials.qty_per_pack[m]
        ship = [sum(plan.get("ship", m, p, t) for p in d.plants.index) for t in range(1, WEEKS + 1)]
        rows.append({"material": d.materials.name[m], "need": need * per,
                     "from_finished": d.inventory.opening_stock[FG] * per,
                     "opening": opening, "max_arrivals": capacity_in,
                     "gap": max(need * per - d.inventory.opening_stock[FG] * per - opening - capacity_in, 0),
                     "peak_lane_use": max(ship) / d.materials.lane_capacity_per_week[m]})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- KPI list
def kpi_values(plan, orders, base, base_orders, no_action, best_net, rules=None):
    """The 12 KPIs as rows of (number, KPI, measure, value, unit, formula, worked calculation).

    no_action: results with no recovery action and an equal split.
    best_net:  highest value any split could reach with the same recovery actions.
    rules:     results of the simple rules with the same recovery actions, when they were run.
    """
    d, k, w = plan.data, kpis(plan, orders), weekly(plan, orders)
    dis, T = plan.disruption, range(1, WEEKS + 1)
    n = "{:,.0f}".format
    custs = d.customers.index
    want, on_time = k["demand"], k["on_time"]
    rows = []

    def add(number, name, measure, value, unit, formula, worked):
        rows.append(dict(number=number, kpi=name, measure=measure, value=value, unit=unit, formula=formula, worked=worked))

    def by_customer(col):
        g = orders.groupby("customer", sort=False)[["demand", "on_time", "lost"]].sum()
        q = g.lost if col == "lost" else g.demand - g.on_time
        return " + ".join(f"{n(q[c])} × {n(d.price(c))}" for c in g.index)

    add(1, "Revenue at risk", "Total", k["revenue_at_risk"], "₹", "Σ packs not delivered on time × price", by_customer("short"))
    add(2, "Confirmed loss", "Total", k["revenue_lost"], "₹",
        "Σ cancelled packs × price. It is part of revenue at risk, so never add the two", by_customer("lost"))
    add(3, "Service at risk", "Share of packs", (want - on_time) / want, "%",
        "Packs not delivered in the week they were due ÷ packs ordered", f"{n(want - on_time)} ÷ {n(want)}")
    full = int((orders.demand - orders.on_time < 0.01).sum())
    add(3, "Service at risk", "Share of orders", 1 - full / len(orders), "%",
        "Weekly customer orders not delivered in full and on time ÷ all weekly orders", f"{len(orders) - full} ÷ {len(orders)}")
    add(4, "OTIF and allocation effectiveness", "OTIF", full / len(orders), "%",
        "Weekly customer orders delivered in full and on time ÷ all weekly orders", f"{full} ÷ {len(orders)}")
    add(4, "OTIF and allocation effectiveness", "Packs on time", on_time / want, "%",
        "Packs delivered in the week ordered ÷ packs ordered", f"{n(on_time)} ÷ {n(want)}")
    add(4, "OTIF and allocation effectiveness", "Allocation effectiveness", k["net"] / best_net if best_net > 0 else None, "%",
        "Value of this split ÷ value of the best split with the same recovery actions", f"{n(k['net'])} ÷ {n(best_net)}")
    for key, label in (("pro_rata", "Gain over pro rata"), ("fcfs", "Gain over FCFS")):
        got = rules[key]["net"] if rules else None
        add(4, "OTIF and allocation effectiveness", label, None if got is None else k["net"] - got, "₹",
            "Value of this split − value of the simple rule, both with the same recovery actions",
            "not compared here" if got is None else f"{n(k['net'])} − {n(got)}")
    contribution = k["contribution"]
    rise = f" − {n(k['part_cost'])}" if k["part_cost"] else ""
    add(5, "Contribution", "Total", contribution, "₹", "Margin on delivered packs − penalties − any sudden rise in part cost. Recovery cost is not included",
        f"{n(k['margin'])} − {n(k['penalty'])}{rise}")
    spend = recovery_cost(plan, orders)
    add(6, "Recovery cost", "Total", k["recovery_cost"], "₹", "Extra cost of all recovery actions in the plan",
        " + ".join(f"{d.levers.name[l]} {n(v)}" for l, v in spend.items()) or "no action used")
    kilos = sum(q * d.materials.weight_kg[key[1]] for key, q in plan.x.items() if key[0] == "FAST")
    air = spend.get("FAST", 0.0)
    add(6, "Recovery cost", "Of which premium freight", air, "₹", "Kilograms flown × rupees per kg + booking cost",
        f"{n(kilos)} × {n(d.values['air_cost_per_kg'])} + {n(air - kilos * d.values['air_cost_per_kg'])}")
    alt = sum(q for key, q in plan.x.items() if key[0] == "ALT")
    add(6, "Recovery cost", "Of which alternate supplier", spend.get("ALT", 0.0), "₹", "Extra price of the parts bought + qualification fee",
        f"{n(alt)} parts bought, {n(spend.get('ALT', 0) - d.fixed_cost(('ALT',)) * ('ALT' in spend))} + {n(d.fixed_cost(('ALT',)) * ('ALT' in spend))}")
    before = no_action["contribution"]
    is_normal = dis.kind == "none"
    add(7, "Net recovery value", "Total", None if is_normal else contribution - before - k["recovery_cost"], "₹",
        "Contribution of this plan − contribution with no action and an equal split − recovery cost",
        "nothing to recover" if is_normal else f"{n(contribution)} − {n(before)} − {n(k['recovery_cost'])}")

    usable = usable_stock(plan)
    text = ("finished packs − one week of hospital packs + (cells − cells on hold) ÷ cells per pack, averaged over the weeks")
    for col, label in (("without_pune", "Without Pune stock"), ("all_plants", "With Pune stock")):
        low = int(usable[col].idxmin())
        add(8, "Inventory availability", label, float(usable[col].mean()), "packs", "Usable " + text,
            f"average of weeks 1 to {WEEKS}; lowest is {n(usable[col][low])} in week {low}")
    ready = parts_ready(plan)
    add(8, "Inventory availability", "Parts ready to build", float(ready.mean()), "%",
        "Each week: usable parts ÷ parts needed for that week's demand, for the scarcest part, at most 100%. Then the average",
        "average of " + ", ".join(f"{x:.0%}" for x in ready))

    for p in d.plants.index:
        made = float(w[f"make_{p}"].sum())
        cap = sum(d.plants.capacity_per_week[p] * (1 - dis.cut(("capacity",), p, t)) for t in T)
        add(9, "Capacity utilisation", d.plants.name[p], made / cap, "%", "Packs built ÷ packs the plant could build in normal hours",
            f"{n(made)} ÷ {n(cap)}")

    back = start = dis.start
    if not is_normal:
        back = recovery_week(w, start)
    add(10, "Recovery lead time", "Total", None if back is None else (back - start) * 7, "days",
        "From the start of the disruption until weekly on-time delivery is back within 2 points of normal and stays there. "
        "The model works in weeks, so days come in steps of 7",
        "no disruption" if is_normal else f"not back by week {WEEKS}" if back is None else f"(week {back} − week {start}) × 7")

    out, planned = delivered_by_week(orders), delivered_by_week(base_orders)
    done, plan_total = sum(out.values()), sum(planned.values())
    to_date = {t: sum(out[s] for s in range(1, t + 1)) / sum(planned[s] for s in range(1, t + 1)) for t in T}
    low = min(to_date, key=to_date.get)
    add(11, "Plan adherence and supply gap", "Plan adherence", done / plan_total, "%",
        "Packs delivered to date ÷ packs planned to date, at the end of the horizon. The locked plan is the normal plan",
        f"{n(done)} ÷ {n(plan_total)}, lowest to date {to_date[low]:.0%} in week {low}")
    add(11, "Plan adherence and supply gap", "Supply gap", want - k["delivered"], "packs",
        f"Packs due − packs delivered by the end of week {WEEKS}, late ones included", f"{n(want)} − {n(k['delivered'])}")
    due = orders.groupby("week").demand.sum()
    gap = {t: max(due[t] - out[t], 0.0) for t in T}
    worst = max(gap, key=gap.get)
    add(11, "Plan adherence and supply gap", "Largest gap in one week", gap[worst], "packs",
        "Packs due in a week − packs delivered in that week, for the worst week",
        f"{n(due[worst])} − {n(out[worst])}, week {worst}" if gap[worst] > 0.5 else "no week is short")

    hard = orders[[d.is_hard(c) for c in orders.customer]]
    short = hard.demand - hard.on_time
    add(12, "Hard-commitment breaches", "Weeks in breach", int((short > 0.5).sum()), "count",
        "Weekly hospital orders not delivered in full and on time. Any breach is escalated",
        "weeks " + ", ".join(str(t) for t in hard.week[short > 0.5]) if (short > 0.5).any() else "none")
    add(12, "Hard-commitment breaches", "Packs missed", k["hard_breach"], "packs", "Hospital packs ordered − delivered on time",
        f"{n(hard.demand.sum())} − {n(hard.on_time.sum())}")
    return pd.DataFrame(rows)


def delivered_by_week(orders):
    out = {t: 0.0 for t in range(1, WEEKS + 1)}
    for got in orders.by_week:
        for t, q in got.items():
            out[t] += q
    return out


def usable_stock(plan):
    """Pack equivalents ABC can freely use at the end of each week."""
    d, per, rows = plan.data, plan.data.materials.qty_per_pack["CELL"], []
    fenced = sum(d.customers.demand_per_week[c] for c in d.customers.index if d.is_hard(c))
    for t in range(1, WEEKS + 1):
        packs = max(plan.get("fg", "std", t) + plan.get("fg", "sub", t) - fenced, 0.0)
        cells = {p: max(plan.get("stock", "CELL", p, t) - on_hold(plan, "CELL", t, p), 0.0) + plan.get("substock", p, t)
                 for p in d.plants.index}
        rows.append(dict(week=t, all_plants=packs + sum(cells.values()) / per,
                         without_pune=packs + sum(q for p, q in cells.items() if p != "PUNE") / per))
    return pd.DataFrame(rows).set_index("week")


def recovery_week(w, start, points=0.02):
    """First week from which on-time delivery stays within 2 points of normal (100%). None if it never does."""
    low = [t for t in w.index if t >= start and w.on_time[t] < (1 - points) * w.demand[t] - 1e-6]
    if not low:
        return start
    return max(low) + 1 if max(low) < WEEKS else None


def parts_ready(plan):
    """By week: usable parts as a share of what that week's demand needs, for the scarcest part."""
    return pd.Series({t: min(1.0, max(0.0, min(part_shares(plan, t).values()))) for t in range(1, WEEKS + 1)})


def part_shares(plan, t):
    """For each part: usable units in week t ÷ units needed for that week's demand."""
    d, out = plan.data, {}
    need = sum(plan.demand[c, t] for c in d.customers.index)
    for m in d.materials.index:
        per = d.materials.qty_per_pack[m]
        left = sum(plan.get("stock", m, p, t) for p in d.plants.index)
        used = sum(plan.get("make", g, p, t) for g in ("std", "sub") for p in d.plants.index) * per
        if m == "CELL":    # substitute cells count too
            left += sum(plan.get("substock", p, t) for p in d.plants.index)
        out[m] = (left + used - on_hold(plan, m, t)) / (need * per)
    return out


def on_hold(plan, m, t, plant=None):
    d, dis, total = plan.data, plan.disruption, 0.0
    for hold in dis.hits(("quality",), m, t):
        for p in [plant] if plant else d.plants.index:
            got = (plan.get("stock", m, p, hold.start - 1) if hold.start > 1
                   else d.inventory.opening_stock[m] * d.plants.opening_stock_share[p])
            for s in range(hold.start, t + 1):
                terms, const = _arrivals(d, dis, m, p, s)
                got += const + sum(plan.x.get(key, 0) * q for key, q in terms)
            total += got * hold.severity
    return total


# ---------------------------------------------------------------- independent checks
def reconcile(plan):
    """Re-add the plan from its flows, without using the solver. Difference must be zero."""
    d, rows, T = plan.data, [], range(1, WEEKS + 1)

    def check(what, left, right):
        rows.append(dict(check=what, expected=left, found=right, difference=right - left,
                         ok=abs(right - left) < 0.01))

    for m in d.materials.index:
        opening = float(d.inventory.opening_stock[m])
        landed = 0.0
        for p in d.plants.index:
            for s in range(1 - int(d.materials.transit_weeks[m]), WEEKS + 1):
                if arrival_week(d, plan.disruption, m, s) <= WEEKS:
                    landed += plan.get("ship", m, p, s) if s >= 1 else pipeline(d, m, p, s)
            for l in ("ALT", "FAST", "HUB"):
                landed += sum(plan.get(l, m, p, t) for t in T if t + int(d.levers.transit_weeks[l]) <= WEEKS)
        moving = sum(plan.get("MOVE", m, p, WEEKS) for p in d.plants.index)
        grades = ("std",) if m == "CELL" else ("std", "sub")
        used = sum(plan.get("make", g, p, t) for g in grades for p in d.plants.index for t in T) \
            * float(d.materials.qty_per_pack[m])
        closing = sum(plan.get("stock", m, p, WEEKS) for p in d.plants.index)
        check(f"{d.materials.name[m]}: opening + arrived − used = closing stock", opening + landed - used - moving,
              closing)
    made = sum(plan.get("make", g, p, t) for g in ("std", "sub") for p in d.plants.index for t in T)
    out = sum(q for k, q in plan.x.items() if k[0] == "deliver")
    check("Finished packs: opening + made − delivered = closing stock",
          float(d.inventory.opening_stock[FG]) + made - out, plan.get("fg", "std", WEEKS) + plan.get("fg", "sub", WEEKS))
    o = deliveries(plan)
    check("Orders: on time + late + cancelled + still open = demand", o.demand.sum(),
          (o.on_time + o.late + o.lost + o.open_end).sum())
    check("No negative quantity anywhere", 0.0, min(0.0, min(plan.x.values())))
    over = 0.0
    for t in T:
        for p in d.plants.index:
            dis = plan.disruption
            cut = dis.cut(("capacity",), p, t)
            made_t = plan.get("make", "std", p, t) + plan.get("make", "sub", p, t)
            over = max(over, made_t - d.plants.capacity_per_week[p] * (1 - cut) - plan.get("overtime", p, t))
    check("Packs built above plant capacity", 0.0, max(over, 0.0) if over > TOL else 0.0)
    return pd.DataFrame(rows)
