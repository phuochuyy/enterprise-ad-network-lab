"""Verdicts of the weekly health check (issue #43): pure functions, no lab, unit-tested in CI.
The numbers come from docs/operations/health-baseline.yml."""
import datetime

OK, WARN, FAIL, SKIP = "OK", "WARN", "FAIL", "SKIP"
ORDER = [FAIL, WARN, OK, SKIP]


def worst(statuses) -> str:
    present = set(statuses)
    return next((s for s in ORDER if s in present), SKIP)


def higher_is_better(value: float, warn: float, fail: float) -> str:
    """Disk free %, certificate days left: below fail -> FAIL, below warn -> WARN."""
    return FAIL if value < fail else WARN if value < warn else OK


def lower_is_better(value: float, warn: float, fail: float) -> str:
    """Days since patch, time offset: above fail -> FAIL, above warn -> WARN."""
    return FAIL if value > fail else WARN if value > warn else OK


def group_diff(actual: list[str], expected: list[str]) -> tuple[str, str]:
    extra, missing = sorted(set(actual) - set(expected)), sorted(set(expected) - set(actual))
    if not extra and not missing:
        return OK, ", ".join(sorted(actual))
    parts = ([f"unexpected: {', '.join(extra)}"] if extra else []) + ([f"missing: {', '.join(missing)}"] if missing else [])
    # Someone gained admin rights: FAIL. A listed member gone: WARN (less access, still a drift).
    return (FAIL if extra else WARN), "; ".join(parts)


def stale(last_logon: datetime.date | None, created: datetime.date, today: datetime.date, days: int) -> bool:
    """An enabled account with no logon for `days` days; a new account gets the same grace period."""
    ref = last_logon or created
    return (today - ref).days > days


def leaver_due(left: datetime.date, today: datetime.date, retention: int) -> bool:
    return (today - left).days > retention


def contract(today: datetime.date, renewal: datetime.date, notice_days: int, warn_days: int,
             decision: str | None) -> tuple[str, str]:
    """A renewal needs a decision before the notice deadline (renewal - notice): after it, the
    contract renews as it is. Expired: FAIL. Deadline passed with no decision: FAIL. A recorded
    decision is OK until the date."""
    deadline = renewal - datetime.timedelta(days=notice_days)
    if renewal < today:
        return FAIL, f"expired {renewal} ({(today - renewal).days} days ago)"
    if decision:  # decided and recorded: nothing to do until the date
        return OK, f"renews {renewal}; decided: {decision}"
    if deadline < today:
        return FAIL, f"notice deadline {deadline} passed without a decision: renews as it is on {renewal}"
    left = (deadline - today).days
    if left <= warn_days:
        return WARN, f"decide by {deadline} ({left} days): renew, renegotiate or cancel"
    return OK, f"renews {renewal}; decide by {deadline}"


def age_days(when: datetime.date | None, today: datetime.date) -> int | None:
    return None if when is None else (today - when).days
