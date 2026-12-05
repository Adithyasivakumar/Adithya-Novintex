import sqlite3
from datetime import date, time
from pathlib import Path
from typing import Literal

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


class AttendanceCorrectionInput(BaseModel):
    user_id: int
    correction_date: date
    requested_clock_in: time | None = None
    requested_clock_out: time | None = None
    reason: str = Field(min_length=1, max_length=300)


class AdminUserCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    role: Literal["employee", "manager"]
    team: str = Field(min_length=1, max_length=100)
    manager_id: int | None = None
    total_days: int | None = Field(default=None, ge=0, le=365)


class AdminUserUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    team: str = Field(min_length=1, max_length=100)
    manager_id: int | None
    total_days: int | None = Field(default=None, ge=0, le=365)


class AdminUserStatus(BaseModel):
    is_active: bool


def get_user(user_id: int):
    with connect() as connection:
        user = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if user is None:
        raise HTTPException(status_code=404, detail="User not found.")
    return user


def require_selected_user(selected_id: int, header_id: int | None):
    if header_id is None or selected_id != header_id:
        raise HTTPException(status_code=403, detail="Choose your own user account.")
    user = get_user(header_id)
    if not user["is_active"]:
        raise HTTPException(status_code=403, detail="This account is inactive.")
    return user


def require_admin(header_id: int | None):
    if header_id is None:
        raise HTTPException(status_code=403, detail="Admin access required.")
    admin = get_user(header_id)
    if admin["role"] != "admin" or not admin["is_active"]:
        raise HTTPException(status_code=403, detail="Admin access required.")
    return admin


def validate_employee_manager(
    connection: sqlite3.Connection, team: str, manager_id: int | None
) -> None:
    if manager_id is None:
        raise HTTPException(status_code=400, detail="Choose a manager for this employee.")
    manager = connection.execute(
        "SELECT role, team, is_active FROM users WHERE id = ?", (manager_id,)
    ).fetchone()
    if manager is None or manager["role"] != "manager" or not manager["is_active"]:
        raise HTTPException(status_code=400, detail="Choose an active manager.")
    if manager["team"] != team:
        raise HTTPException(
            status_code=400, detail="Employee and manager must belong to the same team."
        )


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


def add_activity(
    connection: sqlite3.Connection,
    actor_id: int,
    subject_user_id: int,
    team: str,
    event_type: str,
    summary: str,
) -> None:
    connection.execute(
        """
        INSERT INTO activity_logs
            (actor_id, subject_user_id, team, event_type, summary)
        VALUES (?, ?, ?, ?, ?)
        """,
        (actor_id, subject_user_id, team, event_type, summary),
    )


@app.get("/")
def home():
    return FileResponse(BASE_DIR / "static" / "employee.html")


@app.get("/manager")
def manager_page():
    return FileResponse(BASE_DIR / "static" / "manager.html")


@app.get("/admin")
def admin_page():
    return FileResponse(BASE_DIR / "static" / "admin.html")


@app.get("/users")
def users():
    with connect() as connection:
        rows = connection.execute(
            "SELECT id, name, role, team FROM users WHERE is_active = 1 ORDER BY id"
        ).fetchall()
    return [dict(row) for row in rows]


@app.get("/admin/users")
def admin_users(x_user_id: int | None = Header(default=None)):
    require_admin(x_user_id)
    with connect() as connection:
        rows = connection.execute(
            """
            SELECT u.id, u.name, u.role, u.team, u.manager_id, u.is_active,
                   m.name AS manager_name, b.total_days, b.used_days
            FROM users u
            LEFT JOIN users m ON m.id = u.manager_id
            LEFT JOIN leave_balances b ON b.user_id = u.id
            WHERE u.role IN ('employee', 'manager')
            ORDER BY u.role, u.name
            """
        ).fetchall()
    return [dict(row) for row in rows]


@app.post("/admin/users", status_code=201)
def create_user(
    payload: AdminUserCreate, x_user_id: int | None = Header(default=None)
):
    admin = require_admin(x_user_id)
    name, team = payload.name.strip(), payload.team.strip()
    if not name or not team:
        raise HTTPException(status_code=400, detail="Name and team are required.")
    if payload.role == "employee" and payload.total_days is None:
        raise HTTPException(
            status_code=400, detail="Set a leave balance for the new employee."
        )
    if payload.role == "manager" and payload.manager_id is not None:
        raise HTTPException(status_code=400, detail="A manager cannot report to another manager.")

    with connect() as connection:
        if payload.role == "employee":
            validate_employee_manager(connection, team, payload.manager_id)
        cursor = connection.execute(
            """
            INSERT INTO users (name, role, team, manager_id)
            VALUES (?, ?, ?, ?)
            """,
            (
                name,
                payload.role,
                team,
                payload.manager_id if payload.role == "employee" else None,
            ),
        )
        user_id = cursor.lastrowid
        if payload.role == "employee":
            connection.execute(
                "INSERT INTO leave_balances (user_id, total_days) VALUES (?, ?)",
                (user_id, payload.total_days),
            )
        add_activity(
            connection,
            admin["id"],
            user_id,
            team,
            "account_created",
            f"{admin['name']} created a {payload.role} account for {name}.",
        )
    return {"id": user_id, "name": name, "role": payload.role}


@app.put("/admin/users/{user_id}")
def update_user(
    user_id: int,
    payload: AdminUserUpdate,
    x_user_id: int | None = Header(default=None),
):
    admin = require_admin(x_user_id)
    name, team = payload.name.strip(), payload.team.strip()
    if not name or not team:
        raise HTTPException(status_code=400, detail="Name and team are required.")
    with connect() as connection:
        user = connection.execute(
            "SELECT * FROM users WHERE id = ? AND role IN ('employee', 'manager')",
            (user_id,),
        ).fetchone()
        if user is None:
            raise HTTPException(status_code=404, detail="Employee or manager not found.")
        if user["role"] == "employee":
            validate_employee_manager(connection, team, payload.manager_id)
            balance_row = connection.execute(
                "SELECT used_days FROM leave_balances WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            if balance_row is None:
                raise HTTPException(status_code=404, detail="Leave balance not found.")
            if payload.total_days is None:
                raise HTTPException(
                    status_code=400, detail="Set a leave balance for this employee."
                )
            if payload.total_days < balance_row["used_days"]:
                raise HTTPException(
                    status_code=400,
                    detail="Leave balance cannot be below days already used.",
                )
            connection.execute(
                "UPDATE leave_balances SET total_days = ? WHERE user_id = ?",
                (payload.total_days, user_id),
            )
        else:
            if payload.manager_id is not None or payload.total_days is not None:
                raise HTTPException(
                    status_code=400,
                    detail="Managers do not have a reporting manager or leave balance.",
                )
            if team != user["team"]:
                other_team_reports = connection.execute(
                    """
                    SELECT COUNT(*) FROM users
                    WHERE manager_id = ? AND team != ?
                    """,
                    (user_id, team),
                ).fetchone()[0]
                if other_team_reports:
                    raise HTTPException(
                        status_code=409,
                        detail="Reassign this manager's reports before changing their team.",
                    )

        connection.execute(
            """
            UPDATE users SET name = ?, team = ?, manager_id = ?
            WHERE id = ?
            """,
            (
                name,
                team,
                payload.manager_id if user["role"] == "employee" else None,
                user_id,
            ),
        )
        add_activity(
            connection,
            admin["id"],
            user_id,
            team,
            "account_updated",
            f"{admin['name']} updated {name}'s account.",
        )
    return {"id": user_id, "name": name, "role": user["role"]}


@app.patch("/admin/users/{user_id}/status")
def set_user_status(
    user_id: int,
    payload: AdminUserStatus,
    x_user_id: int | None = Header(default=None),
):
    admin = require_admin(x_user_id)
    with connect() as connection:
        user = connection.execute(
            "SELECT * FROM users WHERE id = ? AND role IN ('employee', 'manager')",
            (user_id,),
        ).fetchone()
        if user is None:
            raise HTTPException(status_code=404, detail="Employee or manager not found.")
        if not payload.is_active and user["role"] == "manager":
            reports = connection.execute(
                "SELECT COUNT(*) FROM users WHERE manager_id = ?", (user_id,)
            ).fetchone()[0]
            if reports:
                raise HTTPException(
                    status_code=409,
                    detail="Reassign this manager's employees before deactivating them.",
                )
        connection.execute(
            "UPDATE users SET is_active = ? WHERE id = ?",
            (int(payload.is_active), user_id),
        )
        event = "account_activated" if payload.is_active else "account_deactivated"
        verb = "activated" if payload.is_active else "deactivated"
        add_activity(
            connection,
            admin["id"],
            user_id,
            user["team"],
            event,
            f"{admin['name']} {verb} {user['name']}'s account.",
        )
    return {"id": user_id, "is_active": payload.is_active}


@app.delete("/admin/users/{user_id}")
def delete_user(
    user_id: int, x_user_id: int | None = Header(default=None)
):
    admin = require_admin(x_user_id)
    with connect() as connection:
        user = connection.execute(
            "SELECT * FROM users WHERE id = ? AND role IN ('employee', 'manager')",
            (user_id,),
        ).fetchone()
        if user is None:
            raise HTTPException(status_code=404, detail="Employee or manager not found.")
        if user["role"] == "manager":
            reports = connection.execute(
                "SELECT COUNT(*) FROM users WHERE manager_id = ?", (user_id,)
            ).fetchone()[0]
            if reports:
                raise HTTPException(
                    status_code=409,
                    detail="Reassign this manager's employees before deleting them.",
                )
        history = connection.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM leave_requests WHERE user_id = ?) +
                (SELECT COUNT(*) FROM attendance_records WHERE user_id = ?) +
                (SELECT COUNT(*) FROM attendance_corrections WHERE user_id = ?) +
                (SELECT COUNT(*) FROM activity_logs
                 WHERE (actor_id = ? OR subject_user_id = ?)
                   AND event_type NOT IN (
                       'account_created', 'account_updated',
                       'account_activated', 'account_deactivated'
                   ))
            """,
            (user_id, user_id, user_id, user_id, user_id),
        ).fetchone()[0]
        if history:
            raise HTTPException(
                status_code=409,
                detail="This account has history. Deactivate it to preserve its records.",
            )
        connection.execute(
            "DELETE FROM activity_logs WHERE actor_id = ? OR subject_user_id = ?",
            (user_id, user_id),
        )
        connection.execute("DELETE FROM leave_balances WHERE user_id = ?", (user_id,))
        connection.execute("DELETE FROM users WHERE id = ?", (user_id,))
        add_activity(
            connection,
            admin["id"],
            admin["id"],
            user["team"],
            "account_deleted",
            f"{admin['name']} permanently deleted {user['name']}'s account.",
        )
    return {"id": user_id, "deleted": True}


@app.get("/dashboard")
def dashboard(user_id: int, x_user_id: int | None = Header(default=None)):
    viewer = require_selected_user(user_id, x_user_id)
    with connect() as connection:
        if viewer["role"] == "employee":
            balance_row = connection.execute(
                """
                SELECT total_days - used_days AS remaining_days
                FROM leave_balances WHERE user_id = ?
                """,
                (user_id,),
            ).fetchone()
            if balance_row is None:
                raise HTTPException(status_code=404, detail="Leave balance not found.")
            leave_pending = connection.execute(
                "SELECT COUNT(*) FROM leave_requests WHERE user_id = ? AND status = 'pending'",
                (user_id,),
            ).fetchone()[0]
            corrections_pending = connection.execute(
                """
                SELECT COUNT(*) FROM attendance_corrections
                WHERE user_id = ? AND status = 'pending'
                """,
                (user_id,),
            ).fetchone()[0]
            return {
                "role": "employee",
                "remaining_days": balance_row["remaining_days"],
                "pending_leave_requests": leave_pending,
                "pending_attendance_corrections": corrections_pending,
            }

        if viewer["role"] == "admin":
            leave_pending = connection.execute(
                "SELECT COUNT(*) FROM leave_requests WHERE status = 'pending'"
            ).fetchone()[0]
            corrections_pending = connection.execute(
                """
                SELECT COUNT(*) FROM attendance_corrections
                WHERE status = 'pending'
                """
            ).fetchone()[0]
            active_accounts = connection.execute(
                """
                SELECT COUNT(*) FROM users
                WHERE is_active = 1 AND role IN ('employee', 'manager')
                """
            ).fetchone()[0]
            off_today = connection.execute(
                """
                SELECT COUNT(DISTINCT r.user_id) FROM leave_requests r
                WHERE r.status = 'approved'
                  AND r.start_date <= ? AND r.end_date >= ?
                """,
                (date.today().isoformat(), date.today().isoformat()),
            ).fetchone()[0]
            return {
                "role": "admin",
                "pending_leave_requests": leave_pending,
                "pending_attendance_corrections": corrections_pending,
                "active_accounts": active_accounts,
                "team_members_off_today": off_today,
            }

        leave_pending = connection.execute(
            """
            SELECT COUNT(*) FROM leave_requests r
            JOIN users u ON u.id = r.user_id
            WHERE u.manager_id = ? AND r.status = 'pending'
            """,
            (user_id,),
        ).fetchone()[0]
        corrections_pending = connection.execute(
            """
            SELECT COUNT(*) FROM attendance_corrections c
            JOIN users u ON u.id = c.user_id
            WHERE u.manager_id = ? AND c.status = 'pending'
            """,
            (user_id,),
        ).fetchone()[0]
        team_members = connection.execute(
            "SELECT COUNT(*) FROM users WHERE manager_id = ? AND is_active = 1",
            (user_id,),
        ).fetchone()[0]
        off_today = connection.execute(
            """
            SELECT COUNT(DISTINCT r.user_id) FROM leave_requests r
            JOIN users u ON u.id = r.user_id
            WHERE u.team = ? AND r.status = 'approved'
              AND r.start_date <= ? AND r.end_date >= ?
            """,
            (viewer["team"], date.today().isoformat(), date.today().isoformat()),
        ).fetchone()[0]
    return {
        "role": "manager",
        "pending_leave_requests": leave_pending,
        "pending_attendance_corrections": corrections_pending,
        "team_members": team_members,
        "team_members_off_today": off_today,
    }


@app.get("/team/calendar")
def team_calendar(user_id: int, x_user_id: int | None = Header(default=None)):
    viewer = require_selected_user(user_id, x_user_id)
    today = date.today().isoformat()
    with connect() as connection:
        if viewer["role"] == "admin":
            rows = connection.execute(
                """
                SELECT u.name, u.team, r.start_date, r.end_date, r.days
                FROM leave_requests r JOIN users u ON u.id = r.user_id
                WHERE r.status = 'approved' AND r.end_date >= ?
                ORDER BY r.start_date, u.team, u.name LIMIT 40
                """,
                (today,),
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT u.name, u.team, r.start_date, r.end_date, r.days
                FROM leave_requests r JOIN users u ON u.id = r.user_id
                WHERE u.team = ? AND r.status = 'approved' AND r.end_date >= ?
                ORDER BY r.start_date, u.name LIMIT 20
                """,
                (viewer["team"], today),
            ).fetchall()
    return [dict(row) for row in rows]


@app.get("/activity")
def recent_activity(user_id: int, x_user_id: int | None = Header(default=None)):
    viewer = require_selected_user(user_id, x_user_id)
    if viewer["role"] == "admin":
        where_clause, filter_value = "", ()
    elif viewer["role"] == "employee":
        where_clause, filter_value = "WHERE a.subject_user_id = ?", (user_id,)
    else:
        where_clause, filter_value = "WHERE a.team = ?", (viewer["team"],)
    with connect() as connection:
        rows = connection.execute(
            f"""
            SELECT a.event_type, a.summary, a.created_at, actor.name AS actor_name
            FROM activity_logs a
            JOIN users actor ON actor.id = a.actor_id
            {where_clause}
            ORDER BY a.id DESC LIMIT 20
            """,
            filter_value,
        ).fetchall()
    return [dict(row) for row in rows]


@app.get("/attendance-record")
def attendance_record(
    user_id: int,
    work_date: date,
    x_user_id: int | None = Header(default=None),
):
    employee = require_selected_user(user_id, x_user_id)
    if employee["role"] != "employee":
        raise HTTPException(status_code=403, detail="This page is for employees.")
    with connect() as connection:
        row = connection.execute(
            """
            SELECT clock_in, clock_out FROM attendance_records
            WHERE user_id = ? AND work_date = ?
            """,
            (user_id, work_date.isoformat()),
        ).fetchone()
    return {
        "recorded_clock_in": row["clock_in"] if row else None,
        "recorded_clock_out": row["clock_out"] if row else None,
    }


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
        add_activity(
            connection,
            payload.user_id,
            payload.user_id,
            user["team"],
            "leave_submitted",
            f"{user['name']} submitted a leave request.",
        )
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


@app.post("/attendance-corrections", status_code=201)
def create_attendance_correction(
    payload: AttendanceCorrectionInput,
    x_user_id: int | None = Header(default=None),
):
    employee = require_selected_user(payload.user_id, x_user_id)
    if employee["role"] != "employee":
        raise HTTPException(
            status_code=403, detail="Only employees can request corrections."
        )
    if payload.correction_date > date.today():
        raise HTTPException(
            status_code=400, detail="Correction date cannot be in the future."
        )
    if not payload.reason.strip():
        raise HTTPException(status_code=400, detail="Please add a short reason.")
    def format_time(value: time | None) -> str | None:
        return value.strftime("%H:%M") if value else None

    requested_times = (
        format_time(payload.requested_clock_in),
        format_time(payload.requested_clock_out),
    )
    if not any(requested_times):
        raise HTTPException(
            status_code=400, detail="Enter at least one corrected attendance time."
        )

    with connect() as connection:
        recorded = connection.execute(
            """
            SELECT clock_in, clock_out FROM attendance_records
            WHERE user_id = ? AND work_date = ?
            """,
            (payload.user_id, payload.correction_date.isoformat()),
        ).fetchone()
        recorded_times = (
            (recorded["clock_in"], recorded["clock_out"])
            if recorded
            else (None, None)
        )
        if not any(
            requested is not None and requested != previous
            for requested, previous in zip(requested_times, recorded_times)
        ):
            raise HTTPException(
                status_code=400,
                detail="The requested times must change the attendance record.",
            )
        cursor = connection.execute(
            """
            INSERT INTO attendance_corrections
                (user_id, correction_date, recorded_clock_in, recorded_clock_out,
                 requested_clock_in, requested_clock_out, reason, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'pending')
            """,
            (
                payload.user_id,
                payload.correction_date.isoformat(),
                recorded_times[0],
                recorded_times[1],
                requested_times[0],
                requested_times[1],
                payload.reason.strip(),
            ),
        )
        correction_id = cursor.lastrowid
        add_activity(
            connection,
            employee["id"],
            employee["id"],
            employee["team"],
            "attendance_correction_submitted",
            f"{employee['name']} submitted an attendance correction.",
        )
    return {"id": correction_id, "status": "pending"}


@app.get("/attendance-corrections")
def employee_corrections(
    user_id: int, x_user_id: int | None = Header(default=None)
):
    employee = require_selected_user(user_id, x_user_id)
    if employee["role"] != "employee":
        raise HTTPException(status_code=403, detail="This page is for employees.")
    with connect() as connection:
        rows = connection.execute(
            """
            SELECT id, correction_date, recorded_clock_in, recorded_clock_out,
                   requested_clock_in, requested_clock_out, reason, status,
                   manager_comment, created_at
            FROM attendance_corrections WHERE user_id = ?
            ORDER BY created_at DESC
            """,
            (user_id,),
        ).fetchall()
    return [dict(row) for row in rows]


@app.get("/manager/attendance-corrections")
def manager_corrections(
    manager_id: int, x_user_id: int | None = Header(default=None)
):
    manager = require_selected_user(manager_id, x_user_id)
    if manager["role"] not in {"manager", "admin"}:
        raise HTTPException(status_code=403, detail="Manager access required.")
    team_filter = "AND u.manager_id = ?" if manager["role"] == "manager" else ""
    parameters = (manager_id,) if manager["role"] == "manager" else ()
    with connect() as connection:
        rows = connection.execute(
            f"""
            SELECT c.*, u.name AS employee_name
            FROM attendance_corrections c
            JOIN users u ON u.id = c.user_id
            WHERE c.status = 'pending' {team_filter}
            ORDER BY c.created_at
            """,
            parameters,
        ).fetchall()
    return [dict(row) for row in rows]


@app.post("/attendance-corrections/{correction_id}/decision")
def decide_attendance_correction(
    correction_id: int,
    payload: DecisionInput,
    x_user_id: int | None = Header(default=None),
):
    manager = require_selected_user(payload.manager_id, x_user_id)
    if manager["role"] not in {"manager", "admin"}:
        raise HTTPException(status_code=403, detail="Manager access required.")
    if payload.decision not in {"approve", "reject"}:
        raise HTTPException(status_code=400, detail="Decision must be approve or reject.")
    if not payload.comment.strip():
        raise HTTPException(status_code=400, detail="Please add a short decision reason.")
    with connect() as connection:
        correction = connection.execute(
            """
            SELECT c.*, u.name, u.manager_id, u.team
            FROM attendance_corrections c JOIN users u ON u.id = c.user_id
            WHERE c.id = ?
            """,
            (correction_id,),
        ).fetchone()
        if correction is None:
            raise HTTPException(status_code=404, detail="Attendance correction not found.")
        if manager["role"] == "manager" and correction["manager_id"] != manager["id"]:
            raise HTTPException(
                status_code=403, detail="This correction is not on your team."
            )
        status = "approved" if payload.decision == "approve" else "rejected"
        record = None
        if status == "approved":
            record = connection.execute(
                """
                SELECT id, clock_in, clock_out FROM attendance_records
                WHERE user_id = ? AND work_date = ?
                """,
                (correction["user_id"], correction["correction_date"]),
            ).fetchone()
            current_times = (
                (record["clock_in"], record["clock_out"])
                if record
                else (None, None)
            )
            requested_snapshot = (
                correction["recorded_clock_in"],
                correction["recorded_clock_out"],
            )
            if current_times != requested_snapshot:
                raise HTTPException(
                    status_code=409,
                    detail="Attendance changed since this correction was submitted.",
                )
        cursor = connection.execute(
            """
            UPDATE attendance_corrections SET status = ?, manager_comment = ?
            WHERE id = ? AND status = 'pending'
            """,
            (status, payload.comment.strip(), correction_id),
        )
        if cursor.rowcount != 1:
            raise HTTPException(
                status_code=409, detail="This correction has already been decided."
            )
        if status == "approved":
            requested_in = correction["requested_clock_in"]
            requested_out = correction["requested_clock_out"]
            if record is None:
                connection.execute(
                    """
                    INSERT INTO attendance_records
                        (user_id, work_date, clock_in, clock_out)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        correction["user_id"],
                        correction["correction_date"],
                        requested_in,
                        requested_out,
                    ),
                )
            else:
                connection.execute(
                    """
                    UPDATE attendance_records
                    SET clock_in = COALESCE(?, clock_in),
                        clock_out = COALESCE(?, clock_out)
                    WHERE id = ?
                    """,
                    (requested_in, requested_out, record["id"]),
                )
        add_activity(
            connection,
            manager["id"],
            correction["user_id"],
            correction["team"],
            f"attendance_correction_{status}",
            f"{manager['name']} {status} {correction['name']}'s attendance correction.",
        )
    return {
        "id": correction_id,
        "status": status,
        "manager_comment": payload.comment.strip(),
    }


@app.get("/manager/requests")
def manager_requests(
    manager_id: int, x_user_id: int | None = Header(default=None)
):
    manager = require_selected_user(manager_id, x_user_id)
    if manager["role"] not in {"manager", "admin"}:
        raise HTTPException(status_code=403, detail="Manager access required.")
    manager_filter = "AND u.manager_id = ?" if manager["role"] == "manager" else ""
    parameters = (manager_id,) if manager["role"] == "manager" else ()
    with connect() as connection:
        rows = connection.execute(
            f"""
            SELECT r.*, u.name AS employee_name,
                   u.team, u.manager_id,
                   b.total_days - b.used_days AS remaining_days
            FROM leave_requests r
            JOIN users u ON u.id = r.user_id
            JOIN leave_balances b ON b.user_id = u.id
            WHERE r.status = 'pending' {manager_filter}
            ORDER BY r.created_at
            """,
            parameters,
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
                (item["team"], item["end_date"], item["start_date"]),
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
    if manager["role"] not in {"manager", "admin"}:
        raise HTTPException(status_code=403, detail="Manager access required.")
    if payload.decision not in {"approve", "reject"}:
        raise HTTPException(status_code=400, detail="Decision must be approve or reject.")
    if not payload.comment.strip():
        raise HTTPException(status_code=400, detail="Please add a short decision reason.")
    request = get_request(request_id)
    if manager["role"] == "manager" and request["manager_id"] != manager["id"]:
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
        add_activity(
            connection,
            manager["id"],
            request["user_id"],
            request["team"],
            f"leave_{status}",
            f"{manager['name']} {status} {request['name']}'s leave request.",
        )
    return {"id": request_id, "status": status, "manager_comment": payload.comment.strip()}


@app.get("/agent-logs/{request_id}")
def agent_logs(request_id: int, x_user_id: int | None = Header(default=None)):
    if x_user_id is None:
        raise HTTPException(status_code=403, detail="Select a user account.")
    viewer = get_user(x_user_id)
    if not viewer["is_active"]:
        raise HTTPException(status_code=403, detail="This account is inactive.")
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
