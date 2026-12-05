import unittest
from datetime import date, timedelta

from app.rules import evaluate_request


class LeaveRuleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.start = date.today() + timedelta(days=7)

    def test_rejects_request_over_remaining_balance(self) -> None:
        result = evaluate_request(
            self.start, self.start + timedelta(days=2), 2, [], today=date.today()
        )
        self.assertIn("Not enough leave balance", result["violations"][0])

    def test_flags_day_with_two_teammates_already_off(self) -> None:
        calendar = [
            {"name": "Avery", "start_date": self.start.isoformat(), "end_date": self.start.isoformat()},
            {"name": "Jordan", "start_date": self.start.isoformat(), "end_date": self.start.isoformat()},
        ]
        result = evaluate_request(
            self.start, self.start, 5, calendar, today=date.today()
        )
        self.assertTrue(result["conflicts"])
        self.assertFalse(result["eligible"])

    def test_rejects_request_with_too_little_notice(self) -> None:
        start = date.today() + timedelta(days=1)
        result = evaluate_request(start, start, 5, [], today=date.today())
        self.assertIn("at least 2 days ahead", result["violations"][0])


if __name__ == "__main__":
    unittest.main()
