"""Builds the cases the model learns from, then measures the model. Run with:  python train_ai.py
To measure again without building new cases (about a minute):  python train_ai.py --measure

Everything is seeded, so the same command gives the same cases. It uses all processor cores but one.
"""
import json
import os

os.environ.setdefault("OMP_NUM_THREADS", "1")
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np

import ai
import engine as E

# name: (how many, first seed, kind of case)
SETS = {"train": (6000, 1_000_000, {}),            # what the model learns from
        "tune": (600, 2_000_000, {}),              # used to choose the settings
        "new": (600, 6_000_000, {}),               # new disruptions, never seen
        "pair": (600, 4_000_000, dict(pair=True)),    # two problems at once. No training case has two
        "long": (900, 5_000_000, dict(longer=True))}  # 7 to 10 weeks, longer than nearly all training cases


def one(job):
    """One case: what could be seen, how each plan did, the calculator's advice, type, true length, source's guess."""
    name, i = job
    _, seed, kind = SETS[name]
    d, rng = _data(), np.random.default_rng(seed + i)
    dd, dis, week, estimate = ai.random_case(rng, d, **kind)
    seen = ai.reports(dis, week, rng)
    x = {**ai.observe(dd, dis, week, estimate, seen), **ai.look_ahead(dd, dis, week, seen, d)}
    guess = -1 if name == "train" else ai.COMBOS.index(ai.engine_guess(dd, dis, week, estimate, seen, d))
    return list(x.values()), ai.outcomes(dd, dis, week), guess, ai.KINDS.index(dis.kind), dis.duration, estimate or -1


def vote(job):
    """The length vote for one test case. The lengths come from the training cases only."""
    name, i, lengths = job
    _, seed, kind = SETS[name]
    d, rng = _data(), np.random.default_rng(seed + i)
    dd, dis, week, estimate = ai.random_case(rng, d, **kind)
    return ai.length_vote(dd, dis, week, ai.reports(dis, week, rng), d, lengths.range(estimate, week - dis.start))


_cache = []


def _data():
    if not _cache:
        _cache.append(E.load_data())
    return _cache[0]


def build():
    out = {}
    with ProcessPoolExecutor(max((os.cpu_count() or 2) - 1, 1)) as pool:
        for name, (n, _, _) in SETS.items():
            rows = list(pool.map(one, [(name, i) for i in range(n)], chunksize=20))
            for key, col in zip(("x", "y", "guess", "kind", "length", "estimate"), zip(*rows)):
                out[f"{name}_{key}"] = np.array(col, dtype=np.float32 if key in "xy" else np.int16)
            if name != "train":
                lengths = ai.Lengths(out["train_length"], out["train_estimate"])
                out[f"{name}_vote"] = np.array(list(pool.map(vote, [(name, i, lengths) for i in range(n)], chunksize=20)), np.float32)
            print(name, n, "cases", flush=True)
    return out


# ---------------------------------------------------------------- measuring
def measure(gain, pick):
    """How much of the possible gain a way of choosing gets. The possible gain is the best plan with full hindsight."""
    best, got = gain.max(1), gain[np.arange(len(gain)), pick]
    return dict(captured=float(got.sum() / best.sum()), average_gain=float(got.mean()), missed=float((best - got).mean()),
                worse_than_nothing=float((got < -1000).mean()))


def vote_only(votes):
    votes = votes.copy()
    votes[:, 0] += ai.MIN_GAIN
    return votes.argmax(1)


def evaluate(z):
    gain = {s: z[f"{s}_y"] - z[f"{s}_y"][:, :1] for s in SETS}
    model = ai.Advisor(z["train_x"], z["train_y"])
    always = int(gain["train"].mean(0).argmax())
    out = dict(cases={s: len(gain[s]) for s in SETS}, always=list(ai.COMBOS[always]), tests={})
    for s in ("new", "pair", "long"):
        n, g = len(gain[s]), gain[s]
        pick = model.choose(z[f"{s}_x"], z[f"{s}_vote"])
        lead = g[np.arange(n), pick] - g[np.arange(n), z[f"{s}_guess"]]
        rng = np.random.default_rng(0)
        spread = np.percentile([lead[rng.integers(0, n, n)].mean() for _ in range(2000)], [2.5, 97.5])
        out["tests"][s] = dict(ai=measure(g, pick), engine=measure(g, z[f"{s}_guess"]),
                               forest_alone=measure(g, model.choose(z[f"{s}_x"])), vote_alone=measure(g, vote_only(z[f"{s}_vote"])), always=measure(g, np.full(n, always)),
                               possible=float(g.max(1).mean()), lead=float(lead.mean()), lead_range=[float(v) for v in spread],
                               needs_action=float((g.max(1) > 1000).mean()))
    # leave one type out: the model that is tested on shutdowns has never seen a shutdown, and so on
    pick = np.zeros(len(gain["new"]), int)
    by_type = {}
    for k, name in enumerate(ai.KINDS):
        learn, test = z["train_kind"] != k, z["new_kind"] == k
        pick[test] = ai.Advisor(z["train_x"][learn], z["train_y"][learn]).choose(z["new_x"][test], z["new_vote"][test])
        g = gain["new"][test]
        by_type[name] = dict(cases=int(test.sum()), ai=measure(g, pick[test]), engine=measure(g, z["new_guess"][test]))
    out["tests"]["unseen_type"] = dict(ai=measure(gain["new"], pick), by_type=by_type)
    # learning from experience, for the forest alone: add the first cases of a world where disruptions last longer, test on the last 600
    test, out["learning"] = slice(300, None), []
    for n in (0, 25, 50, 100, 200, 300):
        x, y = (np.concatenate([z[f"train_{c}"], z[f"long_{c}"][:n]]) for c in "xy")
        m = ai.Advisor(x, y, np.r_[np.ones(len(z["train_x"])), np.full(n, 10.0)])
        out["learning"].append(dict(added=n, **measure(gain["long"][test], m.choose(z["long_x"][test]))))
    return out


if __name__ == "__main__":
    if "--measure" not in sys.argv:
        np.savez_compressed(ai.CASES_FILE, **build())
    result = evaluate(dict(np.load(ai.CASES_FILE)))
    ai.REPORT_FILE.write_text(json.dumps(result, indent=1), encoding="utf-8")
    print(json.dumps(result, indent=1))
