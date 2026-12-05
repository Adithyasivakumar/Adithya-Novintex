# TeamLeave

TeamLeave is a small employee leave-request and manager-review demo. Employees can
check their balance and submit a request. The helper checks leave balance, the
approved team calendar, and company rules, then explains a recommendation. Requests
stay pending until a manager approves or rejects them with a comment.

## Run locally

From the project root, run these three commands:

1. `python3 -m venv .venv && cp -n .env.example .env`
2. `.venv/bin/pip install -r requirements.txt`
3. `.venv/bin/python -m app.seed && .venv/bin/uvicorn app.main:app --reload`

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) for the employee page,
[http://127.0.0.1:8000/manager](http://127.0.0.1:8000/manager) for the manager
page, and [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs) for the API.
Edit `.env` to set `ANTHROPIC_API_KEY` for Claude. Without it, the rule-based
explanation fallback works without an external AI call.
The demo login is a role-specific dropdown without passwords; it is not production
authentication.

## Architecture

1. Plain HTML, CSS, and JavaScript in `static/` provide employee and manager pages.
2. FastAPI in `app/main.py` serves those pages and the JSON API.
3. SQLite in `app/database.py` stores users, balances, requests, and agent logs.
4. `app/rules.py` owns editable leave limits and all normal-code checks.
5. `app/agent.py` calls tools and Claude when configured; managers decide outcomes.

## AI tools

- `get_leave_balance(user_id)` returns total, used, and remaining leave days.
- `get_team_calendar(team, start_date, end_date)` returns approved team leave.
- `get_leave_rules()` returns the limits and holiday list.

Tool results are recorded in `agent_logs` and can be viewed on a pending request.
Rule eligibility is computed in normal Python, not decided by the AI. The AI
recommendation never changes request status.

## Business rules

- A request cannot exceed the employee's remaining balance.
- Submit at least 2 days before the first requested day.
- A request can be at most 5 calendar days.
- No more than 2 teammates may be on leave on one date.
- Company holidays are listed in `app/rules.py`.

The demo counts calendar days, including weekends. The seed includes one manager,
five employees, different balances (including a low balance), and overlapping
approved leave entries.

## Tests

Run the focused rule tests with `.venv/bin/python -m unittest discover -s tests -v`.

## Deployment plan

Deploy one FastAPI service on Render's free plan; it also serves the static pages.
Use a persistent disk for the SQLite file if available on the selected plan, since
an instance's local filesystem may not survive restarts. Add `ANTHROPIC_API_KEY`
as a Render environment variable, seed the database during deployment, and start
with:

`uvicorn app.main:app --host 0.0.0.0 --port $PORT`

## AI tool-use note

AI assistance was used to scaffold and review this MVP. Claude is optional at
runtime and only explains results from the tools; its suggestion is advisory, and
the manager makes the final decision.
