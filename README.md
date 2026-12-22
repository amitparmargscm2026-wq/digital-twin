# Supply network digital twin

A small working app for the ABC Components project. It shows a normal supply network, breaks it, compares recovery options, recommends one, and records who approved it.

**All data is illustrative.** It is built from public figures where we found them, and every input has a written reason. The app does not use ABC, Infosys, the public Moetz dataset, or the team's earlier Excel files.

## Run it for the first time (about 15 minutes)

1. Install **Python** from https://www.python.org/downloads/. On Windows, tick **Add Python to PATH** if the installer shows it.
2. Install **VS Code** from https://code.visualstudio.com/.
3. Unzip `the project zip`. On Windows, right-click it and choose **Extract All**. Do not run it from inside the zip.
4. In VS Code, choose **File > Open Folder** and pick the `digital-twin` folder, the one that contains `app.py`.
5. Choose **Terminal > New Terminal**. A text box opens at the bottom.
6. Type this and press Enter. It downloads the tools the app needs:

   ```
   python -m pip install -r requirements.txt
   ```
7. Type this and press Enter. Your browser opens with the app:

   ```
   python -m streamlit run app.py
   ```

If the browser does not open, go to http://localhost:8501. To stop the app, click in the terminal and press **Ctrl + C**.
Next time, do only steps 4, 5 and 7.

**Already running an older version?** Unzip this one into a new place, then do steps 4, 5 and 7.

### If something goes wrong

| Message | What to do |
|---|---|
| `python` is not recognized | On Windows, type `py` instead of `python`. On a Mac, type `python3`. If that fails too, install Python again and tick **Add Python to PATH**. |
| `No module named streamlit` | Run step 6 again. |
| `File does not exist: app.py` | You opened the wrong folder. Repeat step 4. |
| The input file could not be used | Run `python make_data.py` to restore the original Excel file. |

## Five-minute demo

Keep the panel on the left at its starting values: battery cell supplier shut down, weeks 3 to 6.

1. **Dashboard.** Switch on **Play the weeks** and let the story run once. Say: "This is a simulation, not a live feed."
2. **Assistant.** Pick the first example alert and press **Use this scenario**. Say: "It follows written rules, it is not an AI model, and it cannot approve anything."
3. **Network.** Show **Normal**, then **Disrupted, no response**, and press **Play**. Say: "The supplier stops in week 3. Parts are three weeks at sea, so deliveries run dry in week 6. Stock covers one more week. Customers feel it in week 7."
4. **Impact.** Show the cost of doing nothing. Say: "Revenue at risk and confirmed loss are separate. The hospital packs are a hard commitment, so the app escalates."
5. **Options.** Say: "It tested 128 combinations on the same disruption, and checked that each action arrives in time." Show who could be asked to wait.
6. **Recommendation.** Show that it beats equal split and first come, first served.
7. **Prepare.** Compare no action, reacting and preparing. Read out the break-even line.
8. **Approval and log.** Submit the plan, sign as one role, and show the log.
9. **KPIs.** Pick one KPI and read out its formula and numbers.

If asked "how do I know it is right?", open **Proof** and work through the 70-pack example.
If asked "where did this number come from?", open **Data**. It gives the reason and the source for every input.

## How it works, in plain words

- **Period:** one week. **Horizon:** 12 weeks.
- **Product:** one 48V battery pack, made from 4 cell modules, 1 control board and 1 housing.
- **Network:** 3 suppliers, 1 reserve hub, 2 plants, 1 finished stock, 4 customers.
- **Method:** a hybrid. The app simulates the network week by week, and a linear programme finds the best plan. A linear programme is a standard method that searches every plan allowed by stock, capacity and lead time.
- **Priority when packs are short:** hard commitments first, then contract penalties and strategic value, then margin. The app never relaxes a hard commitment quietly.
- **Delivery to customers:** by truck at 300 km a day, the nearest plant is 2 to 6 days away and the farthest trip takes 7 days. So a pack counts as delivered in the week it is built. This is a simplification.
- **Same inputs, same answer.** There is no AI and no randomness in the numbers.

## What the app covers, and where it is

| Request | Where |
|---|---|
| Suppliers, parts, BOM, plants, stock, lanes, customers | Network, Data |
| Reconciled baseline, period unit | Network, Proof |
| Shortage, shutdown, capacity, transport, demand surge, quality hold, stock in the wrong place, cost rise | Left panel |
| Disruption spreading week by week | Network (Play), Impact |
| Service, stock, capacity, revenue at risk kept apart from confirmed loss | Impact |
| Which limits bind; timing or total capacity | Impact, Options |
| Alternate source, reallocation, repositioning, substitute, faster freight | Options |
| Renegotiating delivery, scored by legal exposure, penalty, strategic value and customer impact | Options |
| No action, reacting and preparing in advance, side by side | Prepare |
| Action owners, due dates and status, including overdue | Approval and log |
| Fixed and changeable inputs | Data |
| Assistant that reads an alert, explains and drafts a summary | Assistant |
| Options must land inside the horizon | Options |
| Beats pro rata and first come, first served | Recommendation |
| Low, base and high tests | Recommendation |
| Approval, override, escalation, audit trail | Approval and log |
| Hand-checked example, no stock created, no double counting | Proof |
| The 12 KPIs, with premium freight shown inside recovery cost | KPIs |
| Assumptions register with reasons and sources | Data |

## Not done yet

- **Dataset.** This version is fully synthetic.
- **AI.** The assistant follows written rules and fixed templates. It is not an AI model, so do not present it as one. It understands simple alerts in English.
- **Hosted log.** On the hosted version all visitors share one decision log, and it is erased when the app restarts.
- **Live feed.** The dashboard plays a simulation. Results update when an input or the Excel file changes. No ERP or other system is connected.
- **Login.** Names on approvals are typed by hand.
- **Known length.** The engine assumes everyone knows how long the disruption will last.
- **Sources.** Some inputs have no public figure behind them, for example the control board cost and the strategic value. The Data page marks these "Team assumption". Never call them sourced.

## Files

| File | What it is |
|---|---|
| `app.py` | The screens |
| `dashboard.py` | The dashboard's maps, alerts and charts |
| `assistant.py` | The rule-based assistant |
| `engine.py` | The calculations |
| `governance.py` | Approvals and the log |
| `data/network_data.xlsx` | All the numbers. Change them here |
| `data/coastline.json` | Map outline from Natural Earth (public domain) |
| `make_data.py` | Restores the original Excel file |
| `tests/` | Automatic checks. Run them with `python -m pytest` |
| `logs/` | The decision log, created when you submit the first plan |
