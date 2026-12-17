"""Tests for the GitHub contribution fetcher."""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests

from scripts.fetch_contributions import (
    CALENDAR_QUERY,
    AccountConfig,
    AuthenticationError,
    ContributionAccessError,
    ContributionClient,
    InconsistentDataError,
    RateLimitError,
    contribution_window,
    parse_calendar,
    resolve_token,
)
from scripts.main import fetch_all, load_dotenv, run


WINDOW = contribution_window(datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc))
ACCOUNT = AccountConfig("injamul3798", "Personal", "CONTRIBUTIONS_TOKEN")


class FakeResponse:
    def __init__(self, status_code: int, payload: dict | None = None, headers: dict | None = None, text: str | None = None):
        self.status_code = status_code
        self.payload = payload or {}
        self.headers = headers or {}
        self.text = text if text is not None else ""

    def json(self) -> dict:
        return self.payload


def year_days(count: int = 365, value: int = 0) -> list[tuple[str, int, int]]:
    start = date(2025, 1, 1)
    days = []
    for offset in range(count):
        current = start + timedelta(days=offset)
        weekday = (current.weekday() + 1) % 7
        days.append((current.isoformat(), weekday, value))
    return days


def calendar_payload(days: list[tuple[str, int, int]], total: int | None = None, restricted: int = 0, has_restricted: bool = False) -> dict:
    week: list[dict] = []
    weeks = []
    for raw_date, weekday, count in days:
        if week and weekday == 0:
            weeks.append({"contributionDays": week})
            week = []
        week.append({"date": raw_date, "weekday": weekday, "contributionCount": count})
    if week:
        weeks.append({"contributionDays": week})
    counted = sum(item[2] for item in days)
    return {
        "data": {
            "user": {
                "contributionsCollection": {
                    "restrictedContributionsCount": restricted,
                    "hasAnyRestrictedContributions": has_restricted,
                    "contributionCalendar": {
                        "totalContributions": counted if total is None else total,
                        "weeks": weeks,
                    },
                }
            }
        }
    }


def test_query_requests_counts_only() -> None:
    lowered = CALENDAR_QUERY.lower()
    assert "contributioncount" in lowered
    assert "repository" not in lowered
    assert "message" not in lowered
    assert "commit" not in lowered


def test_window_stays_under_one_year_across_a_leap_day() -> None:
    window = contribution_window(datetime(2024, 3, 1, 12, 0, tzinfo=timezone.utc))
    start = datetime.strptime(window.start, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    end = datetime.strptime(window.end, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    assert end - start < timedelta(days=365)
    assert end - start >= timedelta(days=364)


def test_parse_calendar_and_keep_private_counts_inside_the_total() -> None:
    days = year_days(value=0)
    days[0] = (days[0][0], days[0][1], 2)
    payload = calendar_payload(days, restricted=1, has_restricted=True)
    parsed = parse_calendar(payload["data"], ACCOUNT, "viewer", "CONTRIBUTIONS_TOKEN", WINDOW, 300)
    assert parsed.total == 2
    assert parsed.restricted_contributions == 1
    assert parsed.includes_private_counts is True
    assert len(parsed.days) == 365


def test_parse_rejects_a_total_that_does_not_match_the_days() -> None:
    payload = calendar_payload(year_days(), total=9)
    with pytest.raises(InconsistentDataError):
        parse_calendar(payload["data"], ACCOUNT, "viewer", "CONTRIBUTIONS_TOKEN", WINDOW, 300)


def test_parse_rejects_private_counts_that_are_not_in_the_daily_calendar() -> None:
    payload = calendar_payload(year_days(value=0), restricted=5, has_restricted=True)
    with pytest.raises(InconsistentDataError):
        parse_calendar(payload["data"], ACCOUNT, "viewer", "CONTRIBUTIONS_TOKEN", WINDOW, 300)


def test_parse_rejects_an_unknown_user() -> None:
    with pytest.raises(ContributionAccessError):
        parse_calendar({"user": None}, ACCOUNT, "viewer", "CONTRIBUTIONS_TOKEN", WINDOW, 1)


def test_retry_then_success(caplog: pytest.LogCaptureFixture) -> None:
    token = "ghp_thisisasecretvalue"
    payload = calendar_payload(year_days())
    session = requests.Session()
    calls: list[int] = []

    def post(*args, **kwargs):
        calls.append(1)
        if len(calls) < 3:
            return FakeResponse(503, text="temporary")
        return FakeResponse(200, payload)

    session.post = post  # type: ignore[method-assign]
    delays: list[float] = []
    client = ContributionClient(max_attempts=4, sleeper=delays.append, session=session, minimum_days=300)
    with caplog.at_level(logging.INFO):
        result = client.fetch_account(ACCOUNT, token, "CONTRIBUTIONS_TOKEN", WINDOW, "injamul3798")
    assert result.total == 0
    assert delays == [1.0, 2.0]
    assert token not in caplog.text


def test_long_rate_limit_is_not_waited_out() -> None:
    session = requests.Session()
    session.post = lambda *args, **kwargs: FakeResponse(  # type: ignore[method-assign]
        429,
        headers={"Retry-After": "3600"},
        text="rate limit",
    )
    delays: list[float] = []
    client = ContributionClient(max_attempts=4, sleeper=delays.append, session=session)
    with pytest.raises(RateLimitError):
        client.fetch_account(ACCOUNT, "token", "CONTRIBUTIONS_TOKEN", WINDOW, "injamul3798")
    assert delays == []


def test_authentication_failure_does_not_reveal_the_token() -> None:
    token = "ghp_thisisasecretvalue"
    session = requests.Session()
    session.post = lambda *args, **kwargs: FakeResponse(401, text=f"bad {token}")  # type: ignore[method-assign]
    client = ContributionClient(session=session, max_attempts=1)
    with pytest.raises(AuthenticationError) as caught:
        client.fetch_account(ACCOUNT, token, "CONTRIBUTIONS_TOKEN", WINDOW, "injamul3798")
    assert token not in str(caught.value)


def test_graphql_error_redacts_a_token_echo() -> None:
    token = "ghp_thisisasecretvalue"
    session = requests.Session()
    session.post = lambda *args, **kwargs: FakeResponse(  # type: ignore[method-assign]
        200,
        {"errors": [{"message": f"boom {token}"}]},
    )
    client = ContributionClient(session=session, max_attempts=1)
    with pytest.raises(ContributionAccessError) as caught:
        client.fetch_account(ACCOUNT, token, "CONTRIBUTIONS_TOKEN", WINDOW, "injamul3798")
    assert token not in str(caught.value)
    assert "[REDACTED]" in str(caught.value)


def test_shared_token_is_used_when_the_account_token_is_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CONTRIBUTIONS_TOKEN_PROFESSIONAL", raising=False)
    monkeypatch.setenv("CONTRIBUTIONS_TOKEN", "personal-token")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    account = AccountConfig("injamul01-rf", "Professional", "CONTRIBUTIONS_TOKEN_PROFESSIONAL")
    token, source = resolve_token(account)
    assert token == "personal-token"
    assert source == "CONTRIBUTIONS_TOKEN"


def test_same_window_is_sent_for_every_account(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict] = []
    payload = calendar_payload(year_days())

    class Session:
        def post(self, url, json, headers, timeout):  # noqa: A002
            seen.append({"json": json, "timeout": timeout})
            if "viewer" in json["query"]:
                return FakeResponse(200, {"data": {"viewer": {"login": "injamul3798"}}})
            return FakeResponse(200, payload)

    monkeypatch.setenv("CONTRIBUTIONS_TOKEN", "personal-token")
    monkeypatch.delenv("CONTRIBUTIONS_TOKEN_PROFESSIONAL", raising=False)
    client = ContributionClient(session=Session(), minimum_days=300)
    accounts = [
        ACCOUNT,
        AccountConfig("injamul01-rf", "Professional", "CONTRIBUTIONS_TOKEN_PROFESSIONAL"),
    ]
    fetched = fetch_all(client, accounts, WINDOW)
    calendar_calls = [item["json"] for item in seen if "login" in item["json"]["variables"]]
    assert calendar_calls[0]["variables"]["from"] == calendar_calls[1]["variables"]["from"] == WINDOW.start
    assert calendar_calls[0]["variables"]["to"] == calendar_calls[1]["variables"]["to"] == WINDOW.end
    assert seen[0]["timeout"] == 30
    assert {item.username for item in fetched} == {"injamul3798", "injamul01-rf"}


def test_failed_fetch_leaves_the_existing_graph_untouched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    asset = tmp_path / "assets" / "contributions-light.svg"
    asset.parent.mkdir()
    asset.write_text("original", encoding="utf-8")
    config = tmp_path / "config.json"
    config.write_text(
        '{"accounts":[{"username":"injamul3798","label":"Personal","token_env":"CONTRIBUTIONS_TOKEN"}]}',
        encoding="utf-8",
    )

    def fail(*args, **kwargs):
        raise ContributionAccessError("GitHub user lookup failed.")

    monkeypatch.setattr("scripts.main.fetch_all", fail)
    with pytest.raises(ContributionAccessError):
        run(config, tmp_path / "assets", tmp_path / "README.md")
    assert asset.read_text(encoding="utf-8") == "original"


def test_dotenv_does_not_override_existing_variables(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("CONTRIBUTIONS_TOKEN=from-file\nOTHER_TOKEN=file\n", encoding="utf-8")
    monkeypatch.setenv("CONTRIBUTIONS_TOKEN", "from-env")
    monkeypatch.delenv("OTHER_TOKEN", raising=False)
    load_dotenv(env_file)
    import os

    assert os.environ["CONTRIBUTIONS_TOKEN"] == "from-env"
    assert os.environ["OTHER_TOKEN"] == "file"
