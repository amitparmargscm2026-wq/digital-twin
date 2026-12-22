"""Approval steps and the decision log.

The log is a text file with one line per event. Each line carries a fingerprint of the
line before it, so if anyone edits or deletes an old line, `verify` reports it.
Nothing in this file carries out a recovery action. It only records what people decide.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from pathlib import Path

LOG_FILE = Path(__file__).parent / "logs" / "decision_log.jsonl"


def _fingerprint(event):
    body = {k: v for k, v in event.items() if k != "fingerprint"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def read_log(path=LOG_FILE):
    if not Path(path).exists():
        return []
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def write_event(kind, decision_id, person, role, details, path=LOG_FILE):
    log = read_log(path)
    event = dict(number=len(log) + 1, time=datetime.now().astimezone().isoformat(timespec="seconds"),
                 kind=kind, decision_id=decision_id, person=person, role=role, details=details,
                 previous=log[-1]["fingerprint"] if log else "start")
    event["fingerprint"] = _fingerprint(event)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")
    return event


def verify(path=LOG_FILE):
    """Returns the number of the first changed line, or None when the log is intact."""
    previous = "start"
    for i, event in enumerate(read_log(path), 1):
        if event["previous"] != previous or event["fingerprint"] != _fingerprint(event) or event["number"] != i:
            return i
        previous = event["fingerprint"]
    return None


def needed_reviewers(data, combo, result, is_override, ev_lost):
    """Who must sign, and why. Follows the hierarchy in the project brief."""
    need = {"Sales": "Reviews every allocation", "Finance": "Reviews every allocation"}
    for lever in combo:
        for role in str(data.levers.validated_by[lever]).split(";"):
            role = role.strip()
            name = data.levers.name[lever]
            need[role] = f"{need[role]}, {name}" if role in need else f"Validates: {name}"
    if ev_lost > 0.5:
        need.setdefault("Legal/Commercial", "Orders under a penalty contract would be cancelled")
    why = []
    if "RENEG" in combo:
        why.append("delivery terms agreed with a customer would change")
    if is_override:
        why.append("the planner is overriding the recommendation")
    if result["hard_breach"] > 0.5:
        why.append("a hard commitment cannot be met")
    if result["recovery_cost"] > data.values["leadership_threshold"]:
        why.append("the recovery cost is above the senior approval limit")
    if ev_lost > 0.5:
        why.append("contract orders would be cancelled")
    if why:
        need["Senior leadership"] = "Because " + " and ".join(why)
    return need


def could_auto_approve(data, combo, result, is_override, ev_lost):
    """Low impact only. The app flags it, but a person must still approve."""
    return (result["recovery_cost"] <= data.values["auto_approval_limit"] and "RENEG" not in combo and not is_override
            and result["hard_breach"] < 0.5 and ev_lost < 0.5)


def tasks(decision, today=None):
    """The actions of one decision with owner, due date and status. Overdue is worked out, never typed."""
    today, out = str(today or date.today()), []
    for a in decision["actions"]:
        a = dict(what=a, owner="", due="") if isinstance(a, str) else dict(a)    # logs from older versions hold plain text
        t = {"status": "Open", "note": "", "by": "", **a, **decision["updates"].get(a["what"], {})}
        if t["status"] != "Done" and t["due"] and t["due"] < today:
            t["status"] = "Overdue"
        out.append(t)
    return out


def decisions(path=LOG_FILE):
    """Current state of every decision, rebuilt from the log."""
    out = {}
    for e in read_log(path):
        i = e["decision_id"]
        if e["kind"] == "submitted":
            out[i] = dict(id=i, time=e["time"], by=e["person"], signed={}, updates={}, **e["details"])
        elif i in out and e["kind"] == "sign-off":
            out[i]["signed"][e["role"]] = dict(person=e["person"], **e["details"])
        elif i in out and e["kind"] == "action closed":
            out[i]["updates"][e["details"]["action"]] = dict(status="Done", by=e["person"], note=e["details"]["note"])
        elif i in out and e["kind"] == "action updated":
            new = {k: v for k, v in e["details"].items() if k != "action"}
            out[i]["updates"][e["details"]["action"]] = dict(by=e["person"], **new)
    for d in out.values():
        answers = [s["answer"] for s in d["signed"].values()]
        waiting = [r for r in d["reviewers"] if r not in d["signed"]]
        d["waiting"] = waiting
        d["tasks"] = tasks(d)
        d["status"] = ("Rejected" if "Reject" in answers else "Waiting for approval" if waiting
                       else "Closed" if all(t["status"] == "Done" for t in d["tasks"]) else "Approved")
    return out


def next_id(path=LOG_FILE):
    return f"D{len(decisions(path)) + 1:03d}"
