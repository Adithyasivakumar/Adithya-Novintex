import json
import os
from datetime import date

from dotenv import load_dotenv

from app.database import connect
from app.rules import evaluate_request, get_leave_rules

load_dotenv()


def get_leave_balance(user_id: int) -> dict:
    """Return one employee's remaining paid leave."""
    with connect() as connection:
        row = connection.execute(
            "SELECT total_days, used_days FROM leave_balances WHERE user_id = ?",
            (user_id,),
        ).fetchone()
    if row is None:
        raise ValueError("Leave balance not found.")
    return {
        "total_days": row["total_days"],
        "used_days": row["used_days"],
        "remaining_days": row["total_days"] - row["used_days"],
    }


def get_team_calendar(team: str, start_date: str, end_date: str) -> list[dict]:
    """Return approved leave overlapping the requested date range."""
    with connect() as connection:
        rows = connection.execute(
            """
            SELECT u.name, r.start_date, r.end_date
            FROM leave_requests r
            JOIN users u ON u.id = r.user_id
            WHERE u.team = ? AND r.status = 'approved'
              AND r.start_date <= ? AND r.end_date >= ?
            ORDER BY r.start_date, u.name
            """,
            (team, end_date, start_date),
        ).fetchall()
    return [dict(row) for row in rows]


def _save_tool_log(request_id: int, tool_name: str, result: object) -> None:
    with connect() as connection:
        connection.execute(
            """
            INSERT INTO agent_logs (request_id, tool_name, tool_result)
            VALUES (?, ?, ?)
            """,
            (request_id, tool_name, json.dumps(result)),
        )


def _run_tool(request_id: int, name: str, arguments: dict, team: str) -> object:
    if name == "get_leave_balance":
        result = get_leave_balance(int(arguments["user_id"]))
    elif name == "get_team_calendar":
        result = get_team_calendar(
            team, arguments["start_date"], arguments["end_date"]
        )
    elif name == "get_leave_rules":
        result = get_leave_rules()
    else:
        raise ValueError(f"Unknown AI tool: {name}")
    _save_tool_log(request_id, name, result)
    return result


def _fallback(conflicts: list[str], violations: list[str]) -> dict:
    if violations:
        recommendation = "reject"
        detail = " ".join(violations + conflicts)
    elif conflicts:
        recommendation = "review"
        detail = "Team capacity is reached on the requested date(s)."
    else:
        recommendation = "approve"
        detail = "The request meets the balance, notice, duration, holiday, and team rules."
    return {
        "recommendation": recommendation,
        "explanation": f"{detail} A manager makes the final decision.",
        "conflicts": conflicts,
    }


def make_recommendation(request_id: int, user_id: int, team: str,
                        start_date: date, end_date: date) -> dict:
    """Use Claude tool calls when configured, otherwise explain rule results."""
    api_key = os.getenv("ANTHROPIC_API_KEY")
    balance = get_leave_balance(user_id)
    calendar = get_team_calendar(team, start_date.isoformat(), end_date.isoformat())
    rule_check = evaluate_request(
        start_date, end_date, balance["remaining_days"], calendar
    )
    tool_definitions = [
        {
            "name": "get_leave_balance",
            "description": "Get the employee's total, used, and remaining leave days.",
            "input_schema": {
                "type": "object",
                "properties": {"user_id": {"type": "integer"}},
                "required": ["user_id"],
            },
        },
        {
            "name": "get_team_calendar",
            "description": "Find approved team leave during the requested dates.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "start_date": {"type": "string"},
                    "end_date": {"type": "string"},
                },
                "required": ["start_date", "end_date"],
            },
        },
        {
            "name": "get_leave_rules",
            "description": "Get company leave limits and holidays.",
            "input_schema": {"type": "object", "properties": {}},
        },
    ]
    tool_arguments = {
        "get_leave_balance": {"user_id": user_id},
        "get_team_calendar": {
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
        },
        "get_leave_rules": {},
    }

    if api_key:
        from anthropic import Anthropic

        client = Anthropic(api_key=api_key)
        messages = [
            {
                "role": "user",
                "content": (
                    f"Evaluate leave request {request_id} from {start_date} "
                    f"through {end_date}. Call each tool once, then return JSON "
                    "with recommendation (approve, reject, or review), a simple "
                    "2-3 sentence explanation, and conflicts (a list). A manager "
                    "makes the final decision. Normal-code rule check: "
                    f"{json.dumps(rule_check)}"
                ),
            }
        ]
        response = client.messages.create(
            model=os.getenv("ANTHROPIC_MODEL", "claude-haiku-4-5-20251001"),
            max_tokens=500,
            system=(
                "You are a leave-request helper. Use the three tools and their "
                "results. Do not approve leave; recommend a decision to a manager."
            ),
            tools=tool_definitions,
            tool_choice={"type": "any"},
            messages=messages,
        )
        tools_called = set()
        for _ in range(4):
            tool_uses = [
                block for block in response.content if block.type == "tool_use"
            ]
            if not tool_uses:
                break
            messages.append({"role": "assistant", "content": response.content})
            tool_results = []
            for tool_use in tool_uses:
                if tool_use.name not in tool_arguments:
                    raise ValueError(f"Unknown AI tool: {tool_use.name}")
                result = _run_tool(
                    request_id, tool_use.name, tool_arguments[tool_use.name], team
                )
                tools_called.add(tool_use.name)
                tool_results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": tool_use.id,
                        "content": json.dumps(result),
                    }
                )
            messages.append({"role": "user", "content": tool_results})
            response = client.messages.create(
                model=os.getenv("ANTHROPIC_MODEL", "claude-haiku-4-5-20251001"),
                max_tokens=500,
                system=(
                    "Return only JSON with recommendation (approve, reject, or "
                    "review), a simple 2-3 sentence explanation, and conflicts "
                    "(a list). The manager makes the final decision."
                ),
                tools=tool_definitions,
                messages=messages,
            )
        text = "".join(
            block.text for block in response.content if block.type == "text"
        )
    else:
        tools_called = set()
        text = ""

    for tool_name, arguments in tool_arguments.items():
        if tool_name not in tools_called:
            _run_tool(request_id, tool_name, arguments, team)
    result = rule_check
    if not api_key:
        return _fallback(result["conflicts"], result["violations"])

    try:
        recommendation = json.loads(text)
    except json.JSONDecodeError as error:
        raise RuntimeError("AI returned an invalid recommendation.") from error
    if not isinstance(recommendation, dict):
        raise RuntimeError("AI recommendation must be a JSON object.")
    if recommendation.get("recommendation") not in {"approve", "reject", "review"}:
        raise RuntimeError("AI returned an unsupported recommendation.")
    if not isinstance(recommendation.get("explanation"), str):
        raise RuntimeError("AI recommendation is missing an explanation.")
    recommendation["conflicts"] = result["conflicts"]
    if result["violations"]:
        recommendation["recommendation"] = "reject"
    elif result["conflicts"]:
        recommendation["recommendation"] = "review"
    elif recommendation["recommendation"] == "reject":
        recommendation["recommendation"] = "review"
    return recommendation
