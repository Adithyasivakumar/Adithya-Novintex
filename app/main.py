from datetime import date
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.agent import make_recommendation
from app.database import connect, init_db
from app.rules import evaluate_request

BASE_DIR = Path(__file__).resolve().parent.parent
app = FastAPI(title="Employee Attendance and Leave Management")
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")


@app.on_event("startup")
def startup() -> None:
    init_db()


class LeaveRequestInput(BaseModel):
    user_id: int
    start_date: date
    end_date: date
    reason: str = Field(min_length=1, max_length=300)


class DecisionInput(BaseModel):
    manager_id: int
    decision: str
    comment: str = Field(min_length=1, max_length=300)


def get_user(user_id: int):
    with connect() as connection:
        user = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if user is None:
        raise HTTPException(status_code=404, detail="User not found.")
    return user


def require_selected_user(selected_id: int, header_id: int | None):
    if header_id is None or selected_id != header_id:
        raise HTTPException(status_code=403, detail="Choose your own user account.")
    return get_user(header_id)


def get_request(request_id: int):
    with connect() as connection:
        row = connection.execute(
            """
            SELECT r.*, u.name, u.team, u.manager_id
            FROM leave_requests r JOIN users u ON u.id = r.user_id
            WHERE r.id = ?
            """,
            (request_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Leave request not found.")
    return row


@app.get("/")
def home():
    return FileResponse(BASE_DIR / "static" / "employee.html")


@app.get("/manager")
def manager_page():
    return FileResponse(BASE_DIR / "static" / "manager.html")


@app.get("/users")
def users():
    with connect() as connection:
        rows = connection.execute(
            "SELECT id, name, role, team FROM users ORDER BY id"
        ).fetchall()
    return [dict(row) for row in rows]


@app.get("/balance/{user_id}")
def balance(user_id: int, x_user_id: int | None = Header(default=None)):
    viewer = require_selected_user(user_id, x_user_id)
    if viewer["role"] != "employee":
        raise HTTPException(status_code=403, detail="This page is for employees.")
    with connect() as connection:
        row = connection.execute(
            "SELECT total_days, used_days FROM leave_balances WHERE user_id = ?",
            (user_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Leave balance not found.")
    return {
        "total_days": row["total_days"],
        "used_days": row["used_days"],
        "remaining_days": row["total_days"] - row["used_days"],
    }


@app.post("/leave-requests", status_code=201)
def create_leave_request(
    payload: LeaveRequestInput, x_user_id: int | None = Header(default=None)
):
    user = require_selected_user(payload.user_id, x_user_id)
    if user["role"] != "employee":
        raise HTTPException(status_code=403, detail="Only employees can request leave.")
    if not payload.reason.strip():
        raise HTTPException(status_code=400, detail="Please add a short reason.")
    if payload.end_date < payload.start_date:
        raise HTTPException(status_code=400, detail="End date must be on or after start date.")
    days = (payload.end_date - payload.start_date).days + 1
    with connect() as connection:
        cursor = connection.execute(
            """
            INSERT INTO leave_requests
                (user_id, start_date, end_date, days, reason, status)
            VALUES (?, ?, ?, ?, ?, 'pending')
            """,
            (
                payload.user_id,
                payload.start_date.isoformat(),
                payload.end_date.isoformat(),
                days,
                payload.reason.strip(),
            ),
        )
        request_id = cursor.lastrowid
    recommendation = make_recommendation(
        request_id, payload.user_id, user["team"], payload.start_date, payload.end_date
    )
    with connect() as connection:
        connection.execute(
            """
            UPDATE leave_requests
            SET ai_recommendation = ?, ai_explanation = ?
            WHERE id = ?
            """,
            (
                recommendation["recommendation"],
                recommendation["explanation"],
                request_id,
            ),
        )
    return {"id": request_id, "status": "pending", **recommendation}


@app.get("/leave-requests")
def employee_requests(
    user_id: int, x_user_id: int | None = Header(default=None)
):
    user = require_selected_user(user_id, x_user_id)
    if user["role"] != "employee":
        raise HTTPException(status_code=403, detail="This page is for employees.")
    with connect() as connection:
        rows = connection.execute(
            """
            SELECT id, start_date, end_date, days, reason, status,
                   ai_recommendation, ai_explanation, manager_comment, created_at
            FROM leave_requests WHERE user_id = ? ORDER BY created_at DESC
            """,
            (user_id,),
        ).fetchall()
    return [dict(row) for row in rows]


@app.get("/manager/requests")
def manager_requests(
    manager_id: int, x_user_id: int | None = Header(default=None)
):
    manager = require_selected_user(manager_id, x_user_id)
    if manager["role"] != "manager":
        raise HTTPException(status_code=403, detail="Manager access required.")
    with connect() as connection:
        rows = connection.execute(
            """
            SELECT r.*, u.name AS employee_name,
                   b.total_days - b.used_days AS remaining_days
            FROM leave_requests r
            JOIN users u ON u.id = r.user_id
            JOIN leave_balances b ON b.user_id = u.id
            WHERE r.status = 'pending' AND u.manager_id = ?
            ORDER BY r.created_at
            """,
            (manager_id,),
        ).fetchall()
        requests = []
        for row in rows:
            item = dict(row)
            calendar = connection.execute(
                """
                SELECT u.name, r.start_date, r.end_date
                FROM leave_requests r JOIN users u ON u.id = r.user_id
                WHERE u.team = ? AND r.status = 'approved'
                  AND r.start_date <= ? AND r.end_date >= ?
                """,
                (manager["team"], item["end_date"], item["start_date"]),
            ).fetchall()
            check = evaluate_request(
                date.fromisoformat(item["start_date"]),
                date.fromisoformat(item["end_date"]),
                item["remaining_days"],
                [dict(entry) for entry in calendar],
            )
            item["conflicts"] = check["conflicts"]
            requests.append(item)
    return requests


@app.post("/leave-requests/{request_id}/decision")
def decide_request(
    request_id: int,
    payload: DecisionInput,
    x_user_id: int | None = Header(default=None),
):
    manager = require_selected_user(payload.manager_id, x_user_id)
    if manager["role"] != "manager":
        raise HTTPException(status_code=403, detail="Manager access required.")
    if payload.decision not in {"approve", "reject"}:
        raise HTTPException(status_code=400, detail="Decision must be approve or reject.")
    if not payload.comment.strip():
        raise HTTPException(status_code=400, detail="Please add a short decision reason.")
    request = get_request(request_id)
    if request["manager_id"] != manager["id"]:
        raise HTTPException(status_code=403, detail="This request is not on your team.")
    if request["status"] != "pending":
        raise HTTPException(status_code=409, detail="This request has already been decided.")
    status = "approved" if payload.decision == "approve" else "rejected"
    with connect() as connection:
        cursor = connection.execute(
            """
            UPDATE leave_requests SET status = ?, manager_comment = ?
            WHERE id = ? AND status = 'pending'
            """,
            (status, payload.comment.strip(), request_id),
        )
        if cursor.rowcount != 1:
            raise HTTPException(status_code=409, detail="This request has already been decided.")
        if status == "approved":
            connection.execute(
                "UPDATE leave_balances SET used_days = used_days + ? WHERE user_id = ?",
                (request["days"], request["user_id"]),
            )
    return {"id": request_id, "status": status, "manager_comment": payload.comment.strip()}


@app.get("/agent-logs/{request_id}")
def agent_logs(request_id: int, x_user_id: int | None = Header(default=None)):
    if x_user_id is None:
        raise HTTPException(status_code=403, detail="Select a user account.")
    viewer = get_user(x_user_id)
    request = get_request(request_id)
    if viewer["role"] == "employee" and request["user_id"] != viewer["id"]:
        raise HTTPException(status_code=403, detail="This request is not yours.")
    if viewer["role"] == "manager" and request["manager_id"] != viewer["id"]:
        raise HTTPException(status_code=403, detail="This request is not on your team.")
    with connect() as connection:
        rows = connection.execute(
            """
            SELECT tool_name, tool_result, created_at
            FROM agent_logs WHERE request_id = ? ORDER BY id
            """,
            (request_id,),
        ).fetchall()
    return [dict(row) for row in rows]
