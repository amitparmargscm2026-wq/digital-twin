"""Creates data/network_data.xlsx, the illustrative input file for the digital twin.

You only need to run this if you want to reset the Excel file to its original values:
    python make_data.py
"""
from pathlib import Path

import pandas as pd
from openpyxl import load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

OUT = Path(__file__).parent / "data" / "network_data.xlsx"

readme = pd.DataFrame({"About this file": [
    "ALL VALUES ARE ILLUSTRATIVE, built from public figures where we found them. This is not ABC Components or Infosys data.",
    "Sheets 'assumptions' and 'reasons' say why each number was chosen and link to the source.",
    "One period = one week. Money is in Indian rupees. The horizon is 12 weeks.",
    "ABC Components is a Tier-1 supplier that builds one 48V battery pack for four customers.",
    "Change a number here, save the file, and the app recalculates with your number.",
    "Keep the sheet names, the column names and the ID column exactly as they are.",
]})

materials = pd.DataFrame([
    ["CELL", "Battery cell module", 4, 6400, 8.0, "CellCo (single source)", "Busan, South Korea", 5000, 5500, 3],
    ["BMS", "Battery control board", 1, 5500, 1.5, "BoardTech", "Port Klang, Malaysia", 1250, 1400, 1],
    ["HOUSING", "Aluminium housing", 1, 4000, 6.0, "CastWell", "Rajkot, India", 1250, 1400, 1],
], columns=["material_id", "name", "qty_per_pack", "unit_cost", "weight_kg", "supplier", "supplier_city",
            "supplier_capacity_per_week", "lane_capacity_per_week", "transit_weeks"])

plants = pd.DataFrame([
    ["PUNE", "Pune plant", 750, 0, 0.60],
    ["CHENNAI", "Chennai plant", 500, 110, 0.40],
], columns=["plant_id", "name", "capacity_per_week", "overtime_capacity_per_week", "opening_stock_share"])

inventory = pd.DataFrame([
    ["CELL", 4000, 3000], ["BMS", 1500, 600], ["HOUSING", 1500, 0], ["FINISHED_PACK", 400, 0],
], columns=["item_id", "opening_stock", "reserve_hub_stock"])

customers = pd.DataFrame([
    ["HOSP", "Hospital backup", "Emergency power for hospitals", "Hard (ring-fenced, safety-critical)",
     40, 52050, 0, 0, 0, 0, 4, "no", 0, 1.0, 0, "Safety-critical, so it is always served first"],
    ["EV", "EV OEM", "48V pack for light electric vehicles", "Soft (contract with line-stoppage penalty)",
     550, 46100, 1, 8000, 15000, 10000, 3, "no", 2, 0.5, 2300, "Late packs stop a car line and put the platform renewal at risk"],
    ["IND", "Industrial", "Forklifts and stationary storage", "Strategic (flexible if told early)",
     260, 52050, 3, 260, 5200, 4000, 1, "yes", 3, 1.0, 0, "Best margin, and can wait up to 3 weeks if told early"],
    ["DIST", "Distributor", "Aftermarket replacement packs", "Commercial (no contract)",
     150, 45100, 0, 0, 0, 1000, 2, "yes", 2, 1.0, 900, "Lowest margin and no contract, so it is served last"],
], columns=["customer_id", "name", "why_they_buy", "commitment", "demand_per_week", "price",
            "max_wait_weeks", "late_penalty_per_unit_week", "cancellation_charge_per_unit",
            "strategic_value_per_unit", "order_arrival_rank", "accepts_substitute", "renegotiated_wait_weeks",
            "renegotiated_penalty_share", "concession_per_late_unit", "why_this_priority"])

levers = pd.DataFrame([
    ["ALT", "Alternate supplier", "Buy from a second supplier in India that is already part-audited",
     "see assumptions", 1, 2500000, "Procurement", "Procurement; Quality/Engineering"],
    ["FAST", "Premium freight", "Fly parts in, which also bypasses a blocked port",
     0, 1, 300000, "Logistics", "Logistics"],
    ["HUB", "Reposition reserve stock", "Move spare parts from the regional hub to the plants",
     0, 1, 100000, "Logistics", "Logistics"],
    ["XFER", "Transfer between plants", "Move parts from the plant that has them to the plant that needs them",
     0, 1, 50000, "Logistics", "Logistics; Manufacturing"],
    ["OT", "Overtime", "Extra shifts at the Chennai plant",
     1, 0, 400000, "Manufacturing", "Manufacturing"],
    ["SUB", "Substitute cell", "Use a different cell grade for Industrial and Distributor packs only",
     3, 1, 800000, "Quality/Engineering", "Quality/Engineering; Legal/Commercial"],
    ["RENEG", "Renegotiate delivery", "Agree later delivery dates with the EV OEM and the distributor, for a discount",
     1, 0, 100000, "Sales", "Sales; Legal/Commercial"],
], columns=["lever_id", "name", "what_it_means", "setup_weeks", "transit_weeks", "fixed_cost", "owner", "validated_by"])

lever_limits = pd.DataFrame([
    ["ALT", "CELL", 2400], ["ALT", "BMS", 500], ["ALT", "HOUSING", 600],
    ["FAST", "CELL", 3000], ["FAST", "BMS", 900], ["FAST", "HOUSING", 600],
    ["SUB", "CELL", 1200],
], columns=["lever_id", "material_id", "max_units_per_week"])

delivery_lanes = pd.DataFrame([
    ["PUNE-HOSP", "Pune to New Delhi", "PUNE", "HOSP", 1417],
    ["PUNE-EV", "Pune to Bengaluru", "PUNE", "EV", 835],
    ["PUNE-IND", "Pune to Ahmedabad", "PUNE", "IND", 660],
    ["PUNE-DIST", "Pune to Kolkata", "PUNE", "DIST", 2004],
    ["CHENNAI-HOSP", "Chennai to New Delhi", "CHENNAI", "HOSP", 2095],
    ["CHENNAI-EV", "Chennai to Bengaluru", "CHENNAI", "EV", 331],
    ["CHENNAI-IND", "Chennai to Ahmedabad", "CHENNAI", "IND", 1826],
    ["CHENNAI-DIST", "Chennai to Kolkata", "CHENNAI", "DIST", 1676],
], columns=["lane_id", "name", "plant_id", "customer_id", "road_km"])

preparations = pd.DataFrame([
    ["BACKUP", "Qualify the backup supplier early", "The alternate supplier can ship as soon as a disruption starts", 0,
     "The cost is the same qualification fee as in a crisis, paid in advance."],
    ["SAFETY", "Hold one extra week of cells", "4,000 more cell modules at the plants before anything happens", 4000,
     "One week matches the opening stock, so cover doubles. The cost is the yearly holding rate for 12 weeks."],
    ["FLEX", "Sign flexible contracts early", "The renegotiated delivery terms apply as soon as a disruption starts", 0,
     "Legal work is paid in advance. We assume it costs twice a crisis renegotiation, because every contract is reopened."],
], columns=["preparation_id", "name", "what_it_does", "extra_cells", "reason"])

# ---------------------------------------------------------------- sources that were opened on 22 December 2026
PUBLIC, MAIL, TEAM = "Public source", "Project brief", "Team assumption"
BNEF = ("BloombergNEF 2026 battery price survey, via Energy-Storage.news",
        "https://www.energy-storage.news/battery-pack-prices-rise-for-only-second-time-on-record-as-bnef-reports-5-increase-in-2026/")
FX = ("RBI reference rate for 21 Dec 2026 (92.35 rupees per dollar), via MSEI",
      "https://www.msei.in/markets/Currency/Historical-Data/RBIReferenceRateArchives.aspx")
PACK = ("Pylontech US5000 48V, 4.8 kWh battery specification",
        "https://www.offgridtec.com/en/pylontech-us5000-4.8kwh-lifepo4-battery.html")
AIR = ("WorldACD air cargo trends, week 48 of 2026, via AJOT",
       "https://www.ajot.com/news/worldacd-weekly-air-cargo-trends-week-48-2026")
ROAD = ("DPIIT and NCAER logistics cost study 2025, via ThePrint",
        "https://theprint.in/india/governance/railways-cheapest-mode-of-cargo-transport-in-india-finds-govts-first-ever-study-on-freight-costs/2751437")
SEA = ("Fluent Cargo, Busan to Chennai", "https://fluentcargo.com/routes/busan-kr/chennai-in")
SEA2 = ("Fluent Cargo, Malaysia to India", "https://www.fluentcargo.com/routes/malaysia/india")
RBI = ("RBI capacity utilisation, Q4 2025-26", "https://www.rbi.org.in/scripts/PublicationsView.aspx?id=24075")
LD = ("Sample supply contract clause, Law Insider", "https://lawinsider.com/clause/liquidated-damage/_1")
STOP = ("Siemens, The True Cost of Downtime 2024",
        "https://assets.new.siemens.com/siemens/assets/api/uuid:1b43afb5-2d07-47f7-9eb7-893fe7d0bc59/TCOD-2024_original.pdf")
ROADS = ("Maps of India, distance charts for Pune and Chennai", "https://www.mapsofindia.com/distances/pune.html")
TRUCKS = ("Road transport ministry booklet, reported by Maritime Gateway", "https://www.maritimegateway.com/trucks-cover-30-per-cent-distance-day-post-gst/")
PPAP = ("CoLab, How long does PPAP take?", "https://www.colabsoftware.com/faqs/how-long-does-the-ppap-process-typically-take")
WAGE = ("India Briefing, overtime under the OSH Code 2020",
        "https://www.india-briefing.com/news/complete-guide-to-overtime-regulations-for-private-companies-in-india-38926.html/")
CRISIL = ("Crisil Ratings, auto component margins, 3 June 2026",
          "https://coalitiongreenwichuat.crisil.com/content/crisilratings/en/home/newsroom/press-releases/2026/06/auto-component-margins-seen-at-10pt5-11percent-amid-west-asia-conflict.html")
MAIL_SEP = ("Project brief", "")
MAIL_NOV = ("Project brief", "")
NONE = ("", "")

assumptions = pd.DataFrame([
    ["air_cost_per_kg", "Premium (air) freight, rupees per kg", 240, 322, 490,
     "The world average in November 2026 was 3.49 dollars a kg, or 322 rupees. Low is 25% cheaper. High is the spot rate of 4.06 dollars plus 30% for dangerous-goods handling, which is our guess. Korea to India may differ.",
     PUBLIC, *AIR],
    ["road_cost_per_kg", "Road freight between hub and plants, rupees per kg", 4, 12, 24,
     "Pune to Chennai is about 1,050 km by road (Rome2Rio). A small truck costs 11.03 rupees per tonne-km, which gives 12 rupees a kg. Low uses the all-truck average of 3.78. High doubles the base for urgency.",
     PUBLIC, *ROAD],
    ["alt_premium_pct", "Alternate supplier price premium, share of part cost (0.20 = 20%)", 0.10, 0.20, 0.37,
     "Average packs cost 121 dollars per kWh in India and 88 in China, a gap of 37%. That is our high case. Base is about half, because cells are only part of a pack.",
     PUBLIC, *BNEF],
    ["sub_premium_pct", "Substitute cell price premium, share of part cost (0.10 = 10%)", 0.04, 0.08, 0.20,
     "Small lots and extra lot testing. No public figure was found.", TEAM, *NONE],
    ["overtime_cost_per_pack", "Overtime cost per pack, rupees", 1200, 1800, 3000,
     "The law requires double wages. If labour is a third of the 5,500 rupee conversion cost (our guess), doubling it adds about 1,800.",
     PUBLIC, *WAGE],
    ["conversion_cost_per_pack", "Normal conversion cost per pack, rupees", 5500, 5500, 5500,
     "Labour, energy and overhead. Set so that total cost and price give the margins in the project brief.", TEAM, *NONE],
    ["penalty_multiplier", "Delay penalties and cancellation charges, multiplier", 0.5, 1.0, 2.0,
     "Contracts differ widely, so half and double are both tested.", TEAM, *NONE],
    ["margin_multiplier", "Customer margins, multiplier", 0.7, 1.0, 1.3,
     "Tests whether the advice depends on the margins.", TEAM, *NONE],
    ["alt_setup_weeks", "Alternate supplier qualification time, weeks", 2, 4, 8,
     "Part approval (PPAP) takes a few weeks to several months. Four weeks assumes the supplier is already part-audited.",
     PUBLIC, *PPAP],
    ["fixed_cost_multiplier", "One-time cost of starting a recovery action, multiplier", 0.5, 1.0, 2.0,
     "The one-time costs are our estimates, so half and double are both tested.", TEAM, *NONE],
    ["holding_rate", "Cost of holding stock, share of its value per year (0.20 = 20%)", 0.15, 0.20, 0.30,
     "Covers capital, space and ageing. Used only for the extra stock on the Prepare page.", TEAM, *NONE],
    ["truck_km_per_day", "Distance a truck covers in a day (km)", 225, 300, 325,
     "Trucks in India cover 300 to 325 km a day on average, up from about 225 km before GST. We use the lower end. It sets the delivery days shown on the Network page.", PUBLIC, *TRUCKS],
    ["leadership_threshold", "Extra recovery cost needing senior approval, rupees", 2500000, 2500000, 2500000,
     "Example limit. The brief asks for senior approval of material overrides but gave no figure.", TEAM, *NONE],
    ["auto_approval_limit", "Recovery cost that could be auto-approved in future, rupees", 500000, 500000, 500000,
     "Example limit. It only flags a plan. The app never carries out an action.", TEAM, *NONE],
], columns=["key", "assumption", "low", "base", "high", "reason", "evidence", "source", "link"])

# Why each number in the other sheets is what it is. "rows" can name several rows, split by a semicolon.
reasons = pd.DataFrame([
    ["Pack design", "materials", "CELL;BMS;HOUSING", "qty_per_pack",
     "The product is a 48V pack of 4.8 kWh, a size sold today. We split it into four 1.2 kWh cell modules, one control board and one housing.", PUBLIC, *PACK],
    ["Cell module cost", "materials", "CELL", "unit_cost",
     "The average LFP cell costs 58 dollars per kWh. 58 x 1.2 kWh x 92.35 rupees = 6,427, rounded to 6,400.", PUBLIC, *BNEF],
    ["Board and housing cost", "materials", "BMS;HOUSING", "unit_cost",
     "No public price was found. With conversion they bring the pack cost to 40,600 rupees, which fits the price and margin checks below.", TEAM, *NONE],
    ["Part weights", "materials", "CELL;BMS;HOUSING", "weight_kg",
     "A real 48V 4.8 kWh pack weighs 39.7 kg. Ours adds up to 39.5 kg. The split between parts is our estimate.", PUBLIC, *PACK],
    ["Supplier capacity", "materials", "CELL;BMS;HOUSING", "supplier_capacity_per_week",
     "Set at 1.25 times normal need, so suppliers run at 80%. Indian manufacturing runs at 77.4%.", PUBLIC, *RBI],
    ["Transport lane capacity", "materials", "CELL;BMS;HOUSING", "lane_capacity_per_week",
     "About 10% above supplier capacity, so lanes do not bind in normal weeks. The Impact page tests this.", TEAM, *NONE],
    ["Cell transit time", "materials", "CELL", "transit_weeks",
     "The fastest listed sailing from Busan to the Chennai area takes about 18 days. Adding 3 days for customs and inland (our guess) gives 3 weeks. A direct Chennai sailing can take 22 days.", PUBLIC, *SEA],
    ["Control board transit time", "materials", "BMS", "transit_weeks",
     "Port Klang to Chennai takes about 3 days by sea. Adding 3 days for customs and inland gives one week.", PUBLIC, *SEA2],
    ["Housing transit time", "materials", "HOUSING", "transit_weeks",
     "Road delivery within India fits inside one week.", TEAM, *NONE],
    ["Plant capacity", "plants", "PUNE;CHENNAI", "capacity_per_week",
     "Together 1,250 packs for a demand of 1,000, so plants run at 80%. Indian manufacturing runs at 77.4%.", PUBLIC, *RBI],
    ["Overtime capacity", "plants", "PUNE;CHENNAI", "overtime_capacity_per_week",
     "About 10 extra hours on a 48-hour week at Chennai, or 22% more. Pune is assumed to have no overtime crew.", TEAM, *NONE],
    ["Share of work by plant", "plants", "PUNE;CHENNAI", "opening_stock_share",
     "Follows the capacity of each plant: 750 and 500 packs.", TEAM, *NONE],
    ["Opening parts stock", "inventory", "CELL;BMS;HOUSING", "opening_stock",
     "One week of cells, because they are costly to hold. One and a half weeks of the cheaper parts.", TEAM, *NONE],
    ["Opening finished stock", "inventory", "FINISHED_PACK", "opening_stock",
     "About two working days of sales, for a plant that builds to customer schedules.", TEAM, *NONE],
    ["Reserve stock at the hub", "inventory", "CELL;BMS;HOUSING;FINISHED_PACK", "reserve_hub_stock",
     "Less than one week of the two imported parts. Local housings need no reserve.", TEAM, *NONE],
    ["Weekly demand", "customers", "HOSP;EV;IND;DIST", "demand_per_week",
     "The brief gives shares of 55%, 30% and 15%. We scaled them to 1,000 packs a week and moved 40 industrial packs to hospitals, to include a hard commitment.", MAIL, *MAIL_SEP],
    ["EV OEM price", "customers", "EV", "price",
     "Car battery packs average 104 dollars per kWh. 104 x 4.8 kWh x 92.35 = 46,100 rupees. This leaves a 12% margin, as in the project brief. Crisil puts the sector near 12% last year.", PUBLIC, *BNEF],
    ["Industrial and hospital price", "customers", "IND;HOSP", "price",
     "Gives the 22% margin in the brief. It is within 3% of the average pack price in India, 121 dollars per kWh or about 53,600 rupees.", PUBLIC, *BNEF],
    ["Distributor price", "customers", "DIST", "price",
     "Gives the 10% margin in the brief.", MAIL, *MAIL_SEP],
    ["How long customers wait", "customers", "HOSP;EV;IND;DIST", "max_wait_weeks",
     "The brief says industrial customers accept 2 to 3 weeks if told early. One week for the EV OEM and none for the others are our assumptions.", MAIL, *MAIL_SEP],
    ["EV late penalty", "customers", "EV", "late_penalty_per_unit_week",
     "About 17% of price a week. The real exposure is far larger: an hour of stoppage costs a big car plant 2.3 million dollars. We stay low because suppliers rarely pay all of it.", TEAM, *STOP],
    ["Industrial late penalty", "customers", "IND", "late_penalty_per_unit_week",
     "A common contract clause charges 0.5% of order value a week. 0.5% x 52,050 = 260 rupees.", PUBLIC, *LD],
    ["Hospital and distributor late penalty", "customers", "HOSP;DIST", "late_penalty_per_unit_week",
     "Hospital supply is a hard rule, so it is not priced. Distributors have no contract, as in the brief.", MAIL, *MAIL_SEP],
    ["EV cancellation charge", "customers", "EV", "cancellation_charge_per_unit",
     "About a third of the price, as the extra cost to the OEM of buying a pack elsewhere at short notice.", TEAM, *NONE],
    ["Industrial cancellation charge", "customers", "IND", "cancellation_charge_per_unit",
     "The same contract clause caps damages at 10% of order value. 10% x 52,050 = 5,205, rounded to 5,200.", PUBLIC, *LD],
    ["Hospital and distributor cancellation charge", "customers", "HOSP;DIST", "cancellation_charge_per_unit",
     "Hospital supply is a hard rule. Distributors have no contract.", MAIL, *MAIL_SEP],
    ["Strategic value", "customers", "HOSP;EV;IND;DIST", "strategic_value_per_unit",
     "The brief asks us to weigh key accounts and future business. The EV figure is highest because the platform renewal is at stake. It guides the ranking and is never added to money totals.", TEAM, *MAIL_NOV],
    ["Wait after renegotiation", "customers", "HOSP;EV;IND;DIST", "renegotiated_wait_weeks",
     "One more week for the EV OEM and two for the distributor. Industrial customers are already flexible. Hospitals are never asked.", TEAM, *NONE],
    ["Penalty after renegotiation", "customers", "HOSP;EV;IND;DIST", "renegotiated_penalty_share",
     "The EV OEM halves its late penalty in return for early notice and a discount. Others keep their terms.", TEAM, *NONE],
    ["Discount after renegotiation", "customers", "HOSP;EV;IND;DIST", "concession_per_late_unit",
     "Rupees per late pack. About 5% of price for the EV OEM and 2% for the distributor, as the price of agreeing to wait.", TEAM, *NONE],
    ["Road distance to customers", "delivery_lanes",
     "PUNE-HOSP;PUNE-EV;PUNE-IND;PUNE-DIST;CHENNAI-HOSP;CHENNAI-EV;CHENNAI-IND;CHENNAI-DIST", "road_km",
     "Published distance between the cities. The Chennai figures come from the same site's Chennai chart. Each customer group is placed in one city, which is our choice.",
     PUBLIC, *ROADS],
    ["Order of arrival", "customers", "HOSP;EV;IND;DIST", "order_arrival_rank",
     "Used only for the first come, first served comparison. Large industrial buyers are assumed to order earliest.", TEAM, *NONE],
    ["Set-up time of each action", "levers", "ALT;FAST;HUB;XFER;OT;SUB;RENEG", "setup_weeks",
     "Freight, hub moves and plant transfers can start at once. A renegotiation needs a week of talks. Overtime needs a week of notice. The substitute needs 3 weeks of engineering checks. It avoids full part approval because it is not sold to the EV OEM.", TEAM, *NONE],
    ["Delivery time of each action", "levers", "ALT;FAST;HUB;XFER;OT;SUB;RENEG", "transit_weeks",
     "Overtime and new terms need no transport. Air and road deliveries take days, so they fit inside one week. Batteries flown alone need a cargo aircraft.", PUBLIC,
     "IATA lithium battery guidance", "https://www.iata.org/contentassets/05e6d8742b0047259bf3a700bc9d42b9/lithium-battery-guidance-document.pdf"],
    ["One-time cost of each action", "levers", "ALT;FAST;HUB;XFER;OT;SUB;RENEG", "fixed_cost",
     "Audit and tooling for the new supplier cost most. Booking a truck costs least. These are our estimates, tested at half and double.", TEAM, *NONE],
    ["Weekly limit of each action", "lever_limits", "ALT;FAST;SUB", "max_units_per_week",
     "A second source covers about half of normal need. 3,000 cell modules weigh 24 tonnes, part of one freighter. The substitute covers about three quarters of Industrial and Distributor demand.", TEAM, *NONE],
], columns=["input", "sheet", "rows", "column", "reason", "evidence", "source", "link"])
# Fixed = set by physics, the market or a customer. Changeable = ABC can decide it.
CHANGEABLE = {"Overtime capacity", "Share of work by plant", "Opening parts stock", "Opening finished stock", "Reserve stock at the hub",
              "Strategic value", "Weekly limit of each action", "Wait after renegotiation", "Penalty after renegotiation",
              "Discount after renegotiation"}
reasons["control"] = ["Changeable" if i in CHANGEABLE else "Fixed" for i in reasons.input]
assumptions["control"] = ["Changeable" if k in ("leadership_threshold", "auto_approval_limit") else "Fixed" for k in assumptions.key]

locations = pd.DataFrame([
    ["CELL", "CellCo", "Busan", 35.10, 129.04, "South Korea is a major battery cell maker, and Busan is its main container port."],
    ["BMS", "BoardTech", "Port Klang", 3.00, 101.40, "Malaysia is an electronics hub with short sailings to Chennai."],
    ["HOUSING", "CastWell", "Rajkot", 22.30, 70.80, "Rajkot is known for its casting and engineering firms."],
    ["PUNE", "Pune plant", "Pune", 18.52, 73.86, "Pune is a large automotive cluster."],
    ["CHENNAI", "Chennai plant", "Chennai", 13.08, 80.27, "Chennai is a large automotive cluster with a container port."],
    ["HUB", "Reserve hub", "Nagpur", 21.15, 79.09, "Nagpur is near the centre of India, so it can reach both plants by road."],
    ["BACKUP", "Alternate and substitute suppliers", "Visakhapatnam", 17.69, 83.22, "Placed in India, away from the main supplier's route, so one event does not stop both."],
    ["HOSP", "Hospital backup", "New Delhi", 28.61, 77.21, "A large cluster of hospitals."],
    ["EV", "EV OEM", "Bengaluru", 12.97, 77.59, "A centre for electric vehicle makers."],
    ["IND", "Industrial", "Ahmedabad", 23.02, 72.57, "Gujarat is a large industrial state."],
    ["DIST", "Distributor", "Kolkata", 22.57, 88.36, "Covers the east, which the other customers do not."],
], columns=["location_id", "place", "city", "lat", "lon", "reason"])

SHEETS = {"READ_ME": readme, "materials": materials, "plants": plants, "inventory": inventory,
          "customers": customers, "levers": levers, "preparations": preparations, "delivery_lanes": delivery_lanes, "lever_limits": lever_limits, "assumptions": assumptions, "reasons": reasons, "locations": locations}


def main():
    OUT.parent.mkdir(exist_ok=True)
    with pd.ExcelWriter(OUT, engine="openpyxl") as writer:
        for name, df in SHEETS.items():
            df.to_excel(writer, sheet_name=name, index=False)
    wb = load_workbook(OUT)
    for ws in wb:
        ws.freeze_panes = "A2"
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1757AC")
            cell.alignment = Alignment(wrap_text=True, vertical="top")
        for i, col in enumerate(ws.columns, 1):
            width = max(len(str(c.value or "")) for c in col[1:])
            ws.column_dimensions[get_column_letter(i)].width = min(max(width + 2, 14), 90)
    wb.save(OUT)
    print("Created", OUT)


if __name__ == "__main__":
    main()
