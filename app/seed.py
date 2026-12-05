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
    (7, "Alex Morgan", "admin", "All teams", None, None),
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
            ON CONFLICT(user_id) DO NOTHING
            """,
            [(person[0], person[5]) for person in PEOPLE if person[5] is not None],
        )

        attendance_date = date.today() - timedelta(days=1)
        while attendance_date.weekday() >= 5:
            attendance_date -= timedelta(days=1)
        connection.executemany(
            """
            INSERT OR IGNORE INTO attendance_records
                (user_id, work_date, clock_in, clock_out)
            VALUES (?, ?, '09:00', '17:00')
            """,
            [
                (person[0], attendance_date.isoformat())
                for person in PEOPLE
                if person[5] is not None
            ],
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
        if connection.execute(
            "SELECT COUNT(*) FROM attendance_corrections"
        ).fetchone()[0] == 0:
            cursor = connection.execute(
                """
                INSERT INTO attendance_corrections
                    (user_id, correction_date, recorded_clock_in,
                     recorded_clock_out, requested_clock_in, requested_clock_out,
                     reason, status)
                VALUES (4, ?, '09:00', '17:00', '08:30', NULL,
                        'My clock-in was recorded late.', 'pending')
                """,
                (attendance_date.isoformat(),),
            )
            correction_id = cursor.lastrowid
        else:
            correction_id = None

        if connection.execute("SELECT COUNT(*) FROM activity_logs").fetchone()[0] == 0:
            approved = connection.execute(
                """
                SELECT r.user_id, u.name, u.team, u.manager_id
                FROM leave_requests r JOIN users u ON u.id = r.user_id
                WHERE r.status = 'approved'
                """
            ).fetchall()
            connection.executemany(
                """
                INSERT INTO activity_logs
                    (actor_id, subject_user_id, team, event_type, summary)
                VALUES (?, ?, ?, 'leave_approved', ?)
                """,
                [
                    (
                        row["manager_id"],
                        row["user_id"],
                        row["team"],
                        f"{row['name']}'s leave request was approved.",
                    )
                    for row in approved
                ],
            )
            if correction_id:
                connection.execute(
                    """
                    INSERT INTO activity_logs
                        (actor_id, subject_user_id, team, event_type, summary)
                    VALUES (4, 4, ?, 'attendance_correction_submitted',
                            'Sam Rivera submitted an attendance correction.')
                    """,
                    (TEAM,),
                )
    print("Demo data is ready.")


def next_weekday(day: date) -> date:
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


if __name__ == "__main__":
    main()
