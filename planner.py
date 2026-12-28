"""The planning assistant you talk to: today's issues, a closer look at one, and what to do about it.

Who does what:
  - the trained model in ai.py picks the plans, from what is known today
  - the engine works out every rupee and every pack
  - this file understands the planner's message with simple word rules and puts the answer into words
It is not a chatbot like ChatGPT. It knows only the questions in `HELP`. It can send a plan for
approval when asked, but it never approves or starts one.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

import ai
import assistant as A
import engine as E
import governance as G

ISSUES_FILE = Path(__file__).parent / "data" / "todays_issues.csv"
TODAY = 3      # the simulated current week
NAMES = ("Primary", "Secondary", "Third")
ROLES = {      # the kinds of problem each role owns
    "Supply planner": tuple(E.SCENARIOS), "Procurement": ("shutdown", "shortage", "cost"), "Logistics": ("logistics", "imbalance"),
    "Manufacturing": ("capacity", "quality"), "Sales": ("surge",), "Senior leadership": tuple(E.SCENARIOS)}
RISKS = {
    "ALT": "the backup supplier must be qualified first, and that can take longer than planned",
    "FAST": "air freight prices can jump, and the bill grows with every extra week",
    "HUB": "it uses up the reserve stock, so there is less cover for the next problem",
    "OT": "only the Chennai plant can add shifts, and the crew must be available",
    "SUB": "the substitute cell needs quality approval, and only two customer groups accept it",
    "RENEG": "customers may refuse the new dates, and senior leadership must agree",
    "XFER": "the parts spend a week on the road, and the other plant is left with less"}
HELP = ["Any issues today?", "Let's go deeper into 1", "What are the alternatives?", "What is the risk of the secondary?", "Why did you choose it?",
        "What if it lasts 6 weeks?", "Which customers are hit?", "What if 1 and 2 happen together?", "Send the primary for approval"]


def money(x):
    sign, x = ("−" if x < 0 else ""), abs(x)
    return f"{sign}₹{x / 1e7:.2f} crore" if x >= 1e7 else f"{sign}₹{x / 1e5:.1f} lakh" if x >= 1e5 else f"{sign}₹{x:,.0f}"


def weeks(n):
    return f"{n} week" + ("" if n == 1 else "s")


# ---------------------------------------------------------------- issues
@dataclass
class Issue:
    id: str
    side: str
    source: str
    headline: str
    detail: str
    dis: E.Disruption          # as reported. Its length is only a placeholder, because nobody knows it yet
    estimate: int | None       # weeks, as the source guesses it


def read_issues(path=ISSUES_FILE):
    out = []
    for r in pd.read_csv(path, dtype={"id": str}).itertuples():
        blank = lambda v, other: other if pd.isna(v) else v
        out.append(Issue(r.id, r.side, r.source, r.headline, r.detail,
                         E.Disruption(r.kind, int(r.start), 1, float(blank(r.size_percent, 100)) / 100, r.target, int(blank(r.weeks_late, 3))),
                         blank(r.estimate_weeks, None) and int(r.estimate_weeks)))
    return out


def with_length(dis, n):
    """The same reports, lasting n weeks in all."""
    return E.replace(dis, duration=n, also=dis.also and E.replace(dis.also, duration=n))


def join(a, b):
    """Two issues at the same time, or None when the twin cannot run them together."""
    if a.dis.kind == b.dis.kind or a.dis.also or b.dis.also:
        return None
    first, second = sorted((a, b), key=lambda i: i.dis.start)
    known = [i.estimate for i in (a, b) if i.estimate]
    return Issue(f"{a.id}+{b.id}", "Both", f"{a.source}; {b.source}", f"{a.headline}, and at the same time: {b.headline.lower()}",
                 f"{a.detail} {b.detail}", E.replace(first.dis, also=second.dis), max(known) if known else None)


# ---------------------------------------------------------------- working out one issue
@dataclass
class Study:
    issue: Issue
    lengths: tuple             # short, likely and long length in weeks, learned from the cases
    similar: int
    picks: list                # the alternatives, best first, as dicts from ai.Advisor.advise
    unusual: list
    results: dict = field(default_factory=dict)    # (combo, weeks) -> kpis
    plans: dict = field(default_factory=dict)


class Desk:
    """The twin and the trained model together, with answers kept so nothing is worked out twice."""

    def __init__(self, d, advisor, lengths):
        self.d, self.advisor, self.lengths = d, advisor, lengths
        self.base = E.solve_plan(d)
        self.normal = E.kpis(self.base)
        self.studies = {}

    def study(self, issue):
        key = (issue.id, issue.dis, issue.estimate)
        if key in self.studies:
            return self.studies[key]
        d, gone = self.d, TODAY - issue.dis.start
        so_far = with_length(issue.dis, gone + 1)
        seen = ai.reports(so_far, TODAY)
        x = {**ai.observe(d, so_far, TODAY, issue.estimate, seen), **ai.look_ahead(d, so_far, TODAY, seen, d)}
        lengths = self.lengths.range(issue.estimate, gone)
        rows, n = self.advisor.advise(x, ai.length_vote(d, so_far, TODAY, seen, d, lengths))
        s = Study(issue, lengths, n, ai.alternatives(rows, 3), self.advisor.unusual(x, so_far))
        for length in dict.fromkeys(s.lengths):
            self.run(s, (), length)
            for p in s.picks:
                self.run(s, p["combo"], length)
        self.studies[key] = s
        return s

    def run(self, s, combo, length):
        if (combo, length) not in s.results:
            plan = E.solve_plan(self.d, with_length(s.issue.dis, length), combo, TODAY, self.base)
            s.plans[combo, length], s.results[combo, length] = plan, E.kpis(plan)
        return s.results[combo, length]

    def gain(self, s, combo, length):
        """Rupees better than taking no action, after paying for the action."""
        return self.run(s, combo, length)["net"] - self.run(s, (), length)["net"]

    def certain_best(self, s, length):
        """The engine's own best plan if the length were known for sure."""
        combo = E.solve_plan(self.d, with_length(s.issue.dis, length), ai.LEVERS, TODAY, self.base, choose=True).combo
        self.run(s, combo, length)
        return combo

    def name(self, combo):
        return E.combo_name(self.d, combo) if combo else "Take no action, share the packs by contract terms"

    def size(self, s):
        """How bad it is with no action at the likely length. Hospital packs count most."""
        k = s.results[(), s.lengths[1]]
        return k["hard_breach"] > 0.5, self.normal["decision_value"] - k["decision_value"]


# ---------------------------------------------------------------- the conversation
@dataclass
class Answer:
    text: str
    table: pd.DataFrame | None = None
    buttons: list = field(default_factory=list)
    chart: Study | None = None


class Talk:
    def __init__(self, desk, name, role, issues=None, log=G.LOG_FILE):
        self.desk, self.name, self.role, self.log = desk, name.strip(), role, log
        self.issues, self.now, self.waiting = issues or read_issues(), None, None

    def hello(self):
        return Answer(f"Hi {self.name}, what do you want to do today?", buttons=["Any issues today?", "What can you do?"])

    # ------------------------------------------------ understanding
    def reply(self, text):
        low = " ".join(text.lower().split())
        has = lambda words: re.search(words, low)
        if self.waiting is not None:
            pick, self.waiting = self.waiting, None
            if has(r"^(cancel|stop|no|never ?mind)\b"):
                return Answer("Okay, nothing was sent.", buttons=["What are the alternatives?", "Any issues today?"])
            return self.send(pick, text.strip())
        both = re.search(r"\b(\d+) ?(?:and|\+|&|with) ?(?:issue |number )?(\d+)\b", low)
        if both and has(r"both|together|same time|combine|at once|also|happen"):
            return self.together(both[1], both[2])
        if has(r"\b(send|submit|go with|choose|approve|approval)\b"):
            return self.need_issue() or self.ask_to_send(self.which(low))
        length = re.search(r"\b(?:lasts?|takes?|for|goes on)\b[^\d]{0,20}(\d+) ?weeks?", low)
        if length and self.now and has(r"what if|if it|suppose|lasts|longer"):
            return self.if_it_lasts(int(length[1]))
        if self.now and has(r"\brisks?\b|go wrong|downside"):
            return self.risk(self.which(low))
        if self.now and has(r"\bwhy\b|how did you|how do you know|explain"):
            return self.why()
        if self.now and has(r"alternative|option|what (should|can|do) (we|i)|recommend|compare|benefit|primary|secondary|plan b\b"):
            return self.options()
        if self.now and has(r"customers?|who is|which orders|hospital"):
            if not has(r"supplier|wants?|orders? (up|more)"):
                return self.customers()
        pick = re.search(r"^(?:.*\b(?:issue|number|into|about|on|open|deep(?:er)?|no\.?)\s*)?#?(\d+)[.!]?$", low)
        if pick:
            return self.deep(pick[1])
        if has(r"what can you do|^help|how does this work"):
            return Answer("I can answer these questions. You can also tell me about a new problem, for example “strike at the housing supplier”.\n\n"
                          + "\n".join(f"- {h}" for h in HELP), buttons=["Any issues today?"])
        told = A.read_alert(self.desk.d, text)
        if told and (len(told["found"]) > 1 or not has(r"issues?|disruptions?|problems?|today|happening")):
            return self.new_issue(text, told)
        if has(r"issues?|disruptions?|problems?|today|happening|update|list|alerts?"):
            return self.today()
        if has(r"^(hi|hello|hey|good (morning|afternoon|evening))\b"):
            return self.hello()
        if has(r"^(thanks?|thank you|bye|ok(ay)?)\b"):
            return Answer("You're welcome. I am here if anything changes.", buttons=["Any issues today?"])
        return Answer("Sorry, I did not understand that. I know a fixed set of questions. Pick one below, or ask “What can you do?”",
                      buttons=["Any issues today?", "What can you do?"] + (["What are the alternatives?"] if self.now else []))

    def which(self, low):
        """Which alternative the planner means: 0 is the primary."""
        return 1 if re.search(r"second|plan b\b|\bb\b", low) else 2 if re.search(r"third|plan c\b|\bc\b", low) else 0

    def need_issue(self):
        return None if self.now else Answer("Which issue do you mean? Please pick one first.", buttons=["Any issues today?"])

    # ------------------------------------------------ answering
    def today(self):
        mine = ROLES[self.role]
        found = sorted(((i, self.desk.study(i)) for i in self.issues), key=lambda p: (p[0].dis.kind in mine, self.desk.size(p[1])), reverse=True)
        rows = []
        for i, s in found:
            k = s.results[(), s.lengths[1]]
            rows.append({"No.": i.id, "Issue": i.headline, "From": f"{i.side}: {i.source}",
                         "Value lost if we do nothing": money(max(self.desk.normal["net"] - k["net"], 0)),
                         "Packs late or cancelled": f"{k['demand'] - k['on_time']:,.0f}",
                         "Hospital packs missed": f"{k['hard_breach']:,.0f}", "Yours": "✓" if i.dis.kind in mine else ""})
        top, s = found[0]
        outside = sum(i.side == "External" for i in self.issues)
        whose = "you own" if len(mine) < len(E.SCENARIOS) else "on the list"
        text = (f"There are {len(found)} issues today: {len(found) - outside} from inside the company and {outside} from outside.\n\n"
                f"I would start with **number {top.id}, {top.headline.lower()}**. It has the biggest impact of the issues {whose}.")
        return Answer(text, pd.DataFrame(rows), [f"Let's go deeper into {i.id}" for i, _ in found[:3]])

    def deep(self, number):
        issue = next((i for i in self.issues if i.id == number), None)
        if issue is None:
            return Answer(f"I have no issue number {number} today.", buttons=["Any issues today?"])
        self.now = self.desk.study(issue)
        s, d = self.now, self.desk.d
        k, usual = s.results[(), s.lengths[1]], self.desk.normal
        low, mid, high = s.lengths
        said_all = (f"The source expects {weeks(issue.estimate)}. When a source said that in my training cases, the" if issue.estimate
                else "The source gives no end date. In my training cases, the")
        said_all += f" real length was mostly {low} to {weeks(high)}. I use {weeks(mid)} as the likely length."
        hospital = (f"**{k['hard_breach']:,.0f} hospital packs would be missed.** This is a hard commitment." if k["hard_breach"] > 0.5
                    else "Hospital orders are safe if packs are shared by contract terms.")
        late = k["demand"] - k["on_time"]
        text = f"**{issue.headline}**\n\n*{issue.source}.* {issue.detail}\n\n**How long?** {said_all}\n\n**Impact if we do nothing and it lasts {weeks(mid)}**\n"
        if late < 0.5:
            text += "- No customer is affected. Stock and spare capacity cover it."
        else:
            text += (f"- {k['service']:.0%} of packs arrive on time, against {usual['service']:.0%} in normal weeks. {late:,.0f} packs are late or cancelled.\n"
                     f"- Revenue at risk is {money(k['revenue_at_risk'])}. "
                     + (f"Of this, {money(k['revenue_lost'])} is lost for sure because customers cancel.\n" if k["lost"] > 0.5 else "No order is cancelled.\n")
                     + (f"- The company ends {money(usual['net'] - k['net'])} worse off than in normal weeks.\n" if usual["net"] > k["net"] else "")
                     + f"- {hospital}")
        return Answer(text, buttons=["What are the alternatives?", "Which customers are hit?", "Any issues today?"])

    def options(self):
        s, desk = self.now, self.desk
        low, mid, high = s.lengths
        cols = {"": ["What we do", "Cost of the actions", f"Benefit if it lasts {weeks(mid)} (likely)"]
                + [f"Benefit if it lasts {weeks(n)}" for n in dict.fromkeys((low, high)) if n != mid]
                + ["Packs on time", "Hospital packs missed", "Helped in similar cases", "Main risk"]}
        for title, p in [("No action", None)] + list(zip(NAMES, s.picks)):
            c = p["combo"] if p else ()
            k = desk.run(s, c, mid)
            cols[title] = ([desk.name(c), money(k["recovery_cost"]), money(desk.gain(s, c, mid)) if c else "–"]
                           + [money(desk.gain(s, c, n)) if c else "–" for n in dict.fromkeys((low, high)) if n != mid]
                           + [f"{k['service']:.0%}", f"{k['hard_breach']:,.0f}", f"{p['better']:.0%}" if c else "–", self.main_risk(c)])
        if not s.picks[0]["combo"]:
            cols.pop("No action")
        table = pd.DataFrame(cols)
        a, b = s.picks[0], s.picks[1]
        if a["combo"]:
            g = {n: desk.gain(s, a["combo"], n) for n in (low, mid, high)}
            text = (f"I suggest the **primary: {desk.name(a['combo'])}**.\n\n" + (
                f"**Benefit.** The company ends {money(g[mid])} better off than with no action if this lasts {weeks(mid)}, after paying "
                f"{money(desk.run(s, a['combo'], mid)['recovery_cost'])} for the actions." if g[mid] > 0 else
                f"**This is insurance.** It loses {money(-g[mid])} if this lasts {weeks(mid)}, but brings {money(g[high])} if it lasts {weeks(high)}.")
                + (f" If it ends after {weeks(low)}, the money is mostly wasted: {money(g[low])}." if g[low] < 0 < g[mid] else "") + "\n\n")
            text += f"The **secondary: {desk.name(b['combo'])}** is the fallback"
            text += f" if this part of the primary fails: {self.key_action(a, b)}." if b["combo"] else "."
        else:
            text = ("I suggest that you **take no recovery action now**. Stock and spare capacity cover most of this problem, and the actions are likely "
                    f"to cost more than they bring.\n\nIf you still want to act, the best choice is **{desk.name(b['combo'])}**.")
        warn = self.doubts()
        return Answer(text + (f"\n\n{warn}" if warn else ""), table,
                      ["Why did you choose it?", "What is the risk of the primary?", "Send the primary for approval"], chart=s)

    def key_action(self, a, b):
        names = [self.desk.d.levers.name[l].lower() for l in a["combo"] if l not in b["combo"]]
        return " or ".join(names)

    def main_risk(self, combo):
        if not combo:
            return "It may last longer than we expect"
        s, mid = self.now, self.now.lengths[1]
        cost = E.recovery_cost(s.plans[combo, mid]) if (combo, mid) in s.plans else {}
        text = RISKS[max(combo, key=lambda l: cost.get(l, 0))]
        return text[0].upper() + text[1:]

    def doubts(self):
        """Tell the planner when the engine or the training cases give a reason to be careful."""
        s, desk, out = self.now, self.desk, []
        mid, mine = s.lengths[1], s.picks[0]["combo"]
        sure = desk.certain_best(s, mid)
        more = desk.run(s, sure, mid)["decision_value"] - desk.run(s, mine, mid)["decision_value"]
        if sure != mine and more > 1e5:
            out.append(f"**Second opinion.** If you were sure that it lasts {weeks(mid)}, the calculator would choose “{desk.name(sure)}”, worth "
                       f"{money(more)} more. I prefer my own choice because the length is not certain.")
        if s.unusual:
            out.append("**Be careful.** This is outside what the model learned from: " + "; ".join(s.unusual) + ".")
        return "\n\n".join(out)

    def risk(self, n):
        s, desk = self.now, self.desk
        n = min(n, len(s.picks) - 1)
        p, (low, mid, high) = s.picks[n], s.lengths
        if not p["combo"]:
            k = desk.run(s, (), high)
            return Answer(f"The risk of taking no action is that the problem lasts longer. At {weeks(high)}, {k['service']:.0%} of packs arrive on time and "
                          f"the company ends {money(desk.normal['net'] - k['net'])} below normal weeks.", buttons=["What are the alternatives?"])
        lines = [f"- {desk.d.levers.name[l]}: {RISKS[l]}." for l in p["combo"]]
        text = (f"**Risks of the {NAMES[n].lower()}: {desk.name(p['combo'])}**\n\n" + "\n".join(lines) +
                f"\n\n**In money.** In similar cases, about 8 in 10 results were between {money(p['low'])} and {money(p['high'])} against taking no action. "
                f"It ended worse than no action in {p['worse']:.0%} of them.\n\n"
                f"**If the length is wrong.** The benefit is {money(desk.gain(s, p['combo'], low))} at {weeks(low)} and "
                f"{money(desk.gain(s, p['combo'], high))} at {weeks(high)}.")
        other = "secondary" if n == 0 else "primary"
        return Answer(text, buttons=[f"What is the risk of the {other}?", "What are the alternatives?", f"Send the {NAMES[n].lower()} for approval"])

    def why(self):
        s, desk = self.now, self.desk
        p = s.picks[0]
        text = (f"I learned from {len(desk.advisor.x):,} simulated disruptions. For each one I saw how all 128 plans turned out. Two votes decide, half each:\n\n"
                f"1. **Experience.** I looked at the {s.similar:,} most similar cases and asked which plans did well in them.\n"
                f"2. **Look ahead.** I ran each plan in the twin for {', '.join(map(str, dict.fromkeys(s.lengths)))} weeks, the lengths I learned to expect.\n\n"
                f"“{desk.name(p['combo'])}” had the best average")
        text += (f". In the similar cases it beat no action {p['better']:.0%} of the time and was worse {p['worse']:.0%} of the time.\n\n" if p["combo"] else
                 ". No plan with actions was expected to bring at least " + money(ai.MIN_GAIN) + " after its cost.\n\n")
        text += ("**What I was told:** the first reports, the stock, the prices, and the source's guess of the length if there is one.\n\n"
                 "**What I was not told:** how long it will really last, how quickly the backup supplier will be ready, or which plan is right.\n\n"
                 "I pick the plan. The calculator works out the rupees and packs. All data is simulated.")
        return Answer(text, buttons=["What if it lasts 6 weeks?", "What are the alternatives?", "Send the primary for approval"])

    def if_it_lasts(self, n):
        s, desk = self.now, self.desk
        least = TODAY - s.issue.dis.start + 1
        n = min(max(n, least), E.WEEKS)
        sure, rows = desk.certain_best(s, n), []
        for title, c in [("No action", ())] + [(t, p["combo"]) for t, p in zip(NAMES, s.picks) if p["combo"]] + [("Best if you knew the length", sure)]:
            k = desk.run(s, c, n)
            rows.append({"": title, "What we do": desk.name(c), "Benefit": money(desk.gain(s, c, n)) if c else "–", "Cost": money(k["recovery_cost"]),
                         "Packs on time": f"{k['service']:.0%}", "Hospital packs missed": f"{k['hard_breach']:,.0f}"})
        miss = desk.run(s, sure, n)["decision_value"] - desk.run(s, s.picks[0]["combo"], n)["decision_value"]
        text = f"If it lasts {weeks(n)} in all, my primary " + ("is still the best choice." if miss < 1e5 else
                f"is {money(miss)} behind the best plan. That is the price of not knowing the length today.")
        return Answer(text, pd.DataFrame(rows), ["What are the alternatives?", "Send the primary for approval"])

    def customers(self):
        s, d = self.now, self.desk.d
        g = E.deliveries(s.plans[(), s.lengths[1]]).groupby("customer", sort=False)[["demand", "on_time", "late", "lost", "open_end", "penalty"]].sum()
        table = pd.DataFrame({"Customer": [d.customers.name[c] for c in g.index], "Commitment": [d.customers.commitment[c] for c in g.index],
                              "On time": (g.on_time / g.demand).map("{:.0%}".format), "Late": (g.late + g.open_end).map("{:,.0f}".format),
                              "Cancelled": g.lost.map("{:,.0f}".format), "Penalties": g.penalty.map(money)})
        hit = g.index[(g.demand - g.on_time > 0.5)]
        text = (f"With no action and a length of {weeks(s.lengths[1])}, these customers are hit: "
                + ", ".join(d.customers.name[c] for c in hit) + "." if len(hit) else "No customer is hit. Stock covers the problem.")
        return Answer(text, table, ["What are the alternatives?", "Any issues today?"])

    def together(self, a, b):
        found = [next((i for i in self.issues if i.id == n), None) for n in (a, b)]
        if None in found or a == b:
            return Answer("I need two different issue numbers from today's list.", buttons=["Any issues today?"])
        issue = join(*found)
        if issue is None:
            return Answer("The twin cannot run these two together, because they are the same type of problem.", buttons=["Any issues today?"])
        self.issues = [i for i in self.issues if i.id != issue.id] + [issue]
        out = self.deep(issue.id)
        self.issues.pop()
        return out

    def new_issue(self, text, told):
        dis = E.Disruption(told["kind"], min(told["start"], TODAY), 1, told["severity"], told["target"], told["delay"])
        known = any(f.startswith("Lasts") for f in told["found"])
        place = {**self.desk.d.materials.name, **self.desk.d.plants.name, **self.desk.d.customers.name}[told["target"]]
        number = str(max(int(i.id) for i in self.issues) + 1)
        self.issues.append(Issue(number, "Internal", f"{self.name} told me", f"{E.SCENARIOS[told['kind']]}: {place}", text.strip(), dis,
                                 told["duration"] if known else None))
        out = self.deep(number)
        guessed = [x for x in told["assumed"] if not x.startswith(("Lasts", "Starts"))]
        out.text = (f"I added this as issue {number}, starting {'this week' if dis.start == TODAY else f'in week {dis.start}'}."
                    + (" You did not say everything, so I assumed: " + "; ".join(guessed) + "." if guessed else "") + "\n\n" + out.text)
        return out

    # ------------------------------------------------ sending for approval
    def ask_to_send(self, n):
        n = min(n, len(self.now.picks) - 1)
        if n:
            self.waiting = n
            return Answer(f"The {NAMES[n].lower()} is not my first choice, so senior leadership must also sign. What is your reason? "
                          "Type it below, or type “cancel”.")
        return self.send(0, "")

    def send(self, n, reason):
        s, desk, d = self.now, self.desk, self.desk.d
        combo, mid = s.picks[n]["combo"], s.lengths[1]
        k, plan = desk.run(s, combo, mid), s.plans[combo, mid]
        orders, dis = E.deliveries(plan), plan.disruption
        contract = orders[orders.customer.map(lambda c: str(d.customers.commitment[c]).lower().startswith("soft"))].lost.sum()
        need = G.needed_reviewers(d, combo, k, n > 0, contract)
        places = {**d.materials.name, **d.plants.name, **d.customers.name}
        parts = [x for x in (dis, dis.also) if x]
        number = G.next_id(self.log)
        G.write_event("submitted", number, self.name, self.role, dict(
            plan=desk.name(combo), recommended=desk.name(s.picks[0]["combo"]), override=n > 0, note=reason, chosen_by="Trained model, then the planner",
            disruption=dict(type=" + ".join(E.SCENARIOS[x.kind] for x in parts), where=" + ".join(places[x.target] for x in parts),
                            first_week=dis.weeks[0], last_week=dis.weeks[-1], severity=dis.severity,
                            delay_weeks=dis.delay_weeks if dis.kind == "logistics" else None, decision_week=TODAY),
            cost_case="base", assumptions={k_: float(v) for k_, v in d.values.items()},
            results={x: round(float(k[x]), 3) for x in ("net", "service", "recovery_cost", "revenue_at_risk", "revenue_lost", "penalty", "lost", "hard_breach")},
            reviewers=list(need), actions=planned_actions(d, combo, orders, TODAY)), self.log)
        return Answer(f"Done. I sent it for approval as **{number}**. Nothing starts until these people sign: {', '.join(need)}.\n\n"
                      "You can follow it on the page **6 Approval and log**.", buttons=["Any issues today?"])


def planned_actions(d, combo, orders, week):
    """The to-do list that goes with a plan. Due dates count from today, which stands for the decision week."""
    due = lambda days: str(date.today() + timedelta(days=days))
    out = [dict(what=f"{d.levers.name[l]}: start in week {week}", owner=d.levers.owner[l], due=due(7)) for l in combo]
    late = orders.groupby("customer", sort=False)[["late", "lost", "open_end"]].sum().sum(axis=1)
    out += [dict(what=f"Tell {d.customers.name[c]} which orders will be late or cancelled", owner="Sales", due=due(2))
            for c, q in late.items() if q > 0.5]
    return out or [dict(what="Continue the normal plan", owner="Supply Planning", due=due(7))]
