import sqlite3
from pathlib import Path

DATABASE_PATH = Path(__file__).resolve().parent.parent / "attendance.db"


def connect() -> sqlite3.Connection:
    """Open a database connection with foreign keys enabled."""
    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def migrate_users(connection: sqlite3.Connection) -> None:
    """Rebuild the users table to allow the admin role on existing databases."""
    table = connection.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'users'"
    ).fetchone()
    if table is None:
        return
    columns = {
        row["name"]
        for row in connection.execute("PRAGMA table_info(users)").fetchall()
    }
    if "admin" in table["sql"] and "is_active" in columns:
        return

    connection.execute("PRAGMA foreign_keys = OFF")
    try:
        connection.execute("BEGIN")
        connection.execute("DROP TABLE IF EXISTS users_new")
        connection.execute(
            """
            CREATE TABLE users_new (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                role TEXT NOT NULL CHECK (
                    role IN ('employee', 'manager', 'admin')
                ),
                team TEXT NOT NULL,
                manager_id INTEGER REFERENCES users(id),
                is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))
            )
            """
        )
        active_value = "is_active" if "is_active" in columns else "1"
        connection.execute(
            f"""
            INSERT INTO users_new (id, name, role, team, manager_id, is_active)
            SELECT id, name, role, team, manager_id, {active_value} FROM users
            """
        )
        connection.execute("DROP TABLE users")
        connection.execute("ALTER TABLE users_new RENAME TO users")
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.execute("PRAGMA foreign_keys = ON")


def init_db() -> None:
    """Create the application tables when they do not exist."""
    with connect() as connection:
        migrate_users(connection)
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                role TEXT NOT NULL CHECK (
                    role IN ('employee', 'manager', 'admin')
                ),
                team TEXT NOT NULL,
                manager_id INTEGER REFERENCES users(id),
                is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))
            );
            CREATE TABLE IF NOT EXISTS leave_balances (
                user_id INTEGER PRIMARY KEY REFERENCES users(id),
                total_days INTEGER NOT NULL,
                used_days INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS leave_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id),
                start_date TEXT NOT NULL,
                end_date TEXT NOT NULL,
                days INTEGER NOT NULL,
                reason TEXT NOT NULL,
                status TEXT NOT NULL CHECK (
                    status IN ('pending', 'approved', 'rejected')
                ),
                ai_recommendation TEXT,
                ai_explanation TEXT,
                manager_comment TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS agent_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                request_id INTEGER NOT NULL REFERENCES leave_requests(id),
                tool_name TEXT NOT NULL,
                tool_result TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS attendance_corrections (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id),
                correction_date TEXT NOT NULL,
                recorded_clock_in TEXT,
                recorded_clock_out TEXT,
                requested_clock_in TEXT,
                requested_clock_out TEXT,
                reason TEXT NOT NULL,
                status TEXT NOT NULL CHECK (
                    status IN ('pending', 'approved', 'rejected')
                ),
                manager_comment TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS attendance_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id),
                work_date TEXT NOT NULL,
                clock_in TEXT,
                clock_out TEXT,
                UNIQUE (user_id, work_date)
            );
            CREATE TABLE IF NOT EXISTS activity_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                actor_id INTEGER NOT NULL REFERENCES users(id),
                subject_user_id INTEGER NOT NULL REFERENCES users(id),
                team TEXT NOT NULL,
                event_type TEXT NOT NULL,
                summary TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
