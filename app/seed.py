from datetime import date, timedelta

from app.database import connect, init_db

TEAM = "Product"
PEOPLE = [
    (1, "Morgan Lee", "manager", TEAM, None, None),
    (2, "Avery Chen", "employee", TEAM, 1, 15),
    (3, "Jordan Patel", "employee", TEAM, 1, 12),
    (4, "Sam Rivera", "employee", TEAM, 1, 2),
    (5, "Taylor Kim", "employee", TEAM, 1, 18),
    (6, "Casey Brooks", "employee", TEAM, 1, 10),
]


def main() -> None:
    """Insert a small, repeatable demo team and approved calendar entries."""
    init_db()
    with connect() as connection:
        connection.executemany(
            """
            INSERT OR IGNORE INTO users (id, name, role, team, manager_id)
            VALUES (?, ?, ?, ?, ?)
            """,
            [person[:5] for person in PEOPLE],
        )
        connection.executemany(
            """
            INSERT INTO leave_balances (user_id, total_days, used_days)
            VALUES (?, ?, 0)
            ON CONFLICT(user_id) DO UPDATE SET total_days = excluded.total_days
            """,
            [(person[0], person[5]) for person in PEOPLE if person[5] is not None],
        )

        if connection.execute("SELECT COUNT(*) FROM leave_requests").fetchone()[0] == 0:
            first_day = next_weekday(date.today() + timedelta(days=10))
            second_day = first_day + timedelta(days=1)
            connection.executemany(
                """
                INSERT INTO leave_requests
                    (user_id, start_date, end_date, days, reason, status)
                VALUES (?, ?, ?, ?, ?, 'approved')
                """,
                [
                    (2, first_day.isoformat(), second_day.isoformat(), 2, "Family trip"),
                    (3, first_day.isoformat(), first_day.isoformat(), 1, "Appointment"),
                ],
            )
    print("Demo data is ready.")


def next_weekday(day: date) -> date:
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


if __name__ == "__main__":
    main()
