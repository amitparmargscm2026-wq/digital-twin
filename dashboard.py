"""The dashboard: what it shows for one week of one plan. Every number comes from engine.py."""
import base64
import json
from pathlib import Path

import plotly.graph_objects as go

import engine as E

BLUE, ORANGE, GREY = "#257de0", "#f47230", "#c9ced6"
GOOD, WATCH, BAD = "#0aac23", "#fbb315", "#dc3c3d"
INK, SOFT = "#191919", "#666666"
COAST = Path(__file__).parent / "data" / "coastline.json"

# Points a ship passes on the way, so the line follows the sea.
SEA = {("CELL", "CHENNAI"): [(125.5, 30), (119.8, 22.8), (111, 11), (105, 3), (103.6, 1.1), (100.2, 3.6), (95, 6.3)],
       ("BMS", "CHENNAI"): [(100.2, 3.9), (95, 6.3)]}


def short_money(x):
    return f"₹{x / 1e7:.2f} cr" if abs(x) >= 1e7 else f"₹{x / 1e5:.1f} lakh" if abs(x) >= 1e5 else f"₹{x:,.0f}"


# ---------------------------------------------------------------- numbers by week
def weekly_numbers(plan, orders):
    """Week-by-week lists for the tiles."""
    d, T = plan.data, range(1, E.WEEKS + 1)
    revenue, margin = dict.fromkeys(T, 0.0), dict.fromkeys(T, 0.0)
    for r in orders.itertuples():
        for t, q in r.by_week.items():
            revenue[t] += q * d.price(r.customer)
            margin[t] += q * d.margin(r.customer)
    due = orders.groupby("week")[["demand", "on_time", "revenue_at_risk"]].sum()
    return dict(revenue=[revenue[t] for t in T], margin=[margin[t] for t in T],
                stock=list(E.usable_stock(plan).all_plants), otif=list(due.on_time / due.demand),
                risk=list(due.revenue_at_risk.cumsum()))


def shipments(plan, week):
    """Batches on the move at the end of a week: (part, kind, quantity, share of the trip done, weeks left)."""
    d, out = plan.data, []
    for m in d.materials.index:
        for s in range(1 - int(d.materials.transit_weeks[m]), week + 1):
            q = sum(plan.get("ship", m, p, s) if s >= 1 else E.pipeline(d, m, p, s) for p in d.plants.index)
            due = E.arrival_week(d, plan.disruption, m, s)
            if q > 0.5 and due > week:
                out.append((m, "ship", q, (week - s + 0.5) / (due - s), due - week))
        for kind in ("FAST", "ALT", "HUB"):
            q = sum(plan.get(kind, m, p, week) for p in d.plants.index)
            if q > 0.5:
                out.append((m, kind, q, 0.5, 1))
    q = sum(plan.get("SUB", p, week) for p in d.plants.index)
    if q > 0.5:
        out.append(("CELL", "SUB", q, 0.5, 1))
    return out


def shortages(plan, week):
    """Parts missing this week, against what that week's demand needs."""
    d = plan.data
    need = sum(plan.demand[c, week] for c in d.customers.index)
    share = E.part_shares(plan, week)
    return {m: max(0.0, 1 - share[m]) * need * d.materials.qty_per_pack[m] for m in d.materials.index}


def alerts(plan, orders, base, week, waiting):
    """Plain messages raised by fixed rules, newest first: (week, level, title, detail)."""
    d, dis = plan.data, plan.disruption
    w, n = E.weekly(plan, orders), E.weekly(base)
    names = {**d.materials.name, **d.plants.name, **d.customers.name}
    out = [(week, "watch", f"{i} is waiting for approval", f"Missing: {', '.join(roles)}. See Approval and log.")
           for i, roles in waiting.items()]

    def changes(low, start_level, start, detail, end):
        """One alert when a problem starts and one when it ends."""
        was = False
        for t in range(1, week + 1):
            if low(t) and not was:
                out.append((t, start_level, start, detail(t)))
            if was and not low(t):
                out.append((t, "ok", end, ""))
            was = low(t)

    if dis.kind != "none":
        what = f"{E.SCENARIOS[dis.kind]}: {names[dis.target]}"
        if week >= dis.start:
            out.append((dis.start, "bad", what, f"Expected to last until week {dis.weeks[-1]}."))
        if week > dis.weeks[-1]:
            out.append((dis.weeks[-1] + 1, "ok", f"{what} is over", ""))
    for m in d.materials.index:
        gap = {t: shortages(plan, t)[m] for t in range(1, week + 1)}
        changes(lambda t: gap[t] > 0.5, "bad", f"{names[m]}: shortage",
                lambda t: f"{gap[t]:,.0f} units short of this week's need.", f"{names[m]}: enough stock again")
    for p in d.plants.index:
        changes(lambda t: w[f"make_{p}"][t] < 0.5 * n[f"make_{p}"][t], "watch", f"{names[p]}: output below half of normal",
                lambda t: f"{w[f'make_{p}'][t]:,.0f} packs built.", f"{names[p]}: output recovered")
    for c in d.customers.index:
        hard = d.is_hard(c)
        changes(lambda t: w[f"service_{c}"][t] < (0.999 if hard else 0.95), "bad" if hard else "watch",
                f"{names[c]}: hard commitment broken, escalate" if hard else f"{names[c]}: late deliveries",
                lambda t: f"{w[f'service_{c}'][t]:.0%} on time this week.", f"{names[c]}: back on time")
    for l in plan.combo:
        first = E.first_arrival(plan, l)
        if first and first <= week:
            out.append((first, "ok", f"{d.levers.name[l]} starts to help", ""))
    order = {"bad": 0, "watch": 1, "ok": 2}
    return sorted(out, key=lambda a: (-a[0], order[a[1]]))


# ---------------------------------------------------------------- pictures
def spark(values, week, colour, floor=None):
    """Small trend line with a dot on the current week."""
    low, high = min(values) if floor is None else floor, max(values)
    span = (high - low) or 1
    pts = [(4 + i * 112 / (len(values) - 1), 30 - (v - low) / span * 24 if high > low else 18) for i, v in enumerate(values)]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    x, y = pts[week - 1]
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 36">'
            f'<polygon points="4,34 {line} 116,34" fill="{colour}" opacity="0.12"/>'
            f'<polyline points="{line}" fill="none" stroke="{colour}" stroke-width="2"/>'
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4" fill="{colour}" stroke="white" stroke-width="1.5"/></svg>')
    return f'<img alt="Trend over 12 weeks" style="width:100%" src="data:image/svg+xml;base64,{base64.b64encode(svg.encode()).decode()}">'


def tiles_html(items):
    """items: (label, value, note, level, sparkline). Level adds an icon, so colour is never the only sign."""
    icon = {"ok": (GOOD, "✓"), "watch": ("#9a6700", "!"), "bad": (BAD, "✕"), None: ("transparent", "")}
    cells = "".join(
        f'<div class="t"><div class="l">{label}</div><div class="v">{value}<span style="color:{icon[level][0]}">{icon[level][1]}</span></div>'
        f'<div class="n">{note}</div>{line}</div>' for label, value, note, level, line in items)
    return ("<style>.row{display:grid;grid-template-columns:repeat(auto-fit,minmax(128px,1fr));gap:10px}"
            ".t{border:1px solid #e1e4e8;border-radius:8px;padding:10px 12px;background:#fff;min-width:0}"
            f".l{{font-size:13px;font-weight:600;color:{INK}}}.v{{font-size:21px;font-weight:600;color:{INK};white-space:nowrap}}"
            f".v span{{font-size:15px;margin-left:6px}}.n{{font-size:12px;color:{SOFT};margin-bottom:4px}}</style>"
            f'<div class="row">{cells}</div>')


def alerts_html(items):
    look = {"ok": (GOOD, "✓"), "watch": (WATCH, "!"), "bad": (BAD, "✕")}
    if not items:
        return f'<p style="color:{SOFT}">No alerts so far.</p>'
    return "".join(
        f'<div style="border-left:4px solid {look[level][0]};padding:4px 10px;margin-bottom:9px">'
        f'<div style="font-size:12px;color:{SOFT}">{look[level][1]} Week {t}</div>'
        f'<div style="font-size:14px;font-weight:600;color:{INK}">{title}</div>'
        f'<div style="font-size:13px;color:{SOFT}">{detail}</div></div>' for t, level, title, detail in items)


def _map(lon, lat):
    fig = go.Figure()
    for ring in json.loads(COAST.read_text(encoding="utf-8"))["land"]:
        fig.add_scatter(x=[p[0] for p in ring], y=[p[1] for p in ring], mode="lines", fill="toself", fillcolor="#eceff1",
                        line=dict(color="#cfd5da", width=0.8), hoverinfo="skip", showlegend=False)
    fig.update_layout(height=330, margin=dict(l=0, r=0, t=0, b=0), plot_bgcolor="#e3eff9", paper_bgcolor="white",
                      hovermode="closest", font=dict(color=INK, size=12), legend=dict(orientation="h", y=-0.02, x=0))
    fig.update_xaxes(visible=False, range=lon)
    fig.update_yaxes(visible=False, range=lat, scaleanchor="x", scaleratio=1.05)
    return fig


def customer_map(plan, orders, week):
    """Circle size is revenue delivered this week, colour is on-time delivery."""
    d, L = plan.data, plan.data.locations
    fig = _map([64, 97], [5, 33])
    now = orders[orders.week == week].set_index("customer")
    sold = {c: sum(r.by_week.get(week, 0) for r in orders[orders.customer == c].itertuples()) * d.price(c) for c in d.customers.index}
    top = max(d.customers.demand_per_week[c] * d.price(c) for c in d.customers.index)
    fig.add_scatter(x=[L.lon[p] for p in d.plants.index], y=[L.lat[p] for p in d.plants.index], mode="markers", showlegend=False,
                    marker=dict(symbol="square", size=10, color="#4a5560"), hovertemplate=[f"{d.plants.name[p]}<extra></extra>" for p in d.plants.index])
    for level, colour, label in (("ok", GOOD, "✓ at least 95% on time"), ("watch", WATCH, "! 50% to 95%"), ("bad", BAD, "✕ below 50%")):
        ids = [c for c in d.customers.index if level == ("ok" if now.on_time[c] >= 0.95 * now.demand[c] else
                                                          "watch" if now.on_time[c] >= 0.5 * now.demand[c] else "bad")]
        fig.add_scatter(x=[L.lon[c] for c in ids] or [None], y=[L.lat[c] for c in ids] or [None], mode="markers", name=label,
                        marker=dict(size=[14 + 34 * (sold[c] / top) ** 0.5 for c in ids] or 14, sizemode="diameter", color=colour, opacity=0.8,
                                    line=dict(color="white", width=2)),
                        hovertemplate=[f"<b>{d.customers.name[c]}</b>, {L.city[c]}<br>{short_money(sold[c])} delivered this week"
                                       f"<br>{now.on_time[c] / now.demand[c]:.0%} on time<extra></extra>" for c in ids])
    fig.update_traces(marker_sizemin=6, selector=dict(mode="markers"))
    for c in d.customers.index:
        right = L.lon[c] > 74 and L.lat[c] > 15    # southern labels sit over the sea, clear of the Chennai plant
        fig.add_annotation(x=L.lon[c], y=L.lat[c], text=f"<b>{d.customers.name[c]}</b><br>{short_money(sold[c])}", showarrow=False,
                           xanchor="left" if right else "right", xshift=27 if right else -27, font=dict(size=12, color=INK))
    fig.update_layout(legend_itemsizing="constant")
    return fig


def _along(path, share):
    """Point at a share of the way along a path."""
    legs = [((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5 for a, b in zip(path, path[1:])]
    left = share * sum(legs)
    for (a, b), size in zip(zip(path, path[1:]), legs):
        if left <= size:
            return a[0] + (b[0] - a[0]) * left / size, a[1] + (b[1] - a[1]) * left / size
        left -= size
    return path[-1]


def shipment_map(plan, week):
    d, L = plan.data, plan.data.locations
    fig = _map([57, 143], [-7, 44])
    at = lambda i: (L.lon[i], L.lat[i])
    main = "CHENNAI"
    routes = {m: [at(m), *SEA.get((m, main), []), at(main)] for m in d.materials.index}
    lines = list(routes.values()) + [[at("PUNE"), at("CHENNAI")]] + [[at("HUB"), at(p)] for p in d.plants.index]
    xs, ys = [], []
    for path in lines:
        xs += [p[0] for p in path] + [None]
        ys += [p[1] for p in path] + [None]
    fig.add_scatter(x=xs, y=ys, mode="lines", line=dict(color="#8fa3b5", width=1.2, dash="dot"), hoverinfo="skip", showlegend=False)
    fig.add_scatter(x=[L.lon[i] for i in (*d.plants.index, *d.materials.index, "HUB")], y=[L.lat[i] for i in (*d.plants.index, *d.materials.index, "HUB")],
                    mode="markers", showlegend=False, marker=dict(symbol="square", size=9, color="#4a5560"),
                    hovertemplate=[f"{L.place[i]}, {L.city[i]}<extra></extra>" for i in (*d.plants.index, *d.materials.index, "HUB")])
    for i, text, side in (("CELL", "Cells, Busan", "right"), ("BMS", "Boards, Port Klang", "left"), ("HOUSING", "Housings", "right"),
                          ("CHENNAI", "Plants", "right"), ("HUB", "Hub", "right")):
        fig.add_annotation(x=L.lon[i], y=L.lat[i], text=text, showarrow=False, xanchor={"left": "left", "right": "right"}[side],
                           xshift=9 if side == "left" else -9, yshift=-9 if i == "BMS" else 9 if i == "HUB" else 0, font=dict(size=11, color=INK))
    names = {"ship": "Normal route", "FAST": "Premium freight", "ALT": "Alternate supplier", "HUB": "Reserve stock", "SUB": "Substitute cell"}
    moving = shipments(plan, week)
    for normal, label, colour, symbol in ((True, "Shipment on the normal route", BLUE, "circle"), (False, "Recovery shipment", ORANGE, "diamond")):
        pts = []
        for m, kind, q, share, left in moving:
            if (kind == "ship") == normal:
                path = routes[m] if kind == "ship" else [at(m), at(main)] if kind == "FAST" else [at("HUB" if kind == "HUB" else "BACKUP"), at(main)]
                pts.append((*_along(path, share), 9 + 13 * min(1, q / d.materials.supplier_capacity_per_week[m]),
                            f"<b>{d.materials.name[m]}</b>, {names[kind].lower()}<br>{q:,.0f} units, arrives in week {week + left}<extra></extra>"))
        fig.add_scatter(x=[p[0] for p in pts] or [None], y=[p[1] for p in pts] or [None], mode="markers", name=label,
                        marker=dict(size=[p[2] for p in pts] or 10, color=colour, symbol=symbol, line=dict(color="white", width=2)),
                        hovertemplate=[p[3] for p in pts] or None)
    fig.update_layout(legend_itemsizing="constant")
    return fig


def _chart(fig, height=270):
    fig.update_layout(height=height, margin=dict(l=8, r=8, t=8, b=8), plot_bgcolor="white", paper_bgcolor="white", bargap=0.45,
                      font=dict(color=INK, size=12), legend=dict(orientation="h", y=-0.18, x=0), hovermode="closest")
    fig.update_xaxes(showgrid=False, linecolor="#e6e6e6", title_font_color=SOFT)
    fig.update_yaxes(gridcolor="#eeeeee", zeroline=False, title_font_color=SOFT)
    return fig


def revenue_chart(plan, orders, week):
    d = plan.data
    g = orders[orders.week <= week].groupby("customer", sort=False)[["on_time", "demand"]].sum()
    names = [d.customers.name[c] for c in g.index]
    good = [g.on_time[c] * d.price(c) / 1e7 for c in g.index]
    miss = [(g.demand[c] - g.on_time[c]) * d.price(c) / 1e7 for c in g.index]
    fig = go.Figure()
    for label, vals, colour in (("Delivered on time", good, BLUE), ("Late or cancelled", miss, ORANGE)):
        fig.add_bar(x=names, y=vals, name=label, marker=dict(color=colour, line=dict(color="white", width=2)),
                    hovertemplate="%{x}: ₹%{y:.2f} crore<extra>" + label + "</extra>")
    fig.update_layout(barmode="stack")
    fig.update_yaxes(title="₹ crore")
    return _chart(fig)


def shortage_chart(plan, week):
    d, short = plan.data, shortages(plan, week)
    fig = go.Figure(go.Bar(y=[d.materials.name[m] for m in short], x=list(short.values()), orientation="h", marker_color=ORANGE,
                           text=[f"{v:,.0f}" if v > 0.5 else "none" for v in short.values()], textposition="outside", cliponaxis=False,
                           hovertemplate="%{y}: %{x:,.0f} units short<extra></extra>"))
    top = max(sum(plan.demand[c, week] for c in d.customers.index) * q for q in d.materials.qty_per_pack.values())
    fig.update_xaxes(range=[0, top * 1.3], title="Units short of this week's need")
    fig.update_yaxes(autorange="reversed")
    return _chart(fig)


def capacity_chart(plan, week):
    d, dis = plan.data, plan.disruption
    names, used, spare, extra = [], [], [], []
    for p in d.plants.index:
        made = sum(plan.get("make", g, p, week) for g in ("std", "sub"))
        over = plan.get("overtime", p, week)
        cap = d.plants.capacity_per_week[p] * (1 - (dis.severity if dis.kind == "capacity" and dis.target == p and week in dis.weeks else 0))
        names.append(d.plants.name[p])
        used.append(made - over)
        extra.append(over)
        spare.append(max(cap - made + over, 0))
    fig = go.Figure()
    for label, vals, colour in (("Used", used, BLUE), ("Overtime", extra, ORANGE), ("Free", spare, GREY)):
        fig.add_bar(x=names, y=vals, name=label, marker=dict(color=colour, line=dict(color="white", width=2)),
                    hovertemplate="%{x}: %{y:,.0f} packs<extra>" + label + "</extra>")
    fig.update_layout(barmode="stack")
    fig.update_yaxes(title="Packs a week")
    return _chart(fig)
