"""Supply network digital twin: the screens. Run with:  python -m streamlit run app.py"""
import json
from datetime import date
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

import ai
import assistant as A
import dashboard as D
import engine as E
import governance as G
import planner as P

st.set_page_config(page_title="ABC Components digital twin", layout="wide")

GREY, ORANGE, BLUE = "#8a8a8a", "#f47230", "#257de0"      # normal, disrupted, with plan
STATUS = {"ok": ("#0aac23", "✓"), "watch": ("#fbb315", "!"), "bad": ("#dc3c3d", "✕")}
INK, SOFT, GRID = "#191919", "#666666", "#e6e6e6"
STEPS = ["Ask the assistant", "Dashboard", "Read an alert", "1 Network", "2 Impact", "3 Options", "4 Recommendation", "5 Prepare",
         "6 Approval and log", "7 KPIs", "8 Proof", "9 Data", "10 AI model"]


# ---------------------------------------------------------------- helpers
def money(x):
    sign, x = ("−" if x < 0 else ""), abs(x)
    if x >= 1e7:
        return f"{sign}₹{x / 1e7:.2f} crore"
    if x >= 1e5:
        return f"{sign}₹{x / 1e5:.1f} lakh"
    return f"{sign}₹{x:,.0f}"


def units(x):
    return f"{x:,.0f}"


def style(fig, height=300, **kw):
    fig.update_layout(height=height, margin=dict(l=10, r=10, t=36, b=10), plot_bgcolor="white",
                      paper_bgcolor="white", font=dict(color=INK, size=13), hovermode="x unified",
                      legend=dict(orientation="h", y=1.14, x=0), **kw)
    fig.update_xaxes(showgrid=False, linecolor=GRID, title_font_color=SOFT)
    fig.update_yaxes(gridcolor=GRID, zeroline=False, rangemode="tozero", title_font_color=SOFT)
    return fig


def show(fig, key):
    st.plotly_chart(fig, key=key, config={"displayModeBar": False}, width="stretch")


def lines(series, title):
    """series: list of (name, values by week, colour, dash)"""
    fig = go.Figure()
    for name, s, colour, dash in series:
        fig.add_scatter(x=list(s.index), y=list(s), name=name, mode="lines",
                        line=dict(color=colour, width=2, dash=dash), hovertemplate="%{y:,.0f}")
    fig.update_xaxes(title="Week", dtick=1)
    if dis.kind != "none":
        fig.add_vrect(x0=dis.weeks[0] - 0.5, x1=dis.weeks[-1] + 0.5, fillcolor="#f2f2f2", line_width=0, layer="below")
    return style(fig, title=dict(text=title, font_size=14, y=0.98))


def bars(names, values, colours, height=None):
    fig = go.Figure(go.Bar(y=names, x=[v / 1e7 for v in values], orientation="h", marker_color=colours,
                           text=[money(v) for v in values], textposition="outside", cliponaxis=False,
                           hovertemplate="%{y}: %{text}<extra></extra>", width=0.55))
    top = max(max(values) / 1e7, 0.1)
    fig.update_xaxes(range=[min(0, min(values) / 1e7 * 1.3), top * 1.25], title="₹ crore over 12 weeks")
    fig.update_yaxes(autorange="reversed")
    style(fig, height or 70 + 42 * len(names))
    fig.update_layout(hovermode="closest", margin=dict(l=10, r=10, t=10, b=10))
    return fig


# ---------------------------------------------------------------- cached calculations
@st.cache_data(show_spinner="Reading the Excel file…")
def read_data(stamp):
    return E.load_data()


@st.cache_data(show_spinner="Testing every combination of recovery actions…", max_entries=30)
def run(stamp, case, dis, decision_week):
    d = E.load_data().case(case)
    base = E.solve_plan(d)
    table, plans = E.evaluate_all(d, dis, decision_week, base)
    # what happens with no tool: no action, build as early as possible, share equally
    today = E.best_simple_rule(d, dis, (), decision_week, base, "pro_rata", plans[()])
    best = table.iloc[0].combo
    rules = {r: E.kpis(*E.best_simple_rule(d, dis, best, decision_week, base, r, plans[best])) for r in ("pro_rata", "fcfs")}
    return d, base, table, plans, today, rules


@st.cache_data(show_spinner="Re-testing the advice with low and high values…", max_entries=30)
def run_sensitivity(stamp, case, dis, decision_week, combo):
    return E.sensitivity(E.load_data().case(case), dis, decision_week, combo)


@st.cache_data(show_spinner="Testing what ABC could have prepared…", max_entries=30)
def run_prepare(stamp, case, dis, decision_week):
    return E.prepare_options(E.load_data().case(case), dis, decision_week)


# ---------------------------------------------------------------- network picture
def network_figure(plan, orders, base, base_orders):
    d = plan.data
    now, normal = E.weekly(plan, orders), E.weekly(base, base_orders)
    mats, plants, custs = d.materials.index, d.plants.index, d.customers.index
    pos = {}
    left = list(mats) + ["HUB"]
    for i, n in enumerate(left):
        pos[n] = (0, 3 - i * 3 / (len(left) - 1))
    for i, p in enumerate(plants):
        pos[p] = (1, 2.3 - i * 1.6)
    pos["FG"] = (2, 1.5)
    for i, c in enumerate(custs):
        pos[c] = (3, 3 - i * 3 / max(len(custs) - 1, 1))
    side = ["middle left" if x == 0 else "middle right" if x == 3 else "top center" for x, _ in pos.values()]
    links = [(m, p) for m in mats for p in plants] + [("HUB", p) for p in plants] + \
            [(p, "FG") for p in plants] + [("FG", c) for c in custs]

    def grade(share):
        return "ok" if share >= 0.95 else "watch" if share >= 0.5 else "bad"

    def state(t):
        colours, text = [], []
        for n in pos:
            if n in mats:
                got, usual = now[f"arrive_{n}"][t] + now[f"extra_{n}"][t], normal[f"arrive_{n}"][t]
                g = grade(got / usual if usual > 0.5 else 1)
                label = f"{d.materials.name[n]}<br>{units(got)} arrive"
            elif n == "HUB":
                left = sum(d.inventory.reserve_hub_stock[m] for m in mats) - sum(
                    q for k, q in plan.x.items() if k[0] == "HUB" and k[-1] <= t)
                g, label = "ok", f"Reserve hub<br>{units(left)} spare parts"
            elif n in plants:
                g = grade(now[f"make_{n}"][t] / max(normal[f"make_{n}"][t], 1))
                label = f"{d.plants.name[n]}<br>{units(now[f'make_{n}'][t])} packs built"
            elif n == "FG":
                g = grade(now.fg[t] / max(normal.fg[t], 1))
                label = f"Finished stock<br>{units(now.fg[t])} packs"
            else:
                s = now[f"service_{n}"][t]
                g, label = grade(s), f"{d.customers.name[n]}<br>{s:.0%} on time"
            colours.append(STATUS[g][0])
            text.append((STATUS[g][1], label))
        return colours, text

    xs, ys = [p[0] for p in pos.values()], [p[1] for p in pos.values()]

    def traces(t):
        colours, text = state(t)
        return [go.Scatter(x=xs, y=ys, mode="markers+text", marker=dict(size=30, color=colours),
                           text=[f"<b>{i}</b>" for i, _ in text], textfont=dict(color="white", size=16),
                           hoverinfo="skip", showlegend=False),
                go.Scatter(x=[x + {0: -0.09, 3: 0.09}.get(x, 0) for x in xs],
                           y=[y + (0.17 if 0 < x < 3 else 0) for x, y in zip(xs, ys)], mode="text", text=[l for _, l in text],
                           textposition=side, textfont=dict(color=INK, size=12),
                           hoverinfo="skip", showlegend=False)]

    fig = go.Figure()
    lx, ly = [], []
    for a, b in links:
        lx += [pos[a][0], pos[b][0], None]
        ly += [pos[a][1], pos[b][1], None]
    fig.add_scatter(x=lx, y=ly, mode="lines", line=dict(color="#cfcfcf", width=1.5), hoverinfo="skip", showlegend=False)
    first = 1
    for tr in traces(first):
        fig.add_trace(tr)
    weeks = range(1, E.WEEKS + 1)
    fig.frames = [go.Frame(data=traces(t), traces=[1, 2], name=str(t)) for t in weeks]
    go_now = dict(mode="immediate", frame=dict(duration=0, redraw=True), transition=dict(duration=0))
    fig.update_layout(
        height=500, margin=dict(l=10, r=10, t=30, b=10), plot_bgcolor="white", paper_bgcolor="white",
        xaxis=dict(visible=False, range=[-0.75, 3.6]), yaxis=dict(visible=False, range=[-0.4, 3.7]),
        updatemenus=[dict(type="buttons", direction="left", x=0, y=-0.03, xanchor="left", yanchor="top", showactive=False,
                          buttons=[dict(label="▶ Play", method="animate",
                                        args=[None, dict(frame=dict(duration=1100, redraw=True), fromcurrent=True,
                                                         transition=dict(duration=0))]),
                                   dict(label="Pause", method="animate", args=[[None], go_now])])],
        sliders=[dict(active=0, x=0.2, len=0.8, y=0, currentvalue=dict(prefix="Week ", font=dict(size=15)),
                      steps=[dict(label=str(t), method="animate", args=[[str(t)], go_now]) for t in weeks])])
    for x, name in enumerate(["Suppliers and reserve", "Plants", "Finished packs", "Customers"]):
        fig.add_annotation(x=x, y=3.6, text=f"<b>{name}</b>", showarrow=False, font=dict(color=SOFT))
    return fig


STATUS_KEY = "✓ green: at least 95% of normal · ! yellow: 50% to 95% · ✕ red: below 50%. Parts also turn yellow when ABC orders less"


# ---------------------------------------------------------------- side panel
stamp = E.DATA_FILE.stat().st_mtime if E.DATA_FILE.exists() else 0
try:
    data = read_data(stamp)
except Exception as err:
    st.error(f"The input file could not be used. {err}")
    st.info("To go back to the original file, run this in the VS Code terminal: python make_data.py")
    st.stop()

STATE = st.session_state
if "kind" not in STATE:
    STATE.kind, STATE.start = "shutdown", 3
for k, (length, share) in A.USUAL.items():    # each disruption remembers its own settings
    STATE.setdefault(f"target_{k}", A.usual_target(data, k))
    STATE.setdefault(f"dur_{k}", length)
    STATE.setdefault(f"sev_{k}", round(share * 100))
STATE.setdefault("delay", 3)
for k in ("kind", "start", "delay", *(f"{a}_{b}" for a in ("target", "dur", "sev") for b in A.USUAL)):
    STATE[k] = STATE[k]    # keeps a setting alive while its control is off the screen


def use_scenario(s):
    """Copy a scenario read by the assistant into the panel on the left."""
    STATE.kind, STATE.start, STATE.delay = s["kind"], s["start"], s["delay"]
    STATE[f"target_{s['kind']}"], STATE[f"dur_{s['kind']}"] = s["target"], s["duration"]
    STATE[f"sev_{s['kind']}"] = round(s["severity"] * 100)
    STATE.loaded = True


# ---------------------------------------------------------------- the planning assistant
@st.cache_resource(show_spinner="The model is learning from its cases. This takes a few seconds…")
def desk(stamp, trained):
    """The twin and the trained model, shared by everyone who has the app open."""
    return P.Desk(E.load_data(), *ai.load_advisor())


def open_charts(issue, length):
    """Copy an issue into the panel on the left and go to the charts."""
    x = issue.dis
    use_scenario(dict(kind=x.kind, start=x.start, target=x.target, duration=min(length, 6), severity=x.severity, delay=x.delay_weeks))
    STATE.loaded, STATE.step = False, "Dashboard"


def benefit_chart(study, d):
    """How much better than no action each alternative is, for a short, a likely and a long disruption."""
    fig, team = go.Figure(), desk(stamp, ai.CASES_FILE.stat().st_mtime)
    lengths = list(dict.fromkeys(study.lengths))
    for title, p, colour in zip(P.NAMES, study.picks, (BLUE, "#0e3d7e", "#9ec5f4")):
        if p["combo"]:
            y = [team.gain(study, p["combo"], n) for n in lengths]
            fig.add_bar(name=title, x=[f"Lasts {P.weeks(n)}" for n in lengths], y=[v / 1e7 for v in y], marker_color=colour,
                        text=[P.money(v) for v in y], textposition="outside", cliponaxis=False,
                        hovertemplate=title + ": %{text}<extra></extra>")
    style(fig, 290)
    fig.update_layout(hovermode="closest", bargap=0.35, bargroupgap=0.08)
    fig.update_yaxes(title="Benefit over no action, ₹ crore")
    return fig


def page_talk():
    team = desk(stamp, ai.CASES_FILE.stat().st_mtime)
    if "talk" not in STATE:
        st.subheader("Who is planning today?")
        with st.form("login"):
            a, b = st.columns(2)
            name = a.text_input("Your name")
            role = b.selectbox("Your role", list(P.ROLES))
            if st.form_submit_button("Start", type="primary"):
                if name.strip():
                    STATE.talk = P.Talk(team, name, role, log=G.LOG_FILE)
                    STATE.chat = [("assistant", STATE.talk.hello())]
                    st.rerun()
                st.error("Please enter your name.")
        st.caption("There is no password in this version. Your role decides which issues come first.")
        return
    talk = STATE.talk
    a, b = st.columns([4, 1], vertical_alignment="center")
    a.caption(f"{talk.name}, {talk.role}. Simulated week {P.TODAY}. The issues are examples, not live news, and all data is illustrative.")
    if b.button("Change user"):
        del STATE["talk"], STATE["chat"]
        st.rerun()
    for i, (who, m) in enumerate(STATE.chat):
        with st.chat_message(who):
            if who == "user":
                st.text(m)
                continue
            st.markdown(m.text)
            if m.table is not None:
                st.table(m.table.set_index(m.table.columns[0]))
            if m.chart is not None:
                show(benefit_chart(m.chart, team.d), f"chat_{i}")
    last = STATE.chat[-1][1]
    said = None
    with st.container(horizontal=True):
        for j, text in enumerate(last.buttons):
            if st.button(text, key=f"quick_{len(STATE.chat)}_{j}"):
                said = text
        if talk.now and not talk.now.issue.dis.also:
            st.button("Show this issue on the charts", key=f"charts_{len(STATE.chat)}", on_click=open_charts,
                      args=(talk.now.issue, talk.now.lengths[1]))
    said = st.chat_input("Type a question, or tell me about a new problem") or said
    if said:
        with st.spinner("Working it out…"):
            STATE.chat += [("user", said), ("assistant", talk.reply(said))]
        st.rerun()


# ---------------------------------------------------------------- 10 the trained model
def page_model():
    r = ai.report()
    t, n = r["tests"], r["cases"]
    st.subheader("How the AI model learned, and how good it is")
    st.markdown(f"""
1. The twin invented **{n['train']:,} disruptions**, each in a slightly different network, with different stock, prices and lengths.
2. For each one it worked out how all **128 plans** would have turned out.
3. The model learned two things from this: **which plans did well** in which situations, and **how long** disruptions really last.
4. For a new issue, two votes count half each. **Experience:** a random forest finds the most similar past cases and checks which plans did best in them. **Look ahead:** the twin runs each plan for a short, a likely and a long disruption, using the lengths the model learned.""")
    st.markdown("**Test on disruptions it never saw**")
    st.write("The score is the share of the possible gain that each method gets. 100% means choosing the perfect plan every time, "
             "which needs to know the future.")
    rows = [("New disruptions", "new"), ("Two problems at once", "pair"), ("Much longer, 7 to 10 weeks", "long"), ("A type it was never shown", "unseen_type")]
    fig = go.Figure()
    methods = (("AI model", "ai", BLUE), ("Calculator with a sensible guess of the length", "engine", "#8a8a8a"),
               ("Always the same plan", "always", "#d0d0d0"))
    for name, key, colour in methods:
        y = [t[s].get(key, t["new"][key])["captured"] * 100 for _, s in rows]    # the fourth test uses the same cases as the first
        fig.add_bar(name=name, x=[x for x, _ in rows], y=y, marker_color=colour, text=[f"{v:.0f}%" for v in y], textposition="outside",
                    cliponaxis=False, hovertemplate=name + ": %{y:.1f}%<extra></extra>")
    style(fig, 340)
    fig.update_layout(hovermode="closest", bargap=0.3, bargroupgap=0.08)
    fig.update_yaxes(title="Share of the possible gain (%)", range=[0, 110])
    show(fig, "model_tests")
    low, high = t["new"]["lead_range"]
    st.markdown(f"""
- **New disruptions** ({n['new']} cases): the model gets {t['new']['ai']['captured']:.0%} and the calculator {t['new']['engine']['captured']:.0%}. """
                + ("The gap is too small to call the model better here." if low < 0 else "The model is better, and the gap is larger than chance.") + f"""
- **Two problems at once** ({n['pair']} cases): no training case had two. The model gets {t['pair']['ai']['captured']:.0%} against {t['pair']['engine']['captured']:.0%}.
- **Much longer** ({n['long']} cases): the model gets {t['long']['ai']['captured']:.0%} against {t['long']['engine']['captured']:.0%}. The calculator must trust one guess of the length, and here the guess is often far too short.
- **A type it was never shown:** we removed one type from the training, tested on it, and repeated this for all eight types. The model gets {t['unseen_type']['ai']['captured']:.0%} against {t['new']['engine']['captured']:.0%}.""")
    with st.expander("What does each vote add?"):
        st.dataframe(pd.DataFrame({"Test": [x for x, k in rows[:3]], "Both votes": [f"{t[k]['ai']['captured']:.0%}" for _, k in rows[:3]],
                                   "Experience only": [f"{t[k]['forest_alone']['captured']:.0%}" for _, k in rows[:3]],
                                   "Look ahead only": [f"{t[k]['vote_alone']['captured']:.0%}" for _, k in rows[:3]]}), hide_index=True, width="stretch")
        st.write("The two are close. Together they are best when two problems happen at once. For very long disruptions, looking ahead alone does slightly better.")
    st.markdown("**By type, when the model was never shown that type**")
    kinds = t["unseen_type"]["by_type"]
    st.dataframe(pd.DataFrame({"Type": [E.SCENARIOS[k] for k in kinds], "Test cases": [v["cases"] for v in kinds.values()],
                               "Model": [f"{v['ai']['captured']:.0%}" for v in kinds.values()],
                               "Calculator with a guess": [f"{v['engine']['captured']:.0%}" for v in kinds.values()],
                               "Model misses, per case": [money(v["ai"]["missed"]) for v in kinds.values()]}), hide_index=True, width="stretch")
    st.caption("Low scores on small amounts matter less, so read the score together with the rupees missed. Each type has fewer than 100 cases, so these are rough.")
    a, b = st.columns(2)
    a.markdown("""**What it is told**
- First reports of the problem, which can be wrong by about 12%
- Stock, demand, plant capacity and prices
- The source's guess of the length, only in half of the cases
- Three quick runs of the twin: what if it lasts 2, 4 or 7 weeks""")
    b.markdown("""**What stays hidden from it**
- How long the disruption will really last
- How soon the backup supplier and the substitute cell will be ready
- How much the backup supplier can really send
- Which plan is the right one""")
    more = {x["added"]: x["captured"] for x in r["learning"]}
    st.info(f"**The main limit.** The model learned from our own simulator, so it still reflects our assumptions. Real records of past disruptions would "
            f"reduce this. In a test world where disruptions last longer than we assumed, adding {max(more)} cases from that world raised the score of the experience part from "
            f"{more[0]:.0%} to {more[max(more)]:.0%}. With 50 cases there was {'no clear gain' if more[50] - more[0] < 0.01 else 'already a gain'}, so it needs many records.")
    st.caption("The model advises no action when it expects a gain below " + money(ai.MIN_GAIN) + ". To repeat these tests: python train_ai.py --measure")


st.header("Supply network digital twin")
step = st.segmented_control("Step", STEPS, default=None if "step" in STATE else STEPS[0], label_visibility="collapsed", key="step") or STEPS[0]
if step in ("Ask the assistant", "10 AI model"):    # these two do not use the panel on the left
    (page_talk if step == "Ask the assistant" else page_model)()
    st.stop()

with st.sidebar:
    st.header("What goes wrong?")
    kind = st.selectbox("Disruption", list(E.SCENARIOS), format_func=E.SCENARIOS.get, key="kind")
    group = A.target_group(data, kind)
    ask = {"capacity": "Which plant", "imbalance": "Which plant goes short", "surge": "Which customer"}.get(kind, "Which part")
    target = st.selectbox(ask, list(group.index), format_func=group.name.get, key=f"target_{kind}")
    start = st.slider("Starts in week", 2, 8, key="start")
    duration = st.slider("Lasts how many weeks", 1, 6, key=f"dur_{kind}")
    severity, delay = 100, 3
    if kind == "logistics":
        delay = st.slider("Shipments are late by (weeks)", 1, 5, key="delay")
    else:
        words = {"capacity": "Capacity lost (%)", "surge": "Extra demand (%)", "quality": "Stock put on hold (%)",
                 "imbalance": "Its parts sent to the other plant (%)", "cost": "Price rise (%)"}
        severity = st.slider(words.get(kind, "Supply lost (%)"), 10, 100, step=10, key=f"sev_{kind}")
    st.header("How do we respond?")
    wait = st.slider("Weeks lost before deciding", 0, 4, 0,
                     help="Recovery actions can only start after the decision. Slide this to see what waiting costs.")
    case = st.radio("Cost assumptions", ["low", "base", "high"], index=1, horizontal=True)
    st.caption("All data is illustrative. It is not ABC Components or Infosys data.")

dis = E.Disruption(kind, start, duration, severity / 100, target, delay)
decision_week = start + wait
try:
    d, base, table, plans, (today, equal_orders), rule_results = run(stamp, case, dis, decision_week)
except RuntimeError as err:
    st.error(f"{err}. Try a shorter disruption, or check the numbers in the Excel file.")
    st.stop()

best = table.iloc[0]
best_plan, nothing = plans[best.combo], plans[()]
base_orders, best_orders, nothing_orders = E.deliveries(base), E.deliveries(best_plan), E.deliveries(nothing)
normal_k, equal_k, nothing_k = E.kpis(base), E.kpis(today, equal_orders), E.kpis(nothing)

where = {**d.materials.name, **d.plants.name, **d.customers.name}[target]
size = f"{delay} weeks late" if kind == "logistics" else f"{severity}%"
st.markdown(f"**{E.SCENARIOS[kind]}: {where}**, starts in week {dis.weeks[0]}, ends after week {dis.weeks[-1]}, size {size}. "
            f"Decision in week {decision_week}. One period is one week.")


# ---------------------------------------------------------------- dashboard
def page_dashboard():
    a, b = st.columns([4, 1], vertical_alignment="bottom")
    view = a.radio("Show", ["Normal", "Disrupted, no response", "With the recommended plan"], index=2, horizontal=True, key="dash_view")
    play = b.toggle("Play the weeks", help="Moves forward one week every two seconds, then starts again.")
    st.fragment(dashboard_week, run_every=2 if play else None)(view, play)


def dashboard_week(view, play):
    plan, orders = {"Normal": (base, base_orders), "Disrupted, no response": (today, equal_orders),
                    "With the recommended plan": (best_plan, best_orders)}[view]
    if "week" not in st.session_state:
        st.session_state.week = min(dis.start + 4, E.WEEKS)
    elif play:
        st.session_state.week = st.session_state.week % E.WEEKS + 1
    t = st.slider("Week", 1, E.WEEKS, key="week")
    k, x = E.kpis(plan, orders), D.weekly_numbers(plan, orders)
    i, normal = t - 1, D.weekly_numbers(base, base_orders)
    waiting = {n: v["waiting"] for n, v in G.decisions().items() if v["status"] == "Waiting for approval"}
    level = lambda now, usual: "ok" if now >= 0.95 * usual else "watch" if now >= 0.5 * usual else "bad"
    st.html(D.tiles_html([
        ("Revenue", D.short_money(x["revenue"][i]), "delivered this week", level(x["revenue"][i], normal["revenue"][i]), D.spark(x["revenue"], t, BLUE, 0)),
        ("Margin", D.short_money(x["margin"][i]), "before penalties", level(x["margin"][i], normal["margin"][i]), D.spark(x["margin"], t, BLUE, 0)),
        ("On time", f"{x['otif'][i]:.0%}", "of packs due this week", level(x["otif"][i], 1), D.spark(x["otif"], t, BLUE, 0)),
        ("Usable stock", units(x["stock"][i]), "packs and cells", level(x["stock"][i], normal["stock"][i]), D.spark(x["stock"], t, BLUE, 0)),
        ("Revenue at risk", D.short_money(x["risk"][i]), "weeks 1 to " + str(t), "bad" if x["risk"][i] > 1e5 else "ok", D.spark(x["risk"], t, ORANGE, 0)),
        ("Recovery cost", D.short_money(k["recovery_cost"]), "whole plan", None, ""),
        ("Approvals", str(len(waiting)), "waiting now", "watch" if waiting else "ok", "")]))
    l, m, r = st.columns([1, 1, 0.9])
    with l.container(border=True):
        st.markdown("**Revenue by customer, this week**")
        show(D.customer_map(plan, orders, t), "map_c")
    with m.container(border=True):
        st.markdown("**Shipments on the way**")
        show(D.shipment_map(plan, t), "map_s")
    with r.container(border=True):
        st.markdown("**Alerts**")
        with st.container(height=314, border=False):
            st.html(D.alerts_html(D.alerts(plan, orders, base, t, waiting)))
    l, m, r = st.columns([1, 1, 0.9])
    with l.container(border=True):
        st.markdown(f"**Revenue due in weeks 1 to {t}**")
        show(D.revenue_chart(plan, orders, t), "d_rev")
    with m.container(border=True):
        st.markdown("**Part shortages, this week**")
        show(D.shortage_chart(plan, t), "d_short")
    with r.container(border=True):
        st.markdown("**Plant capacity, this week**")
        show(D.capacity_chart(plan, t), "d_cap")
    st.caption("Simulated from illustrative data. No ERP or tracking system is connected. ✓ at least 95% of normal, ! 50% to 95%, "
               "✕ below 50%. Hover over a map or chart for details. Coastlines: Natural Earth.")


# ---------------------------------------------------------------- assistant
def contract_packs_lost(orders):
    """Cancelled packs that fall under a contract with a penalty."""
    return orders[orders.customer.map(lambda c: str(d.customers.commitment[c]).lower().startswith("soft"))].lost.sum()


def prepared_text(p):
    """One sentence that compares preparing with reacting."""
    react, ready = p[p.prepared.map(len) == 0].iloc[0], p[p.prepared.map(len) > 0].iloc[0]
    names = " and ".join(d.preparations.name[x].lower() for x in ready.prepared)
    gain = ready.value - react.value
    if gain > 0:
        return (f"Preparing before the disruption ({names}) would have been worth {money(gain)} more than reacting, after its cost of "
                f"{money(ready.preparation_cost)}.")
    return f"Preparing does not pay for this disruption. The best choice ({names}) ends {money(-gain)} below reacting."


def page_assistant():
    st.subheader("Paste an alert, get a scenario and a draft summary")
    st.caption("This assistant follows written rules. It is not an AI model, so it works offline and cannot invent a number. It prepares text "
               "and never approves, sends or starts anything.")
    pick = st.selectbox("Start from an example", ["Write my own"] + A.EXAMPLES)
    text = st.text_area("Alert", "" if pick == "Write my own" else pick, placeholder="For example: " + A.EXAMPLES[0], key=f"alert_{pick}")
    if text.strip():
        s = A.read_alert(d, text)
        if s is None:
            st.warning("No known problem was found in this text. Try words such as shutdown, shortage, late shipment, breakdown, extra demand, "
                       "quality hold, wrong plant or price rise, or use the panel on the left.")
        else:
            a, b = st.columns(2)
            a.markdown("**Read from the alert**\n" + "\n".join(f"- {x}" for x in s["found"]))
            b.markdown("**Not in the alert, please check**\n" + "\n".join(f"- {x}" for x in s["assumed"] or ["Nothing"]))
            st.button("Use this scenario", type="primary", on_click=use_scenario, args=(s,))
    if STATE.pop("loaded", False):
        st.success("The scenario is loaded in the panel on the left. The answer below is for it.")

    st.markdown(f"### Answer for: {E.SCENARIOS[kind].lower()}, {where}")
    lost = contract_packs_lost(best_orders)
    need = G.needed_reviewers(d, best.combo, best, False, lost)
    points = A.explain(d, dis, where, best, equal_k, normal_k, list(need), money, prepared_text(run_prepare(stamp, case, dis, decision_week)))
    for p in points:
        st.markdown(p)
    if G.could_auto_approve(d, best.combo, best, False, lost):
        st.info("Low impact: a future policy could auto-approve this plan. A person must still approve it today.")
    st.write("To send the plan for approval, open **6 Approval and log**. A person has to submit it and the people above have to sign.")
    draft = A.summary(f"{E.SCENARIOS[kind]}, {where}", points, "All figures are simulated from illustrative data, not ABC Components data.")
    with st.expander("Executive summary, ready to copy"):
        st.code(draft, language=None, wrap_lines=True)
        st.download_button("Download the summary", draft.encode("utf-8-sig"), "executive_summary.txt", "text/plain")


# ---------------------------------------------------------------- 1 normal network
def page_network():
    st.subheader("The network")
    st.write(f"{len(d.materials.index)} suppliers and 1 backup supplier, 1 reserve hub, {len(d.plants.index)} plants and "
             f"{len(d.customers.index)} customer groups. Each supplier ships to both plants, so there are "
             f"{len(d.materials.index) * len(d.plants.index)} normal transport lanes.")
    road = E.delivery_days(d)
    near = road.sort_values("km").drop_duplicates("customer").set_index("customer")
    st.dataframe(pd.DataFrame({"Customer": [d.customers.name[c] for c in d.customers.index],
                               "Delivery time": [f"{near.days[c]} days, {near.km[c]:,} km from {d.locations.city[near.plant[c]]}" for c in d.customers.index],
                               "Why they buy": [d.customers.why_they_buy[c] for c in d.customers.index],
                               "Commitment": [d.customers.commitment[c] for c in d.customers.index],
                               "Packs a week": [units(d.customers.demand_per_week[c]) for c in d.customers.index],
                               "Why this priority": [d.customers.why_this_priority[c] for c in d.customers.index]}),
                 hide_index=True, width="stretch")
    with st.expander("Delivery time from each plant to each customer"):
        table_km = pd.DataFrame({"From": road.plant.map(d.plants.name), "To": road.customer.map(d.customers.name),
                                 "City": road.customer.map(d.locations.city), "Road distance": road.km.map("{:,} km".format),
                                 "Days by truck": road.days})
        st.dataframe(table_km, hide_index=True, width="stretch")
        far = road.days.max()
        st.write(f"The longest trip takes {far} days at {d.values['truck_km_per_day']:g} km a day. "
                 + ("Every trip fits inside one week, so the model counts a pack as delivered in the week it is built. This is a simplification: "
                    "a pack built late in the week can arrive in the next one, and finished stock covers that gap."
                    if far <= 7 else "**Some trips take longer than a week, so the same-week delivery in this model is too optimistic for them.**"))
    view = st.radio("Show", ["Normal", "Disrupted, no response", "With the recommended plan"], horizontal=True)
    plan, orders = {"Normal": (base, base_orders), "Disrupted, no response": (today, equal_orders),
                    "With the recommended plan": (best_plan, best_orders)}[view]
    k = E.kpis(plan, orders)
    a, b, c, e = st.columns(4)
    a.metric("Delivered on time", f"{k['service']:.1%}")
    b.metric("Packs delivered", units(k["delivered"]))
    c.metric("Revenue", money(k["revenue"]))
    e.metric("Value", money(k["net"]), help="Margin on delivered packs, minus penalties and recovery costs.")
    show(network_figure(plan, orders, base, base_orders), f"net_{view}")
    st.caption(STATUS_KEY + ". Press Play to watch the 12 weeks.")
    if view == "Normal":
        ok = E.reconcile(base).ok.all()
        (st.success if ok else st.error)("The normal weeks add up: every part and pack is accounted for."
                                         if ok else "The normal weeks do not add up. See 8 Proof.")
    elif view.startswith("Disrupted"):
        st.caption("“No response” means no recovery action, with the shortage shared equally between customers.")


# ---------------------------------------------------------------- 2 impact
def page_impact():
    lost_value = normal_k["net"] - equal_k["net"]
    missed = equal_k["demand"] - equal_k["on_time"]
    st.subheader(f"If ABC does nothing, this costs {money(lost_value)}" if lost_value > 1e4
                 else f"If ABC does nothing, {units(missed)} packs miss their week" if missed > 0.5
                 else "Stock and spare capacity absorb this disruption")
    a, b, c, e = st.columns(4)
    a.metric("Delivered on time", f"{equal_k['service']:.1%}",
             f"{(equal_k['service'] - normal_k['service']) * 100:.1f} points")
    b.metric("Revenue at risk", money(equal_k["revenue_at_risk"]), help="Orders not delivered on time, whether late, "
             "cancelled or still open.")
    c.metric("Confirmed revenue loss", money(equal_k["revenue_lost"]), help="Only orders that customers cancelled. "
             "This is part of revenue at risk, so never add the two.")
    e.metric("Penalties", money(equal_k["penalty"]))
    st.caption("“Does nothing” means no recovery action, with the shortage shared equally between customers.")
    if equal_k["part_cost"] > 0.5:
        st.info(f"No parts are missing. The price rise adds {money(equal_k['part_cost'])} to the parts bill if ABC keeps ordering as usual, "
                "so the loss is in value and not in deliveries.")
    if equal_k["hard_breach"] > 0.5:
        st.error(f"**Escalate:** an equal split leaves {units(equal_k['hard_breach'])} ring-fenced hospital packs undelivered.")

    n, x = E.weekly(base, base_orders), E.weekly(today, equal_orders)
    part = target if target in d.materials.index else "CELL"
    l, r = st.columns(2)
    with l:
        show(lines([("Normal", n[f"arrive_{part}"], GREY, "dash"), ("Disrupted", x[f"arrive_{part}"], ORANGE, "solid")],
                   f"{d.materials.name[part]}s arriving"), "arr")
    with r:
        show(lines([("Normal", n[f"stock_{part}"], GREY, "dash"), ("Disrupted", x[f"stock_{part}"], ORANGE, "solid")],
                   f"{d.materials.name[part]}s in stock at the plants"), "stk")
    l, r = st.columns(2)
    made = lambda w: sum(w[f"make_{p}"] for p in d.plants.index)
    with l:
        show(lines([("Normal", made(n), GREY, "dash"), ("Disrupted", made(x), ORANGE, "solid")], "Packs built"), "mk")
    with r:
        show(lines([("Customer demand", x.demand, GREY, "dash"), ("Delivered on time", x.on_time, ORANGE, "solid")],
                   "Packs delivered on time"), "dl")
    st.caption("Grey band: the weeks of the disruption. Read the four charts in order to follow the problem from "
               "supplier to customer.")

    st.markdown("**On-time delivery by customer and week**")
    grid = pd.DataFrame({d.customers.name[c]: x[f"service_{c}"] for c in d.customers.index}).T
    fig = go.Figure(go.Heatmap(z=grid.values * 100, x=[f"W{w}" for w in grid.columns], y=list(grid.index), zmin=0, zmax=100,
                               colorscale=[[0, "#0e3d7e"], [0.5, "#519ced"], [1, "#e8f2fd"]], xgap=2, ygap=2,
                               texttemplate="%{z:.0f}%", hovertemplate="%{y}, %{x}: %{z:.0f}%<extra></extra>", showscale=False))
    fig.update_yaxes(autorange="reversed")
    fig.update_layout(height=230, margin=dict(l=10, r=10, t=10, b=10), font=dict(color=INK))
    show(fig, "heat")

    st.markdown("**By customer**")
    st.dataframe(customer_table(equal_orders), hide_index=True, width="stretch")
    use = made(x) / sum(d.plants.capacity_per_week.values())
    st.markdown(f"**Plant use:** {use.mean():.0%} of normal capacity on average, lowest in week {use.idxmin()} "
                f"at {use.min():.0%}.")

    st.markdown("**Which limits really hold ABC back?**")
    lim = E.binding_limits(nothing)
    if lim.empty:
        st.write("None. No single limit costs money in this case.")
    else:
        top = (lim.groupby(["limit", "where"]).agg(weeks=("week", lambda s: ", ".join(str(int(w)) for w in sorted(s.dropna()))),
                                                  value=("value", "max")).reset_index().sort_values("value", ascending=False))
        top["value"] = top.value.map(money)
        st.dataframe(top.rename(columns={"limit": "Limit", "where": "Where", "weeks": "Weeks",
                                         "value": "Worth of one extra unit"}), hide_index=True, width="stretch")
        st.caption("A limit is listed only if one more unit would improve the result. This is the test that it really binds. "
                   "The value includes strategic value and hard commitments. It assumes ABC shares the packs well.")

    st.markdown("**Is it timing, or is there not enough in total?**")
    tot = pd.concat([E.supply_vs_need(base).assign(state="Normal"), E.supply_vs_need(nothing).assign(state="Disrupted")])
    row = tot[(tot.state == "Disrupted")].sort_values("gap", ascending=False).iloc[0]
    if row.gap > 0.5:
        st.write(f"Both. Over 12 weeks ABC is short of {units(row.gap)} units of “{row.material}” even if everything else "
                 "arrives at full supplier capacity. Better timing alone cannot fix this.")
    elif equal_k["service"] < 0.995:
        st.write("Timing, or a plant limit. Enough parts can arrive over the 12 weeks, but not in the right weeks or not "
                 "at a plant with free capacity.")
    else:
        st.write("Neither. There is enough supply at the right time.")
    tot["peak_lane_use"] = tot.peak_lane_use.map("{:.0%}".format)
    for c in ("need", "from_finished", "opening", "max_arrivals", "gap"):
        tot[c] = tot[c].map(units)
    st.dataframe(tot[["state", "material", "need", "from_finished", "opening", "max_arrivals", "gap", "peak_lane_use"]].rename(
        columns={"state": "State", "material": "Part", "need": "Needed", "from_finished": "Already in finished packs",
                 "opening": "Opening stock", "max_arrivals": "Most that can arrive", "gap": "Total shortfall",
                 "peak_lane_use": "Busiest week on the transport lane"}), hide_index=True, width="stretch")
    st.caption("Transport lanes bind only if the last column reaches 100%.")


def customer_table(orders):
    g = orders.groupby("customer", sort=False)[["demand", "on_time", "late", "lost", "open_end", "revenue_at_risk",
                                                "revenue_lost", "penalty"]].sum()
    return pd.DataFrame({"Customer": [d.customers.name[c] for c in g.index],
                         "Commitment": [d.customers.commitment[c] for c in g.index],
                         "Ordered": g.demand.map(units), "On time": g.on_time.map(units), "Late": g.late.map(units),
                         "Cancelled": g.lost.map(units), "Still open": g.open_end.map(units),
                         "Revenue at risk": g.revenue_at_risk.map(money),
                         "Confirmed loss": g.revenue_lost.map(money), "Penalties": g.penalty.map(money)})


# ---------------------------------------------------------------- 3 options
def verdict(row):
    if row["hard_breach"] > 0.5:
        return "Breaks a hard commitment"
    if row["unused"]:
        return "Not needed or too late: " + ", ".join(d.levers.name[l] for l in row["unused"])
    return "Feasible" if row["combo"] else "Smart split only"


def shortlist():
    """The best three plans in which every action is really used, then each action on its own."""
    top = table[table.unused.map(len) == 0].head(3)
    return pd.concat([top, table[(table.combo.map(len) <= 1) & ~table.combo.isin(top.combo)]])


def page_options():
    st.subheader("Same disruption, different responses")
    st.write(f"The engine tested all {len(table)} combinations of {len(d.levers.index)} recovery actions. "
             "Below are the best three in which every action helps, then each action on its own.")
    pick = shortlist()
    names = ["Normal weeks"] + [n if c else "No recovery action, smart split" for n, c in zip(pick.name, pick.combo)] + ["No action, equal split"]
    vals = [normal_k["net"]] + list(pick.net) + [equal_k["net"]]
    show(bars(names, vals, [GREY] + [BLUE] * len(pick) + [ORANGE]), "opt")
    st.caption("Value = margin on delivered packs − penalties − recovery cost − any rise in part prices. The ranking also counts the strategic value of "
               "cancelled orders, so two close options can rank the other way round.")
    st.dataframe(pd.DataFrame({
        "Option": pick.name, "Verdict": pick.apply(verdict, axis=1), "On time": pick.service.map("{:.1%}".format),
        "Cancelled packs": pick.lost.map(units), "Revenue at risk": pick.revenue_at_risk.map(money),
        "Confirmed loss": pick.revenue_lost.map(money), "Penalties": pick.penalty.map(money),
        "Recovery cost": pick.recovery_cost.map(money), "Value": pick.net.map(money),
        "Gain over equal split": [money(v - equal_k["net"]) for v in pick.net]}), hide_index=True, width="stretch")

    st.markdown("**Does each action arrive in time?**")
    rows = []
    for l in d.levers.index:
        p = plans[(l,)]
        got, first = E.lever_units(p, l), E.first_arrival(p, l)
        rows.append({"Action": d.levers.name[l], "What it means": d.levers.what_it_means[l],
                     "Earliest possible week": decision_week + d.setup_weeks(l) + (0 if l == "OT" else int(d.levers.transit_weeks[l])),
                     "First used in week": str(first) if first else "Not used", "Units it adds or moves": units(got),
                     "Who must validate it": d.levers.validated_by[l]})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    st.caption(f"Each row shows the action used on its own. Anything landing after week {E.WEEKS} counts as zero.")

    st.markdown("**Who could be asked to accept a later delivery?**")
    s = E.renegotiation_scores(d)
    score = lambda col: ["–" if d.is_hard(c) else f"{x:.1f}" for c, x in zip(s.customer, col)]
    marks = [c for c in s.columns if c not in ("customer", "score", "verdict")]
    st.dataframe(pd.DataFrame({"Customer": s.customer.map(d.customers.name), **{m: score(s[m]) for m in marks}, "Average": score(s.score), "Verdict": s.verdict}), hide_index=True, width="stretch")
    st.caption("0 means do not ask, 5 means easy to ask. The points come from the contract type, the penalty, the strategic value, the cancellation "
               "charge and the extra weeks a customer would accept. Margin is not used. Any new terms need senior leadership and legal approval, "
               "and hospitals are never asked.")

    st.markdown("**What limits an option?**")
    choice = st.selectbox("Option", list(pick.combo), format_func=lambda c: E.combo_name(d, c))
    lim = E.binding_limits(plans[choice])
    if lim.empty:
        st.write("No limit costs money in this option.")
    else:
        lim = lim.sort_values("value", ascending=False).drop_duplicates(["limit", "where"])
        st.dataframe(pd.DataFrame({"Limit": lim.limit, "Where": lim["where"],
                                   "Tightest week": lim.week.map(lambda w: "Any" if pd.isna(w) else str(int(w))),
                                   "Worth of one extra unit": lim.value.map(money)}), hide_index=True, width="stretch")
    st.dataframe(customer_table(E.deliveries(plans[choice])), hide_index=True, width="stretch")
    with st.expander("See all combinations"):
        st.dataframe(pd.DataFrame({"Rank": range(1, len(table) + 1), "Option": table.name,
                                   "Verdict": table.apply(verdict, axis=1), "Value": table.net.map(money),
                                   "Strategic loss": table.strategic_loss.map(money),
                                   "On time": table.service.map("{:.1%}".format)}), hide_index=True, width="stretch")


# ---------------------------------------------------------------- 4 recommendation
def reasons(plan, orders):
    """Plain sentences built from the engine's numbers. Fixed templates, not AI."""
    g, out = orders.groupby("customer", sort=False)[["demand", "on_time", "late", "lost", "open_end"]].sum(), []
    for c, r in g.iterrows():
        why = ("safety-critical, so it is served before anyone else" if d.is_hard(c) else
               f"a late pack costs {money(d.penalty(c))} a week and a cancelled one {money(d.cancel_cost(c))}" if d.penalty(c) > 0
               else "no penalty applies, but an order not filled in its week is lost")
        if d.customers.max_wait_weeks[c] > 1:
            why += f", and it can wait up to {int(d.customers.max_wait_weeks[c])} weeks if told early"
        out.append(f"**{d.customers.name[c]}:** {r.on_time / r.demand:.0%} on time, {units(r.late)} late, "
                   f"{units(r.lost)} cancelled" + (f", {units(r.open_end)} still open" if r.open_end > 0.5 else "") + f". Reason: {why}.")
    return out


def page_recommend():
    st.subheader(f"Recommended: {best['name']}")
    if best.hard_breach > 0.5:
        st.error(f"**Escalate to senior leadership.** No option delivers every ring-fenced hospital pack. The best one is still "
                 f"{units(best.hard_breach)} short. The app has not relaxed this rule.")
    a, b, c, e = st.columns(4)
    a.metric("Value", money(best.net), f"{money(best.net - equal_k['net'])} vs equal split")
    b.metric("Delivered on time", f"{best.service:.1%}", f"{(best.service - equal_k['service']) * 100:.1f} points vs equal split")
    c.metric("Recovery cost", money(best.recovery_cost))
    e.metric("Revenue protected", money(equal_k["revenue_at_risk"] - best.revenue_at_risk),
             help="Drop in revenue at risk compared with no action and an equal split.")

    if best.lost > equal_k["lost"] + 0.5:
        st.warning(f"This plan cancels {units(best.lost)} packs on purpose, against {units(equal_k['lost'])} with no response, because serving them "
                   "would cost more than it earns. Sales should agree before it goes for approval.")
    st.markdown("**Where the gain comes from**")
    split_gain, action_gain = nothing_k["net"] - equal_k["net"], best.net - nothing_k["net"]
    st.write(f"Planning and sharing the packs better adds {money(split_gain)}. The recovery actions add {money(action_gain)} more, after their cost.")

    st.markdown("**Does it beat a simple rule?** Each bar has the same disruption and the same recovery actions. Each simple rule "
                "also gets the build timing that suits it best.")
    rules = {"Recommended split": best.net}
    ks = {"Recommended split": best}
    for r, n in (("pro_rata", "Equal split (pro rata)"), ("fcfs", "First come, first served")):
        ks[n] = rule_results[r]
        rules[n] = ks[n]["net"]
    show(bars(list(rules), list(rules.values()), [BLUE, GREY, GREY]), "rules")
    st.dataframe(pd.DataFrame({"Split": list(ks), "On time": [f"{k['service']:.1%}" for k in ks.values()],
                               "Cancelled packs": [units(k["lost"]) for k in ks.values()],
                               "Penalties": [money(k["penalty"]) for k in ks.values()],
                               "Hospital packs missed": [units(k["hard_breach"]) for k in ks.values()],
                               "Value": [money(k["net"]) for k in ks.values()]}), hide_index=True, width="stretch")

    quicker = [n for n, k in ks.items() if k["service"] > best.service + 0.0005]
    if quicker:
        st.info(f"{' and '.join(quicker)} would deliver more packs on time. The recommended split chooses to make customers who "
                "can wait, wait, so that hospitals and penalty contracts are served first.")
    st.markdown("**Who gets what, and why**")
    for s in reasons(best_plan, best_orders):
        st.markdown("- " + s)
    st.caption("These sentences come from fixed templates filled with the engine's numbers. No AI is used on this page.")

    st.markdown("**What to do**")
    cost = E.recovery_cost(best_plan)
    for l in best.combo:
        st.markdown(f"- {d.levers.name[l]}: start in week {decision_week}, first used in week "
                    f"{E.first_arrival(best_plan, l) or 'none'}, costs {money(cost[l])}.")
    if not best.combo:
        st.markdown("- Start no recovery action. Share the packs as above.")

    n, x, y = E.weekly(base, base_orders), E.weekly(today, equal_orders), E.weekly(best_plan, best_orders)
    show(lines([("Normal", n.on_time, GREY, "dash"), ("No action, equal split", x.on_time, ORANGE, "solid"),
                ("Recommended plan", y.on_time, BLUE, "solid")], "Packs delivered on time"), "rec")

    st.markdown("**Does the advice change if the cost guesses are wrong?**")
    if st.toggle("Run the low and high test (takes a few seconds)"):
        s = run_sensitivity(stamp, case, dis, decision_week, best.combo)
        same, worst = int(s.same.sum()), s.regret.max()
        st.write(f"The recommendation stays the best in {same} of {len(s)} tests. "
                 + (f"Where another option wins, staying with this one costs at most {money(worst)}." if same < len(s) else ""))
        st.dataframe(pd.DataFrame({"Assumption changed": s.assumption, "Value used": s.case.str.capitalize(),
                                   "Advice": s.same.map({True: "Same", False: "Changes"}), "Best option then": s.best,
                                   "Cost of staying with our advice": s.regret.map(money)}), hide_index=True, width="stretch")


# ---------------------------------------------------------------- 5 prepare
def page_prepare():
    st.subheader("What if ABC had prepared before the disruption?")
    p = run_prepare(stamp, case, dis, decision_week)
    react, ready = p[p.prepared.map(len) == 0].iloc[0], p[p.prepared.map(len) > 0].iloc[0]
    names = lambda ids: " + ".join(d.preparations.name[x] for x in ids) or "Nothing"
    show(bars(["Normal weeks", "No action, equal split", "Reactive: recover after it starts", "Prepared: act before it starts"],
              [normal_k["net"], equal_k["net"], react.value, ready.value], [GREY, ORANGE, BLUE, "#0e3d7e"]), "prep")
    st.dataframe(pd.DataFrame({
        "Approach": ["No action", "Reactive", "Prepared"], "Done before": ["Nothing", "Nothing", names(ready.prepared)],
        "Done after it starts": ["Equal split", E.combo_name(d, react.combo), E.combo_name(d, ready.combo)],
        "On time": [f"{x:.1%}" for x in (equal_k["service"], react.service, ready.service)],
        "Revenue at risk": [money(x) for x in (equal_k["revenue_at_risk"], react.revenue_at_risk, ready.revenue_at_risk)],
        "Hospital packs missed": [units(x) for x in (equal_k["hard_breach"], react.hard_breach, ready.hard_breach)],
        "Preparation cost": [money(x) for x in (0, 0, ready.preparation_cost)],
        "Recovery cost": [money(x) for x in (0, react.recovery_cost, ready.recovery_cost)],
        "Value": [money(x) for x in (equal_k["net"], react.value, ready.value)]}), hide_index=True, width="stretch")
    st.write(prepared_text(p))
    gain, cost = ready.value - react.value, ready.preparation_cost
    if gain > 0:
        st.info(f"ABC pays for the preparation even if nothing happens. It breaks even if ABC expects this disruption in at least "
                f"**{cost / (gain + cost):.0%}** of 12-week periods.")
    else:
        st.info("It would not pay even if ABC were certain that this disruption is coming.")
    st.caption("The prepared bar already includes the preparation cost. Break-even = preparation cost ÷ (gain over reacting + preparation cost).")

    st.markdown("**Every way to prepare**")
    st.dataframe(pd.DataFrame({"Done before": p.prepared.map(names), "Then recover with": p.combo.map(lambda c: E.combo_name(d, c)),
                               "On time": p.service.map("{:.1%}".format), "Preparation cost": p.preparation_cost.map(money),
                               "Recovery cost": p.recovery_cost.map(money), "Value": p.value.map(money)}), hide_index=True, width="stretch")
    st.markdown("**What each preparation means**")
    one = d.preparation_cost(d.preparations.index)
    st.dataframe(pd.DataFrame({"Preparation": [d.preparations.name[x] for x in one], "What it does": [d.preparations.what_it_does[x] for x in one],
                               "Cost for 12 weeks": [money(c) for c in one.values()],
                               "Reason": [d.preparations.reason[x] for x in one]}), hide_index=True, width="stretch")


# ---------------------------------------------------------------- 6 approval
def page_approval():
    st.subheader("Send a plan for approval")
    st.write("Supply Planning owns the allocation. The app records decisions and never carries them out.")
    choice = st.selectbox("Plan to submit", list(table.combo),
                          format_func=lambda c: E.combo_name(d, c) + ("  (recommended)" if c == best.combo else ""))
    row = table[table.combo.map(lambda c: c == choice)].iloc[0]
    override = choice != best.combo
    orders = E.deliveries(plans[choice])
    contract_lost = contract_packs_lost(orders)
    need = G.needed_reviewers(d, choice, row, override, contract_lost)
    if override:
        st.warning(f"This overrides the recommendation. It is worth {money(best.net - row.net)} less and cancels "
                   f"{units(row.lost)} packs instead of {units(best.lost)}.")
    if G.could_auto_approve(d, choice, row, override, contract_lost):
        st.info("Low impact: this could be auto-approved under a future policy. A person must still approve it here.")
    st.dataframe(pd.DataFrame({"Must sign": list(need), "Why": list(need.values())}), hide_index=True, width="stretch")
    with st.form("submit", clear_on_submit=True):
        who = st.text_input("Your name (Supply Planning)")
        why = st.text_area("Reason for the override" if override else "Note (optional)")
        if st.form_submit_button("Submit for approval", type="primary"):
            if not who.strip() or (override and not why.strip()):
                st.error("Please enter your name" + (" and a reason for the override." if override else "."))
            else:
                G.write_event("submitted", G.next_id(), who.strip(), "Supply Planning", dict(
                    plan=row["name"], recommended=best["name"], override=override, note=why.strip(),
                    disruption=dict(type=E.SCENARIOS[kind], where=where, first_week=dis.weeks[0], last_week=dis.weeks[-1],
                                    severity=dis.severity, delay_weeks=delay if kind == "logistics" else None,
                                    decision_week=decision_week),
                    cost_case=case, assumptions={k: float(v) for k, v in d.values.items()},
                    results={k: round(float(row[k]), 3) for k in ("net", "service", "recovery_cost", "revenue_at_risk",
                                                                 "revenue_lost", "penalty", "lost", "hard_breach")},
                    reviewers=list(need), actions=P.planned_actions(d, choice, orders, decision_week)))
                st.rerun()

    st.subheader("Decisions")
    all_d = G.decisions()
    if not all_d:
        st.write("Nothing has been submitted yet.")
    for x in reversed(list(all_d.values())):
        with st.expander(f"{x['id']} · {x['status']} · {x['plan']}", expanded=x["status"] in ("Waiting for approval", "Approved")):
            st.write(f"Submitted by {x['by']} for “{x['disruption']['type']}: {x['disruption']['where']}”. "
                     f"Value {money(x['results']['net'])}, recovery cost {money(x['results']['recovery_cost'])}, "
                     f"{x['results']['service']:.1%} on time."
                     + (f" **Override.** Reason: {x['note']}" if x["override"] else ""))
            st.dataframe(pd.DataFrame([{"Role": r, "Answer": x["signed"].get(r, {}).get("answer", "Waiting"),
                                        "Name": x["signed"].get(r, {}).get("person", ""),
                                        "Comment": x["signed"].get(r, {}).get("comment", "")} for r in x["reviewers"]]),
                         hide_index=True, width="stretch")
            if x["status"] == "Waiting for approval":
                with st.form(f"sign_{x['id']}", clear_on_submit=True):
                    c1, c2, c3 = st.columns(3)
                    role = c1.selectbox("Role", x["waiting"])
                    name = c2.text_input("Name")
                    answer = c3.radio("Answer", ["Approve", "Reject"], horizontal=True)
                    comment = st.text_input("Comment (required if you reject)")
                    if st.form_submit_button("Sign"):
                        if not name.strip() or (answer == "Reject" and not comment.strip()):
                            st.error("Please enter a name, and a comment if you reject.")
                        else:
                            G.write_event("sign-off", x["id"], name.strip(), role, dict(answer=answer, comment=comment.strip()))
                            st.rerun()
            elif x["status"] == "Approved":
                todo = {t["what"]: t for t in x["tasks"] if t["status"] != "Done"}
                st.write(f"Approved. {len(x['tasks']) - len(todo)} of {len(x['tasks'])} actions are done.")
                show_tasks(x["tasks"])
                act = todo[st.selectbox("Action to update", list(todo), key=f"act_{x['id']}")]
                with st.form(f"update_{x['id']}_{list(todo).index(act['what'])}", clear_on_submit=True):
                    c1, c2, c3 = st.columns(3)
                    status = c1.selectbox("New status", ["In progress", "Done", "Open"])
                    owner = c2.text_input("Owner", act["owner"])
                    due = c3.date_input("Due date", date.fromisoformat(act["due"]) if act["due"] else date.today())
                    c1, c2 = st.columns([1, 2])
                    name, note = c1.text_input("Updated by"), c2.text_input("What happened")
                    if st.form_submit_button("Save the update"):
                        if not name.strip() or not owner.strip():
                            st.error("Please enter the owner and your name.")
                        else:
                            G.write_event("action updated", x["id"], name.strip(), "Action owner", dict(
                                action=act["what"], status=status, owner=owner.strip(), due=str(due), note=note.strip()))
                            st.rerun()
            elif x["status"] == "Closed":
                show_tasks(x["tasks"])

    st.subheader("Decision log")
    log = G.read_log()
    if log:
        broken = G.verify()
        (st.error if broken else st.success)(f"Line {broken} of the log was changed after it was written." if broken
                                             else f"All {len(log)} entries are intact.")
        df = pd.DataFrame([{"No.": e["number"], "Time": e["time"], "Event": e["kind"], "Decision": e["decision_id"],
                            "Name": e["person"], "Role": e["role"],
                            "Details": json.dumps(e["details"], ensure_ascii=False)} for e in log])
        st.dataframe(df, hide_index=True, width="stretch")
        st.download_button("Download the log", df.to_csv(index=False).encode("utf-8-sig"), "decision_log.csv", "text/csv")
    st.caption("This version has no login, so names are typed by hand.")


def show_tasks(items):
    icon = {"Open": "○ Open", "In progress": "◐ In progress", "Done": "✓ Done", "Overdue": "✕ Overdue"}
    st.dataframe(pd.DataFrame({"Action": [t["what"] for t in items], "Owner": [t["owner"] for t in items], "Due": [t["due"] for t in items],
                               "Status": [icon[t["status"]] for t in items], "Last note": [t["note"] for t in items]}),
                 hide_index=True, width="stretch")


# ---------------------------------------------------------------- 7 KPIs
def show_kpi(value, unit):
    if value is None or pd.isna(value):
        return "Not back in 12 weeks" if unit == "days" else "–"
    return {"%": f"{value:.1%}", "₹": money(value), "packs": f"{units(value)} packs", "days": f"{value:.0f} days",
            "count": f"{value:.0f}"}[unit]


def limits_text(plan):
    lim = E.binding_limits(plan)
    if lim.empty:
        return "none"
    out = []
    for (name, place), g in lim.groupby(["limit", "where"], sort=False):
        weeks = sorted(int(x) for x in g.week.dropna())
        span = "" if not weeks else f" (week {weeks[0]})" if len(weeks) == 1 else f" (weeks {weeks[0]} to {weeks[-1]})"
        out.append((g.value.max(), f"{name.lower()}, {place}{span}"))
    return "; ".join(t for _, t in sorted(out, reverse=True)[:3])


def page_kpis():
    st.subheader("The 12 KPIs")
    args = (base, base_orders, equal_k)
    states = {"Normal": E.kpi_values(base, base_orders, *args, normal_k["net"]),
              "Disrupted, no response": E.kpi_values(today, equal_orders, *args, nothing_k["net"]),
              "Recommended plan": E.kpi_values(best_plan, best_orders, *args, best.net, rule_results)}
    first = states["Normal"]
    label = [k if m == "Total" else f"{k}: {m}" for k, m in zip(first.kpi, first.measure)]
    st.dataframe(pd.DataFrame({"No.": first.number, "KPI": first.kpi, "Measure": first.measure,
                               **{s: [show_kpi(v, u) for v, u in zip(t.value, t.unit)] for s, t in states.items()}}),
                 hide_index=True, width="stretch", height=38 + 35 * len(first))
    st.caption("“Disrupted, no response” means no recovery action, with the shortage shared equally.")
    missed = states["Recommended plan"].query("number == 12 and measure == 'Packs missed'").value.iloc[0]
    if missed > 0.5:
        st.error(f"**KPI 12, escalate:** even the best plan misses {units(missed)} hospital packs.")
    else:
        st.success("KPI 12: the recommended plan breaks no hard commitment.")

    st.markdown("**See the formula and numbers behind one KPI**")
    i = st.selectbox("KPI", range(len(label)), format_func=lambda x: f"{first.number[x]}. {label[x]}")
    st.write(first.formula[i] + ".")
    for s, t in states.items():
        st.markdown(f"- **{s}:** {t.worked[i]} → **{show_kpi(t.value[i], t.unit[i])}**")

    st.markdown("**KPIs 6 and 7, option by option**")
    pick = shortlist()
    before = equal_k["contribution"]
    st.dataframe(pd.DataFrame({
        "Option": [n if c else "No recovery action, smart split" for n, c in zip(pick.name, pick.combo)],
        "Contribution": pick.contribution.map(money), "Gain over no action": (pick.contribution - before).map(money),
        "Recovery cost": pick.recovery_cost.map(money),
        "Of which premium freight": [money(E.recovery_cost(plans[c]).get("FAST", 0)) for c in pick.combo],
        "Of which alternate supplier": [money(E.recovery_cost(plans[c]).get("ALT", 0)) for c in pick.combo],
        "Net recovery value": (pick.contribution - before - pick.recovery_cost).map(money)}), hide_index=True, width="stretch")
    st.caption(f"“No action” here means an equal split. Of the recommended plan's net recovery value, {money(nothing_k['net'] - equal_k['net'])} "
               f"comes from planning and sharing better, and {money(best.net - nothing_k['net'])} from the recovery actions.")

    with st.expander("All 12 KPIs for each recovery option"):
        name = lambda c: E.combo_name(d, c) if c else "No recovery action, smart split"
        full = {name(c): E.kpi_values(plans[c], E.deliveries(plans[c]), *args, pick[pick.combo.map(lambda x: x == c)].net.iloc[0]) for c in pick.combo}
        st.dataframe(pd.DataFrame({"No.": first.number, "Measure": label,
                                   **{s: [show_kpi(v, u) for v, u in zip(t.value, t.unit)] for s, t in full.items()}}),
                     hide_index=True, width="stretch", height=38 + 35 * len(first))

    st.markdown("**Money KPIs at low, base and high assumptions**")
    if st.toggle("Run the three cases (takes a few seconds)"):
        cols = {}
        for side in ("low", "base", "high"):
            _, _, options, _, no_response, _ = run(stamp, side, dis, decision_week)
            top, none = options.iloc[0], E.kpis(*no_response)
            cols[side.capitalize()] = [top["name"], *map(money, (none["revenue_at_risk"], top.revenue_at_risk, top.revenue_lost, top.contribution,
                                                                 top.recovery_cost, top.net - none["net"]))]
        st.dataframe(pd.DataFrame({"Measure": ["Recommended plan", "1 Revenue at risk, no response", "1 Revenue at risk, recommended", "2 Confirmed loss",
                                               "5 Contribution", "6 Recovery cost", "7 Net recovery value"], **cols}), hide_index=True, width="stretch")

    st.markdown("**KPI 9, what holds ABC back**")
    st.markdown(f"- **Normal:** {limits_text(base)}\n- **Disrupted, no recovery action:** {limits_text(nothing)}\n"
                f"- **Recommended plan:** {limits_text(best_plan)}")
    with st.expander("How we read some of these KPIs"):
        st.markdown("""
- **Contribution (5)** is before recovery cost. Recovery cost is taken off once, in KPI 7.
- **Ring-fenced stock (8)** is one week of hospital packs.
- **Pune stock (8)** is left out of the first measure because parts there need a week to reach Chennai. The second measure includes it.
- **Line (9)** means a plant. The model does not split plants into lines.
- **Days (10)** come in steps of 7, because the model works in weeks.
- **Locked plan (11)** is the normal plan, fixed before the disruption.
- **Hard commitments (12)** are the hospital orders.""")


# ---------------------------------------------------------------- 8 proof
def page_proof():
    st.subheader("A small example you can check by hand")
    st.write("Customers are promised 100 packs this week, but only 70 exist. No more arrive in time.")
    promised = {"EV": 55, "IND": 30, "DIST": 15}
    avail = st.slider("Packs available", 0, 100, 70, 5)
    eq, sm = E.split_one_week(d, avail, promised, "pro_rata"), E.split_one_week(d, avail, promised, "value")
    rows, tot = [], {"Equal split": 0, "Smart split": 0}
    for c, q in promised.items():
        earn, lose = d.margin(c), d.cancel_cost(c)
        r = {"Customer": d.customers.name[c], "Promised": q, "Margin per pack": money(earn), "Cost if cancelled": money(lose)}
        for n, s in (("Equal split", eq), ("Smart split", sm)):
            v = s[c] * earn - (q - s[c]) * lose
            tot[n] += v
            r[n], r[f"{n}: value"] = f"{s[c]:g}", money(v)
        rows.append(r)
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    st.markdown("Value per customer = packs given × margin − packs not given × cost if cancelled.")
    st.markdown(f"**Equal split: {money(tot['Equal split'])}. Smart split: {money(tot['Smart split'])}. "
                f"Difference: {money(tot['Smart split'] - tot['Equal split'])}.**")
    st.write(f"No packs are created: both splits hand out {sum(eq.values()):g} and {sum(sm.values()):g} of the {avail} available. "
             f"No double counting: given plus not given is 100 in both.")
    st.caption("The smart split ranks customers by margin + cancellation cost + strategic value. Strategic value affects "
               "the ranking only and is never added to the rupee totals. The full engine also looks ahead across weeks.")

    st.subheader("Do the full plans add up?")
    st.write("This check re-adds each plan from its flows, separately from the solver. Every difference must be zero.")
    which = st.selectbox("Plan", ["Normal weeks", "No recovery action", "Recommended plan"])
    rec = E.reconcile({"Normal weeks": base, "No recovery action": nothing, "Recommended plan": best_plan}[which])
    st.dataframe(pd.DataFrame({"Check": rec.check, "Expected": rec.expected.map("{:,.1f}".format),
                               "Found": rec.found.map("{:,.1f}".format), "Difference": rec.difference.abs().map("{:,.2f}".format),
                               "Result": rec.ok.map({True: "✓ Adds up", False: "✕ Does not add up"})}), hide_index=True, width="stretch")
    bad = sum(not E.reconcile(p).ok.all() for p in plans.values())
    (st.error if bad else st.success)(f"{bad} of {len(plans)} plans do not add up." if bad else f"All {len(plans)} tested plans add up.")


# ---------------------------------------------------------------- 9 data
def input_values(x):
    """Current values from the Excel file, so the reasons table always shows what the app uses."""
    ids = x.rows.split(";")
    if x.sheet == "lever_limits":
        return ", ".join(f"{d.levers.name[l]} {d.materials.name[m].lower()} {q:,.0f}" for (l, m), q in d.limits.items())
    col = getattr(getattr(d, x.sheet), x.column)
    names = getattr(getattr(d, x.sheet), "name", None) or d.materials.name
    shown = [f"{col[i]:,g}" if isinstance(col[i], (int, float)) else str(col[i]) for i in ids]
    return shown[0] if len(ids) == 1 else ", ".join(f"{names.get(i, 'Finished pack')} {v}" for i, v in zip(ids, shown))


def page_data():
    st.subheader("Everything the app assumes")
    r, a = d.reasons.fillna(""), d.assumptions.fillna("")
    kinds = pd.concat([r.evidence, a.evidence]).value_counts()
    st.info("This is illustrative data, not ABC Components data. Every input below has a reason. "
            + " · ".join(f"**{k}:** {n}" for k, n in kinds.items())
            + ". “Public source” means a published figure supports the number, often with a step of our own that the reason explains.")
    st.write(f"To change a number, open `{Path('data') / E.DATA_FILE.name}` in Excel, edit, save, then refresh this page. "
             "Column names must stay the same.")
    st.markdown("**Fixed or changeable**")
    both = pd.concat([r[["input", "control", "evidence"]], a.rename(columns={"assumption": "input"})[["input", "control", "evidence"]]])
    fixed, free = (both[both.control == c] for c in ("Fixed", "Changeable"))
    st.write(f"{len(free)} inputs are ABC's own decisions, so they can be changed. {len(fixed)} are set by the market, a supplier, a customer or physics. "
             "Change those only when the facts change.")
    st.dataframe(free.rename(columns={"input": "ABC can change", "evidence": "Evidence"})[["ABC can change", "Evidence"]], hide_index=True, width="stretch")
    with st.expander("Fixed inputs"):
        st.dataframe(fixed.rename(columns={"input": "Fixed input", "evidence": "Evidence"})[["Fixed input", "Evidence"]], hide_index=True, width="stretch")
    link = {"Link": st.column_config.LinkColumn("Link", display_text="Open")}
    st.markdown("**Assumptions tested at low, base and high**")
    st.dataframe(pd.DataFrame({"Assumption": a.assumption, "Low": a.low.map("{:g}".format), "Base": a.base.map("{:g}".format),
                               "High": a.high.map("{:g}".format), "Type": a.control, "Evidence": a.evidence, "Reason": a.reason,
                               "Source": a.source, "Link": a.link.replace("", None)}),
                 hide_index=True, width="stretch", column_config=link)
    st.markdown("**All other inputs**")
    st.dataframe(pd.DataFrame({"Input": r.input, "Value": [input_values(x) for x in r.itertuples()], "Type": r.control, "Evidence": r.evidence,
                               "Reason": r.reason, "Source": r.source, "Link": r.link.replace("", None)}),
                 hide_index=True, width="stretch", column_config=link)
    st.markdown("**Read one reason in full**")
    texts = {name: row for names, df in ((r.input, r), (a.assumption, a)) for name, (_, row) in zip(names, df.iterrows())}
    row = texts[st.selectbox("Input", list(texts))]
    source = f"[{row.source}]({row.link})" if row.link else row.source
    st.write(f"**{row.evidence}.** {row.reason}" + (f" Source: {source}." if source else ""))
    st.markdown("**How the model works**")
    st.markdown(f"""
- One period is one week, and the horizon is {E.WEEKS} weeks. A plan is counted only if it delivers inside it.
- One pack needs {', '.join(f"{d.materials.qty_per_pack[m]:g} × {d.materials.name[m].lower()}" for m in d.materials.index)}.
- Demand per week is set by customer: {', '.join(f"{d.customers.name[c]} {d.customers.demand_per_week[c]:g}" for c in d.customers.index)}. The 55/30/15 split follows the project brief, with hospitals carved out of the industrial share.
- When packs are short, hard commitments come first. The rest go where lateness or cancellation hurts most.
- The engine knows how long the disruption lasts once it starts. In real life this would be an estimate.
- Plant to customer transport is counted inside the week. The longest trip takes {E.delivery_days(d).days.max()} days by truck (see 1 Network).
- Orders still open after week {E.WEEKS} earn nothing in the totals, which is cautious.""")
    for name, t in (("Parts and suppliers", d.materials), ("Plants", d.plants), ("Opening stock", d.inventory),
                    ("Customers", d.customers), ("Recovery actions", d.levers), ("Preparations", d.preparations), ("Roads to customers", d.delivery_lanes), ("Places on the maps", d.locations)):
        with st.expander(name):
            st.dataframe(t.df.reset_index().astype(str), hide_index=True, width="stretch")


PAGES = [page_dashboard, page_assistant, page_network, page_impact, page_options, page_recommend, page_prepare, page_approval, page_kpis,
         page_proof, page_data]
PAGES[STEPS.index(step) - 1]()
