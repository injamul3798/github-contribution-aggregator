"""Merge contribution calendars by date and calculate streak statistics."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, timezone

from scripts.fetch_contributions import AccountContributions, InconsistentDataError

logger = logging.getLogger("contributions.aggregate")


@dataclass(frozen=True)
class AccountTotal:
    username: str
    label: str
    total: int
    includes_private_counts: bool


@dataclass(frozen=True)
class DayTotal:
    date: str
    weekday: int
    count: int
    by_account: tuple[tuple[str, int], ...]


@dataclass(frozen=True)
class AggregateResult:
    accounts: tuple[AccountTotal, ...]
    weeks: tuple[tuple[DayTotal | None, ...], ...]
    total: int
    active_days: int
    current_streak: int
    longest_streak: int
    start_date: str
    end_date: str


def aggregate(accounts: list[AccountContributions], today: date | None = None) -> AggregateResult:
    if not accounts:
        raise InconsistentDataError("No contribution calendars were provided.")

    windows = {(account.window_start, account.window_end) for account in accounts}
    if len(windows) != 1:
        raise InconsistentDataError("Accounts were fetched for different date ranges.")

    by_account = [{day.date: day for day in account.days} for account in accounts]
    common = set(by_account[0])
    for mapping in by_account[1:]:
        common &= set(mapping)
    all_dates = set().union(*(mapping for mapping in by_account))
    if not common:
        raise InconsistentDataError("The accounts returned no overlapping contribution dates.")

    extra = all_dates - common
    if extra:
        middle = _middle_dates(all_dates, extra)
        if middle:
            preview = ", ".join(middle[:8])
            raise InconsistentDataError(
                "Contribution dates differ inside the shared range "
                f"({preview}). The previous graph was left unchanged."
            )
        logger.info("Ignored %s boundary days that were not present for every account.", len(extra))

    for day in common:
        weekday = by_account[0][day].weekday
        for mapping in by_account[1:]:
            if mapping[day].weekday != weekday:
                raise InconsistentDataError(f"Weekday mismatch for {day}.")

    ordered = sorted(common)
    totals_by_date: dict[str, DayTotal] = {}
    account_sums = [0 for _ in accounts]
    for day in ordered:
        parts: list[tuple[str, int]] = []
        combined = 0
        for index, (account, mapping) in enumerate(zip(accounts, by_account)):
            count = mapping[day].count
            combined += count
            account_sums[index] += count
            parts.append((account.label, count))
        totals_by_date[day] = DayTotal(day, by_account[0][day].weekday, combined, tuple(parts))

    weeks: list[tuple[DayTotal | None, ...]] = []
    for week in accounts[0].weeks:
        slots: list[DayTotal | None] = [None] * 7
        for day in week:
            if day.date not in common:
                continue
            if slots[day.weekday] is not None:
                raise InconsistentDataError(f"Duplicate weekday while building {day.date}.")
            slots[day.weekday] = totals_by_date[day.date]
        weeks.append(tuple(slots))

    flat = [totals_by_date[day] for day in ordered]
    combined_total = sum(day.count for day in flat)
    if combined_total != sum(account_sums):
        raise InconsistentDataError("Per-account totals do not add up to the combined total.")

    current_streak, longest_streak = streaks(flat, today or datetime.now(timezone.utc).date())
    return AggregateResult(
        accounts=tuple(
            AccountTotal(
                username=account.username,
                label=account.label,
                total=account_sums[index],
                includes_private_counts=account.includes_private_counts,
            )
            for index, account in enumerate(accounts)
        ),
        weeks=tuple(weeks),
        total=combined_total,
        active_days=sum(1 for day in flat if day.count > 0),
        current_streak=current_streak,
        longest_streak=longest_streak,
        start_date=ordered[0],
        end_date=ordered[-1],
    )


def streaks(days: list[DayTotal], today: date) -> tuple[int, int]:
    longest = 0
    run = 0
    for day in days:
        if day.count > 0:
            run += 1
            longest = max(longest, run)
        else:
            run = 0

    index = len(days) - 1
    if index >= 0 and days[index].count == 0 and date.fromisoformat(days[index].date) == today:
        index -= 1
    current = 0
    while index >= 0 and days[index].count > 0:
        current += 1
        index -= 1
    return current, longest


def _middle_dates(all_dates: set[str], extra: set[str]) -> list[str]:
    earliest = date.fromisoformat(min(all_dates))
    latest = date.fromisoformat(max(all_dates))
    middle: list[str] = []
    for raw in sorted(extra):
        current = date.fromisoformat(raw)
        from_start = (current - earliest).days
        from_end = (latest - current).days
        if from_start > 7 and from_end > 7:
            middle.append(raw)
    return middle
