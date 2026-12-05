# Daywise

Daywise is a small employee attendance and leave workspace. Employees can request
time off, ask for attendance-time corrections, check their balance, and follow
manager decisions. Managers review requests, see the approved team leave calendar,
and can follow a shared activity feed. Leave recommendations are advisory; the
manager makes the final decision. Admins can manage employee and manager accounts,
adjust employee leave balances, and review requests across all teams.

## Run locally

From the project root, run these three commands:

1. `python3 -m venv .venv && cp -n .env.example .env`
2. `.venv/bin/pip install -r requirements.txt`
3. `.venv/bin/python -m app.seed && .venv/bin/uvicorn app.main:app --reload`

Open [http://127.0.0.1:8000](http://127.0.0.1:8000) for the employee workspace,
[http://127.0.0.1:8000/manager](http://127.0.0.1:8000/manager) for the manager
workspace, and [http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs) for the API.
The Admin workspace is at [http://127.0.0.1:8000/admin](http://127.0.0.1:8000/admin).
Edit `.env` to set `ANTHROPIC_API_KEY` for Claude. Without it, the rule-based
explanation fallback works without an external AI call.
The demo login is a role-specific dropdown without passwords; it is not production
authentication. The seeded Admin account is Alex Morgan. Admins can create, edit,
deactivate, reactivate, or delete employee and manager accounts. Accounts with
attendance or request history can only be deactivated so their records are retained.
The seed includes a pending attendance correction to make the review flow easy to try.

## Architecture

1. Plain HTML, CSS, and JavaScript in `static/` provide employee, manager, and admin pages.
2. FastAPI in `app/main.py` serves those pages and the JSON API.
3. SQLite in `app/database.py` stores users, balances, leave and attendance records, activity, and AI tool logs.
4. `app/rules.py` owns editable leave limits and normal-code rule checks.
5. `app/agent.py` calls leave-check tools and optional Claude; managers decide outcomes.

## AI tools

- `get_leave_balance(user_id)` returns total, used, and remaining leave days.
- `get_team_calendar(team, start_date, end_date)` returns approved team leave.
- `get_leave_rules()` returns the limits and holiday list.

Tool results are recorded in `agent_logs` and can be viewed on a pending leave
request. Submissions and manager decisions appear in the recent activity feed.
Rule eligibility is computed in normal Python, not decided by the AI. The AI
recommendation never changes request status.

Employees can submit an attendance correction with a reason and requested
clock-in/out times. The recorded values are loaded from their attendance record;
approval updates that record, while rejection leaves it unchanged.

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

Run the rule and request-workflow tests with
`.venv/bin/python -m unittest discover -s tests -v`.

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
