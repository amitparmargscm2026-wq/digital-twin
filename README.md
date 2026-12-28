# Supply network digital twin

A small working app for the ABC Components project. It shows a normal supply network, breaks it, compares recovery options, recommends one, and records who approved it.

**New in version 5:** a planning assistant you can talk to, and a trained AI model that suggests what to do.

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
Next time, do only steps 4, 5 and 7. The first question to the assistant takes a few seconds more, because the model learns from its cases when the app starts.

**Already running an older version?** Unzip this one into a new place, then do steps 4 to 7. Do not skip step 6, because this version needs one more tool.

### If something goes wrong

| Message | What to do |
|---|---|
| `python` is not recognized | On Windows, type `py` instead of `python`. On a Mac, type `python3`. If that fails too, install Python again and tick **Add Python to PATH**. |
| `No module named streamlit` | Run step 6 again. |
| `File does not exist: app.py` | You opened the wrong folder. Repeat step 4. |
| The input file could not be used | Run `python make_data.py` to restore the original Excel file. |

## Three-minute demo of the assistant

1. **Ask the assistant.** Type the name Kavya, choose Supply planner and press **Start**.
2. Press **Any issues today?** Say: "It lists problems from inside and outside the company, and puts the biggest one first."
3. Press **Let's go deeper into 1**. Say: "The supplier hopes for 4 weeks. The model learned that such guesses are often wrong, so it looks at 3 to 6 weeks."
4. Press **What are the alternatives?** Show the primary, the secondary, the benefit and the main risk.
5. Press **Why did you choose it?** Then type: `what if 1 and 2 happen together`. Say: "The model never saw two problems at once in training."
6. Type `send the primary for approval`, then open **6 Approval and log**. Say: "The AI suggests. People decide."
7. Open **10 AI model** and show the test on disruptions it never saw.

## How to explain the AI in simple words

> We did not give the model the answers for each disruption. We let the twin create 6,000 different disruptions, and the model learned which recovery plans worked in which situations. When something new happens, it is not told how long it will last. It looks at similar past cases, tries the plans for a short, a likely and a long disruption, and suggests the best one. The calculator still works out the money, and a person still approves.

| Question | Answer |
|---|---|
| Which model is it? | A random forest: many decision trees that find the most similar past cases. |
| Does it only repeat what you fed in? | No. We tested it on disruptions it never saw, on two at once, and on types removed from its training. The scores are on page **10 AI model**. |
| What does the score mean? | The share of the possible gain that it reaches. 100% needs perfect knowledge of the future. |
| What is its biggest limit? | It learned from our own simulator, so it still reflects our assumptions. Real disruption records would improve it. |
| Is the chat like ChatGPT? | No. It understands a fixed set of questions with written rules. The trained AI is in the choice of the plan. |
| Are the issues real news? | No. They are examples in `data/todays_issues.csv`. |

## Five-minute demo of the charts

Keep the panel on the left at its starting values: battery cell supplier shut down, weeks 3 to 6.

1. **Dashboard.** Switch on **Play the weeks** and let the story run once. Say: "This is a simulation, not a live feed."
2. **Read an alert.** Pick the first example alert and press **Use this scenario**. Say: "It follows written rules, this page is not an AI model, and it cannot approve anything."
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
- **Same inputs, same answer.** There is no AI and no randomness in the rupees and packs. The AI only suggests which plan to choose.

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
| Assistant that lists issues, goes deeper and compares alternatives | Ask the assistant |
| AI for mitigation, tested on unseen disruptions | Ask the assistant, AI model |
| Reads an alert, explains and drafts a summary | Read an alert |
| Options must land inside the horizon | Options |
| Beats pro rata and first come, first served | Recommendation |
| Low, base and high tests | Recommendation |
| Approval, override, escalation, audit trail | Approval and log |
| Hand-checked example, no stock created, no double counting | Proof |
| The 12 KPIs, with premium freight shown inside recovery cost | KPIs |
| Assumptions register with reasons and sources | Data |

## Not done yet

- **Dataset.** This version is fully synthetic.
- **Live outside news.** The issues on the first page are examples.
- **Free conversation.** The assistant knows a fixed set of questions. Understanding any question needs a paid language model.
- **Real training data.** The model learned only from simulated disruptions.
- **Hosted log.** On the hosted version all visitors share one decision log, and it is erased when the app restarts.
- **Live feed.** The dashboard plays a simulation. Results update when an input or the Excel file changes. No ERP or other system is connected.
- **Login.** Names on approvals are typed by hand.
- **Known length.** The chart pages assume everyone knows how long the disruption will last. The assistant does not.
- **Sources.** Some inputs have no public figure behind them, for example the control board cost and the strategic value. The Data page marks these "Team assumption". Never call them sourced.

## Files

| File | What it is |
|---|---|
| `app.py` | The screens |
| `dashboard.py` | The dashboard's maps, alerts and charts |
| `planner.py` | The assistant you talk to |
| `ai.py` | The trained model |
| `train_ai.py` | Builds the training cases and tests the model. You do not need to run it |
| `assistant.py` | Reads a written alert with rules |
| `engine.py` | The calculations |
| `governance.py` | Approvals and the log |
| `data/network_data.xlsx` | All the numbers. Change them here |
| `data/todays_issues.csv` | Today's example issues. Change them here |
| `data/ai_cases.npz`, `data/ai_report.json` | The training cases and the test results |
| `data/coastline.json` | Map outline from Natural Earth (public domain) |
| `make_data.py` | Restores the original Excel file |
| `tests/` | Automatic checks. Run them with `python -m pytest` |
| `logs/` | The decision log, created when you submit the first plan |
