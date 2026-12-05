import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from app import database, seed
from app.main import app


class AttendanceWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.original_database_path = database.DATABASE_PATH
        self.temp_dir = tempfile.TemporaryDirectory()
        database.DATABASE_PATH = Path(self.temp_dir.name) / "test.db"
        seed.main()
        with database.connect() as connection:
            row = connection.execute(
                "SELECT work_date FROM attendance_records WHERE user_id = 2"
            ).fetchone()
        self.attendance_date = row["work_date"]
        self.client = TestClient(app)
        self.client.__enter__()

    def tearDown(self) -> None:
        self.client.__exit__(None, None, None)
        database.DATABASE_PATH = self.original_database_path
        self.temp_dir.cleanup()

    def test_manager_can_decide_correction_and_employee_sees_activity(self) -> None:
        correction = self.client.post(
            "/attendance-corrections",
            headers={"X-User-Id": "2"},
            json={
                "user_id": 2,
                "correction_date": self.attendance_date,
                "requested_clock_in": "08:30",
                "reason": "The clock-in was recorded late.",
            },
        )
        self.assertEqual(correction.status_code, 201, correction.text)
        correction_id = correction.json()["id"]

        pending = self.client.get(
            "/manager/attendance-corrections?manager_id=1",
            headers={"X-User-Id": "1"},
        )
        self.assertIn(correction_id, [item["id"] for item in pending.json()])

        decision = self.client.post(
            f"/attendance-corrections/{correction_id}/decision",
            headers={"X-User-Id": "1"},
            json={
                "manager_id": 1,
                "decision": "approve",
                "comment": "Timesheet checked.",
            },
        )
        self.assertEqual(decision.status_code, 200, decision.text)

        own_requests = self.client.get(
            "/attendance-corrections?user_id=2",
            headers={"X-User-Id": "2"},
        )
        saved = next(item for item in own_requests.json() if item["id"] == correction_id)
        self.assertEqual(saved["status"], "approved")
        self.assertEqual(saved["manager_comment"], "Timesheet checked.")
        record = self.client.get(
            f"/attendance-record?user_id=2&work_date={self.attendance_date}",
            headers={"X-User-Id": "2"},
        )
        self.assertEqual(record.json()["recorded_clock_in"], "08:30")
        self.assertEqual(record.json()["recorded_clock_out"], "17:00")

        activity = self.client.get("/activity?user_id=2", headers={"X-User-Id": "2"})
        self.assertIn(
            "attendance_correction_approved",
            [item["event_type"] for item in activity.json()],
        )
        dashboard = self.client.get(
            "/dashboard?user_id=1", headers={"X-User-Id": "1"}
        )
        self.assertEqual(dashboard.json()["pending_attendance_corrections"], 1)

        rejected = self.client.post(
            "/attendance-corrections",
            headers={"X-User-Id": "2"},
            json={
                "user_id": 2,
                "correction_date": self.attendance_date,
                "requested_clock_out": "18:00",
                "reason": "Second correction for testing.",
            },
        )
        self.assertEqual(rejected.status_code, 201, rejected.text)
        reject_response = self.client.post(
            f"/attendance-corrections/{rejected.json()['id']}/decision",
            headers={"X-User-Id": "1"},
            json={
                "manager_id": 1,
                "decision": "reject",
                "comment": "No matching record.",
            },
        )
        self.assertEqual(reject_response.status_code, 200, reject_response.text)
        unchanged = self.client.get(
            f"/attendance-record?user_id=2&work_date={self.attendance_date}",
            headers={"X-User-Id": "2"},
        )
        self.assertEqual(unchanged.json()["recorded_clock_out"], "17:00")

    def test_employee_cannot_read_another_employees_corrections(self) -> None:
        response = self.client.get(
            "/attendance-corrections?user_id=3",
            headers={"X-User-Id": "2"},
        )
        self.assertEqual(response.status_code, 403)

    def test_correction_requires_a_changed_time(self) -> None:
        response = self.client.post(
            "/attendance-corrections",
            headers={"X-User-Id": "2"},
            json={
                "user_id": 2,
                "correction_date": self.attendance_date,
                "requested_clock_in": "09:00",
                "reason": "Checking a time.",
            },
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("must change", response.json()["detail"])


if __name__ == "__main__":
    unittest.main()
