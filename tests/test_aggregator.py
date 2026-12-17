"""Tests for merging calendars and streak calculations."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

import pytest

from scripts.aggregate_contributions import aggregate
from scripts.fetch_contributions import AccountContributions, DayContribution, InconsistentDataError


def make_account(
    counts: list[int],
    *,
    start: date | None = None,
    username: str = "injamul3798",
    label: str = "Personal",
    private: bool = False,
    window_end: str = "2026-12-17T23:59:59Z",
) -> AccountContributions:
    start = start or date(2026, 1, 4)
    days: list[DayContribution] = []
    for offset, count in enumerate(counts):
        current = start + timedelta(days=offset)
        weekday = (current.weekday() + 1) % 7
        days.append(DayContribution(current.isoformat(), count, weekday))
    weeks: list[tuple[DayContribution, ...]] = []
    week: list[DayContribution] = []
    for day in days:
        if week and day.weekday == 0:
            weeks.append(tuple(week))
            week = []
        week.append(day)
    if week:
        weeks.append(tuple(week))
    return AccountContributions(
        username=username,
        label=label,
        days=tuple(days),
        weeks=tuple(weeks),
        total=sum(counts),
        restricted_contributions=1 if private else 0,
        includes_private_counts=private,
        token_source="CONTRIBUTIONS_TOKEN",
        viewer=username,
        window_start="2025-12-18T00:00:00Z",
        window_end=window_end,
    )


def test_merges_accounts_by_date() -> None:
    start = date(2026, 12, 14)
    personal = make_account([1, 2, 0], start=start, label="Personal")
    professional = make_account(
        [3, 0, 4],
        start=start,
        username="injamul01-rf",
        label="Professional",
        private=True,
    )
    result = aggregate([personal, professional], today=start + timedelta(days=2))
    assert [day.count for week in result.weeks for day in week if day is not None] == [4, 2, 4]
    assert result.total == 10
    assert result.accounts[0].total == 3
    assert result.accounts[1].total == 7
    assert result.accounts[1].includes_private_counts is True
    assert result.active_days == 3


def test_private_total_is_not_added_on_top_of_the_calendar() -> None:
    result = aggregate([make_account([1, 1, 1], private=True)], today=date(2026, 1, 6))
    assert result.total == 3


def test_current_streak_skips_today_when_it_is_still_empty() -> None:
    start = date(2026, 12, 15)
    result = aggregate([make_account([1, 1, 0], start=start)], today=date(2026, 12, 17))
    assert result.current_streak == 2
    assert result.longest_streak == 2


def test_finished_zero_day_ends_the_current_streak() -> None:
    start = date(2026, 12, 15)
    result = aggregate([make_account([1, 1, 0], start=start)], today=date(2026, 12, 20))
    assert result.current_streak == 0
    assert result.longest_streak == 2


def test_longest_streak_and_leap_day() -> None:
    start = date(2024, 2, 27)
    result = aggregate([make_account([1, 1, 1, 1, 0, 1], start=start)], today=date(2024, 3, 3))
    dates = [day.date for week in result.weeks for day in week if day is not None]
    assert "2024-02-29" in dates
    assert result.longest_streak == 4
    assert result.current_streak == 1


def test_middle_gap_fails_instead_of_counting_zero() -> None:
    start = date(2026, 1, 1)
    full = make_account([1] * 30, start=start)
    missing = "2026-01-15"
    professional = _without_date(
        make_account([1] * 30, start=start, username="injamul01-rf", label="Professional"),
        missing,
    )
    with pytest.raises(InconsistentDataError):
        aggregate([full, professional], today=start + timedelta(days=29))


def test_boundary_day_can_be_dropped() -> None:
    start = date(2026, 1, 1)
    personal = make_account([2] * 20, start=start)
    professional = make_account(
        [3] * 19,
        start=start + timedelta(days=1),
        username="injamul01-rf",
        label="Professional",
    )
    result = aggregate([personal, professional], today=start + timedelta(days=19))
    assert result.start_date == "2026-01-02"
    assert result.accounts[0].total == 19 * 2
    assert result.total == 19 * 5


def test_weekday_mismatch_fails() -> None:
    start = date(2026, 1, 1)
    personal = make_account([1] * 20, start=start)
    professional = make_account([1] * 20, start=start, username="injamul01-rf", label="Professional")
    target = professional.days[10]
    shifted = replace(target, weekday=(target.weekday + 1) % 7)
    days = tuple(shifted if day.date == target.date else day for day in professional.days)
    weeks = tuple(
        tuple(shifted if day.date == target.date else day for day in week)
        for week in professional.weeks
    )
    professional = replace(professional, days=days, weeks=weeks)
    with pytest.raises(InconsistentDataError):
        aggregate([personal, professional], today=start + timedelta(days=19))


def test_different_windows_fail() -> None:
    first = make_account([1, 1, 1])
    second = make_account([1, 1, 1], username="injamul01-rf", label="Professional", window_end="2026-01-01T00:00:00Z")
    with pytest.raises(InconsistentDataError):
        aggregate([first, second], today=date(2026, 1, 6))


def _without_date(account: AccountContributions, raw_date: str) -> AccountContributions:
    days = tuple(day for day in account.days if day.date != raw_date)
    weeks = tuple(tuple(day for day in week if day.date != raw_date) for week in account.weeks)
    return replace(account, days=days, weeks=weeks, total=account.total - 1)
