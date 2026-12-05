from datetime import date, timedelta

MAX_REQUEST_DAYS = 5
MIN_NOTICE_DAYS = 2
MAX_TEAMMATES_OFF = 2
COMPANY_HOLIDAYS = {
    "2026-12-25",
    "2027-01-01",
    "2027-01-18",
}


def get_leave_rules() -> dict:
    """Return the editable leave rules in a tool-friendly format."""
    return {
        "maximum_days": MAX_REQUEST_DAYS,
        "minimum_notice_days": MIN_NOTICE_DAYS,
        "maximum_teammates_off": MAX_TEAMMATES_OFF,
        "company_holidays": sorted(COMPANY_HOLIDAYS),
        "leave_day_count": "Calendar days, including the start and end dates",
    }


def evaluate_request(
    start_date: date,
    end_date: date,
    remaining_days: int,
    calendar: list[dict],
    today: date | None = None,
) -> dict:
    """Check all rules and return findings without making an approval."""
    today = today or date.today()
    days = (end_date - start_date).days + 1
    violations = []
    conflicts = []

    if end_date < start_date:
        violations.append("End date must be on or after the start date.")
    if days > remaining_days:
        violations.append(
            f"Not enough leave balance: {remaining_days} day(s) remaining, "
            f"{days} requested."
        )
    if start_date < today + timedelta(days=MIN_NOTICE_DAYS):
        violations.append(f"Request must be made at least {MIN_NOTICE_DAYS} days ahead.")
    if days > MAX_REQUEST_DAYS:
        violations.append(f"A single request cannot exceed {MAX_REQUEST_DAYS} days.")

    requested_dates = {
        (start_date + timedelta(days=offset)).isoformat()
        for offset in range(min(max(days, 0), MAX_REQUEST_DAYS))
    }
    for holiday in sorted(COMPANY_HOLIDAYS.intersection(requested_dates)):
        violations.append(f"{holiday} is a company holiday.")

    for day in sorted(requested_dates):
        people_off = sorted({
            item["name"]
            for item in calendar
            if item["start_date"] <= day <= item["end_date"]
        })
        if len(people_off) >= MAX_TEAMMATES_OFF:
            conflicts.append(f"{day}: {', '.join(people_off)} are already on leave.")

    if conflicts:
        violations.append(
            f"At most {MAX_TEAMMATES_OFF} team members can be off on the same day."
        )

    return {
        "days": days,
        "violations": violations,
        "conflicts": conflicts,
        "eligible": not violations,
    }
