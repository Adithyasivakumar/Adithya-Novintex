import sqlite3
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app import database, seed
from app.main import app


class UserMigrationTests(unittest.TestCase):
    def test_migration_preserves_existing_user_references(self) -> None:
        original_path = database.DATABASE_PATH
        with tempfile.TemporaryDirectory() as directory:
            database.DATABASE_PATH = Path(directory) / "legacy.db"
            connection = sqlite3.connect(database.DATABASE_PATH)
            connection.executescript(
                """
                PRAGMA foreign_keys = ON;
                CREATE TABLE users (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    role TEXT NOT NULL CHECK (role IN ('employee', 'manager')),
                    team TEXT NOT NULL,
                    manager_id INTEGER REFERENCES users(id)
                );
                CREATE TABLE leave_balances (
                    user_id INTEGER PRIMARY KEY REFERENCES users(id),
                    total_days INTEGER NOT NULL,
                    used_days INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE leave_requests (
                    id INTEGER PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id),
                    start_date TEXT NOT NULL,
                    end_date TEXT NOT NULL,
                    days INTEGER NOT NULL,
                    reason TEXT NOT NULL,
                    status TEXT NOT NULL
                );
                CREATE TABLE agent_logs (
                    id INTEGER PRIMARY KEY,
                    request_id INTEGER NOT NULL REFERENCES leave_requests(id),
                    tool_name TEXT NOT NULL,
                    tool_result TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                INSERT INTO users VALUES (1, 'Manager', 'manager', 'Team', NULL);
                INSERT INTO users VALUES (2, 'Employee', 'employee', 'Team', 1);
                INSERT INTO leave_balances VALUES (2, 15, 2);
                INSERT INTO leave_requests VALUES
                    (1, 2, '2030-01-01', '2030-01-01', 1, 'Trip', 'approved');
                INSERT INTO agent_logs (request_id, tool_name, tool_result)
                    VALUES (1, 'get_leave_balance', '{}');
                """
            )
            connection.close()

            try:
                database.init_db()
                with database.connect() as migrated:
                    employee = migrated.execute(
                        "SELECT role, manager_id FROM users WHERE id = 2"
                    ).fetchone()
                    self.assertEqual(
                        (employee["role"], employee["manager_id"]), ("employee", 1)
                    )
                    self.assertEqual(
                        migrated.execute(
                            "SELECT used_days FROM leave_balances WHERE user_id = 2"
                        ).fetchone()["used_days"],
                        2,
                    )
                    self.assertEqual(
                        migrated.execute(
                            "SELECT tool_name FROM agent_logs WHERE request_id = 1"
                        ).fetchone()["tool_name"],
                        "get_leave_balance",
                    )
                    migrated.execute(
                        "INSERT INTO users (name, role, team) VALUES ('Admin', 'admin', 'All teams')"
                    )
                    self.assertEqual(
                        migrated.execute("PRAGMA foreign_key_check").fetchall(), []
                    )
            finally:
                database.DATABASE_PATH = original_path


class AdminWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.original_database_path = database.DATABASE_PATH
        self.temp_dir = tempfile.TemporaryDirectory()
        database.DATABASE_PATH = Path(self.temp_dir.name) / "test.db"
        seed.main()
        self.client = TestClient(app)
        self.client.__enter__()
        self.admin_headers = {"X-User-Id": "7"}

    def tearDown(self) -> None:
        self.client.__exit__(None, None, None)
        database.DATABASE_PATH = self.original_database_path
        self.temp_dir.cleanup()

    def test_admin_can_manage_employee_and_manager_accounts(self) -> None:
        protected = self.client.delete(
            "/admin/users/2", headers=self.admin_headers
        )
        self.assertEqual(protected.status_code, 409)

        manager = self.client.post(
            "/admin/users",
            headers=self.admin_headers,
            json={"name": "Riley Hart", "role": "manager", "team": "Design"},
        )
        self.assertEqual(manager.status_code, 201, manager.text)
        manager_id = manager.json()["id"]
        employee = self.client.post(
            "/admin/users",
            headers=self.admin_headers,
            json={
                "name": "Jamie Park",
                "role": "employee",
                "team": "Design",
                "manager_id": manager_id,
                "total_days": 12,
            },
        )
        self.assertEqual(employee.status_code, 201, employee.text)
        employee_id = employee.json()["id"]

        updated = self.client.put(
            f"/admin/users/{employee_id}",
            headers=self.admin_headers,
            json={
                "name": "Jamie Park",
                "team": "Design",
                "manager_id": manager_id,
                "total_days": 16,
            },
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        managed_users = self.client.get(
            "/admin/users", headers=self.admin_headers
        ).json()
        saved = next(user for user in managed_users if user["id"] == employee_id)
        self.assertEqual(saved["total_days"], 16)

        inactive = self.client.patch(
            f"/admin/users/{employee_id}/status",
            headers=self.admin_headers,
            json={"is_active": False},
        )
        self.assertEqual(inactive.status_code, 200, inactive.text)
        public_users = self.client.get("/users").json()
        self.assertNotIn(employee_id, [user["id"] for user in public_users])
        blocked = self.client.get(
            f"/balance/{employee_id}", headers={"X-User-Id": str(employee_id)}
        )
        self.assertEqual(blocked.status_code, 403)

        reactivated = self.client.patch(
            f"/admin/users/{employee_id}/status",
            headers=self.admin_headers,
            json={"is_active": True},
        )
        self.assertEqual(reactivated.status_code, 200, reactivated.text)
        self.assertEqual(
            self.client.delete(
                f"/admin/users/{employee_id}", headers=self.admin_headers
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.delete(
                f"/admin/users/{manager_id}", headers=self.admin_headers
            ).status_code,
            200,
        )

    def test_admin_sees_and_decides_requests_across_teams(self) -> None:
        manager = self.client.post(
            "/admin/users",
            headers=self.admin_headers,
            json={"name": "Devon Reed", "role": "manager", "team": "Design"},
        )
        manager_id = manager.json()["id"]
        employee = self.client.post(
            "/admin/users",
            headers=self.admin_headers,
            json={
                "name": "Jamie Park",
                "role": "employee",
                "team": "Design",
                "manager_id": manager_id,
                "total_days": 12,
            },
        )
        employee_id = employee.json()["id"]
        with database.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO leave_requests
                    (user_id, start_date, end_date, days, reason, status,
                     ai_recommendation, ai_explanation)
                VALUES (?, '2030-01-01', '2030-01-01', 1, 'Personal day',
                        'pending', 'approve', 'No conflicts found.')
                """,
                (employee_id,),
            )
            request_id = cursor.lastrowid

        corrections = self.client.get(
            "/manager/attendance-corrections?manager_id=7",
            headers=self.admin_headers,
        )
        self.assertEqual(corrections.status_code, 200, corrections.text)
        correction_id = corrections.json()[0]["id"]
        correction_decision = self.client.post(
            f"/attendance-corrections/{correction_id}/decision",
            headers=self.admin_headers,
            json={
                "manager_id": 7,
                "decision": "approve",
                "comment": "Admin verified the attendance.",
            },
        )
        self.assertEqual(correction_decision.status_code, 200, correction_decision.text)

        own_team = self.client.get(
            "/manager/requests?manager_id=1", headers={"X-User-Id": "1"}
        )
        self.assertEqual(own_team.status_code, 200, own_team.text)
        self.assertNotIn(request_id, [item["id"] for item in own_team.json()])
        organization = self.client.get(
            "/manager/requests?manager_id=7", headers=self.admin_headers
        )
        self.assertEqual(organization.status_code, 200, organization.text)
        self.assertIn(request_id, [item["id"] for item in organization.json()])

        decision = self.client.post(
            f"/leave-requests/{request_id}/decision",
            headers=self.admin_headers,
            json={"manager_id": 7, "decision": "approve", "comment": "Coverage confirmed."},
        )
        self.assertEqual(decision.status_code, 200, decision.text)
        with database.connect() as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT used_days FROM leave_balances WHERE user_id = ?",
                    (employee_id,),
                ).fetchone()["used_days"],
                1,
            )

    def test_admin_page_and_admin_endpoints_require_admin_role(self) -> None:
        self.assertEqual(self.client.get("/admin").status_code, 200)
        forbidden = self.client.get(
            "/admin/users", headers={"X-User-Id": "1"}
        )
        self.assertEqual(forbidden.status_code, 403)
        forbidden = self.client.post(
            "/admin/users",
            headers={"X-User-Id": "1"},
            json={"name": "Nope", "role": "manager", "team": "Design"},
        )
        self.assertEqual(forbidden.status_code, 403)

    def test_seed_does_not_overwrite_admin_adjusted_balance(self) -> None:
        with database.connect() as connection:
            connection.execute(
                "UPDATE leave_balances SET total_days = 8 WHERE user_id = 2"
            )
        seed.main()
        with database.connect() as connection:
            balance = connection.execute(
                "SELECT total_days FROM leave_balances WHERE user_id = 2"
            ).fetchone()["total_days"]
        self.assertEqual(balance, 8)


if __name__ == "__main__":
    unittest.main()
