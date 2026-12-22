"""A rule-based assistant. It reads an alert, explains the result and drafts a summary.

It is not an AI model. It looks for known words and fills fixed templates with the engine's
numbers, so it works without internet, cannot invent a figure, and always gives the same answer.
It only prepares text. It never approves, sends or carries out anything.
"""
from __future__ import annotations

import math
import re

import engine as E

# The first kind whose words appear wins, so the more specific ones come first.
KIND_WORDS = [
    ("quality", r"quality|defect|on hold|recall|contaminat|failed (the )?(test|inspection)|quarantine"),
    ("imbalance", r"wrong (place|plant|warehouse|location|site)|imbalance|misrouted|sent to the other"),
    ("cost", r"(price|cost|tariff|dut(y|ies)|raw material)s?\b.{0,40}(rise|rose|rising|increase|jump|hike|up\b|higher|surge|doubl)"
             r"|(rise|increase|jump|hike|surge) in .{0,30}(price|cost|tariff|dut(y|ies))"),
    ("logistics", r"\bport\b|vessel|\bships?\b|shipments?|customs|canal|transport|truck|freight|route|transit|cyclone|congestion"),
    ("surge", r"demand|orders?\b.{0,30}(up|more|extra|doubl|increase|jump|surge)|(extra|more|bigger|urgent) orders?|(surge|spike)"),
    ("capacity", r"machine|breakdown|broke down|production line|assembly line|capacity|power cut|maintenance|absent|labou?r|workers"),
    ("shutdown", r"shut ?down|shut|closed?|closure|fire|flood|bankrupt|insolven|strike|stopped (production|supply)|halt|earthquake"),
    ("shortage", r"shortage|short of|allocation|only (send|supply|ship)|can supply only|less than|reduced supply|short supply"),
]
TARGET_WORDS = {
    "CELL": r"\bcells?\b|battery cell", "BMS": r"\bbms\b|control board|\bboards?\b|electronic|chip",
    "HOUSING": r"housing|casing|enclosure|aluminium", "PUNE": r"\bpune\b", "CHENNAI": r"\bchennai\b",
    "HOSP": r"hospital", "EV": r"\bev\b|electric vehicle|\boem\b|car maker|scooter", "IND": r"industrial|forklift",
    "DIST": r"distributor|aftermarket|dealer",
}
PLACES = {"CELL": r"korea|busan", "BMS": r"malaysia|port klang", "HOUSING": r"rajkot"}
NUMBERS = dict(a=1, one=1, two=2, three=3, four=4, five=5, six=6, seven=7, eight=8, nine=9, ten=10)
NUM = r"(\d+(?:\.\d+)?|a|one|two|three|four|five|six|seven|eight|nine|ten)"
# (length in weeks, share lost or added) when the alert does not say
USUAL = {"shutdown": (4, 1.0), "shortage": (6, 0.8), "capacity": (4, 0.6), "logistics": (3, 1.0), "surge": (6, 0.7),
         "quality": (3, 1.0), "imbalance": (4, 1.0), "cost": (4, 0.3)}
LIMITS = dict(start=(2, 8), duration=(1, 6), delay=(1, 5))
EXAMPLES = [
    "Fire at the battery cell supplier in Korea. The plant is closed for 4 weeks from week 3.",
    "Port congestion: control board shipments will arrive 2 weeks late, starting week 4.",
    "Machine breakdown at Pune. The plant loses 60% of capacity for 3 weeks.",
    "Cell price rise of 30% from week 3 for 4 weeks.",
    "The EV OEM wants 50% extra orders for 5 weeks from week 4.",
]


def target_group(d, kind):
    """Which list the target comes from: customers, plants or parts."""
    return d.customers if kind == "surge" else d.plants if kind in ("capacity", "imbalance") else d.materials


def usual_target(d, kind):
    ids = list(target_group(d, kind).index)
    return ids[1] if kind in ("shortage", "surge") else ids[0]


def _number(word):
    return float(NUMBERS.get(word, 0) or word)


def read_alert(d, text):
    """Turn a written alert into a scenario.

    Returns None when no known problem is found. Otherwise a dict with the settings, plus
    `found` (read from the text) and `assumed` (not in the text, so a usual value is used).
    """
    low = " ".join(text.lower().split())
    kind = next((k for k, words in KIND_WORDS if re.search(words, low)), None)
    if kind is None:
        return None
    found, assumed = [f"Problem: {E.SCENARIOS[kind].lower()}"], []

    group = target_group(d, kind)
    hits = [i for i in group.index if re.search(TARGET_WORDS.get(i, re.escape(str(group.name[i]).lower())), low)]
    hits = hits or [i for i in group.index if i in PLACES and re.search(PLACES[i], low)]
    target = hits[0] if hits else usual_target(d, kind)
    (found if hits else assumed).append(f"Where: {group.name[target]}")
    if len(hits) > 1:
        assumed.append("The alert names more than one place. The app tests one at a time, so only the first is used")

    def clip(name, value):
        lo, hi = LIMITS[name]
        if not lo <= value <= hi:
            assumed.append(f"The alert says {value:g}, but this app accepts {lo} to {hi} for “{name}”")
        return int(min(max(value, lo), hi))

    rest = low
    start = 3
    m = re.search(r"\bweeks? (\d+)(?: ?(?:to|-|until) ?(?:week )?(\d+))?", rest)
    last = None
    if m:
        start, last = clip("start", int(m[1])), m[2] and int(m[2])
        found.append(f"Starts in week {start}")
        rest = rest.replace(m[0], " ")
    else:
        assumed.append(f"Starts in week {start}")

    def length(pattern):
        hit = re.search(pattern, rest)
        if not hit:
            return None, None
        n = _number(hit[1])
        days = hit[2].startswith("day")
        return (math.ceil(n / 7) if days else round(n)), (f" ({n:g} days, rounded up to weeks)" if days else "")

    delay = 3
    if kind == "logistics":
        got, note = length(NUM + r"[ -](weeks?|days?)(?: late| delay|[ -]long delay)")
        got, note = (got, note) if got else length(r"(?:delay(?:ed)?|late)(?: of| by)? " + NUM + r" (weeks?|days?)")
        if got:
            delay = clip("delay", got)
            found.append(f"Late by {delay} weeks{note}")
            rest = re.sub(NUM + r"[ -](weeks?|days?)(?: late| delay)|(?:delay(?:ed)?|late)(?: of| by)? " + NUM + r" (weeks?|days?)", " ", rest)
        else:
            assumed.append(f"Late by {delay} weeks")

    usual_length, usual_share = USUAL[kind]
    got, note = (last - int(m[1]) + 1, "") if last else length(NUM + r"[ -](weeks?|days?)")
    if got and got > 0:
        duration = clip("duration", got)
        found.append(f"Lasts {duration} weeks{note}")
    else:
        duration = usual_length
        assumed.append(f"Lasts {duration} weeks")

    share = usual_share
    if kind != "logistics":
        pct = re.search(r"(\d+(?:\.\d+)?) ?(?:%|percent|per cent)", low)
        if pct:
            share = float(pct[1]) / 100
            if kind in ("shutdown", "shortage", "capacity") and re.search(
                    r"(only|at|running at|down to|reduced to|cut to)( \w+){0,2} " + re.escape(pct[0]), low):
                share = 1 - share    # "only 40% of supply" means 60% is lost
        elif re.search(r"\bdoubl", low):
            share = 1.0
        elif re.search(r"\bhalf\b|\bhalved\b", low):
            share = 0.5
        rounded = min(max(round(share * 10) / 10, 0.1), 1.0)
        said = pct or re.search(r"\bdoubl|\bhalf\b|\bhalved\b", low)
        (found if said else assumed).append(f"Size: {rounded:.0%}" + (f" (the alert gives {share:.0%})" if abs(rounded - share) > 0.001 else ""))
        share = rounded
    return dict(kind=kind, target=target, start=start, duration=duration, severity=share, delay=delay, found=found, assumed=assumed)


def explain(d, dis, where, best, nothing, normal, reviewers, money, prepared=None):
    """Short answers built from the engine's results. `best` is a row of the options table."""
    lost = normal["net"] - nothing["net"]
    out = [f"**What happened.** {E.SCENARIOS[dis.kind]}: {where}, weeks {dis.weeks[0]} to {dis.weeks[-1]}. With no response and an equal "
           f"split, {nothing['service']:.0%} of packs arrive on time and ABC loses {money(lost)} of value against normal weeks."]
    if best["combo"]:
        out.append(f"**What to do.** {best['name']}. On-time delivery becomes {best['service']:.0%} for a recovery cost of "
                   f"{money(best['recovery_cost'])}. The value is {money(best['net'] - nothing['net'])} better than no response.")
    else:
        out.append(f"**What to do.** No recovery action pays for itself. Share the packs by contract terms instead of equally, which is "
                   f"worth {money(best['net'] - nothing['net'])}.")
    if best["hard_breach"] > 0.5:
        out.append(f"**Escalate.** {best['hard_breach']:,.0f} hospital packs still cannot be delivered on time. This is a hard commitment, "
                   "so senior leadership must decide.")
    else:
        out.append("**Hard commitments.** Every hospital pack arrives on time." + (
            f" An equal split would miss {nothing['hard_breach']:,.0f}." if nothing["hard_breach"] > 0.5 else ""))
    if best["lost"] > nothing["lost"] + 0.5:
        out.append(f"**Check this trade-off.** The plan cancels {best['lost']:,.0f} packs on purpose, worth {money(best['revenue_lost'])} of "
                   f"revenue, because serving them would cost more than it earns. No response would cancel {nothing['lost']:,.0f}.")
    elif best["lost"] > 0.5:
        out.append(f"**What it does not fix.** {best['lost']:,.0f} packs are still cancelled, worth {money(best['revenue_lost'])} of revenue.")
    if prepared:
        out.append("**Next time.** " + prepared)
    out.append("**Who must sign.** " + ", ".join(reviewers) + ".")
    return out


def summary(title, points, data_note, plain=True):
    """The executive summary as text for an email or a slide."""
    body = "\n\n".join(p.replace("**", "") if plain else p for p in points)
    return f"DRAFT FOR REVIEW: {title}\n\n{body}\n\n{data_note}\nWritten from fixed templates. A person must check it before it is sent.\n"
