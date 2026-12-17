"""Fetch daily GitHub contribution counts from the official GraphQL API."""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import requests

logger = logging.getLogger("contributions.fetch")

ENDPOINT = "https://api.github.com/graphql"
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
TOKEN_PATTERN = re.compile(r"\b(?:ghp_|gho_|ghu_|ghs_|ghr_|github_pat_)[A-Za-z0-9_]+\b")
DATE_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}")

# Counts only. Repository names, commits, and messages are intentionally absent.
CALENDAR_QUERY = """
query($login: String!, $from: DateTime!, $to: DateTime!) {
  user(login: $login) {
    contributionsCollection(from: $from, to: $to) {
      restrictedContributionsCount
      hasAnyRestrictedContributions
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            date
            weekday
            contributionCount
          }
        }
      }
    }
  }
}
""".strip()

VIEWER_QUERY = """
query {
  viewer {
    login
  }
}
""".strip()


class ContributionError(Exception):
    """Base error for a fetch that must not be published as zero contributions."""


class AuthenticationError(ContributionError):
    """The token was missing or rejected."""


class RateLimitError(ContributionError):
    """GitHub asked us to slow down or returned a temporary failure."""


class ContributionAccessError(ContributionError):
    """The account calendar could not be read."""


class InconsistentDataError(ContributionError):
    """The response was incomplete or disagreed with itself."""


@dataclass(frozen=True)
class AccountConfig:
    username: str
    label: str
    token_env: str


@dataclass(frozen=True)
class DateWindow:
    start: str
    end: str


@dataclass(frozen=True)
class DayContribution:
    date: str
    count: int
    weekday: int


@dataclass(frozen=True)
class AccountContributions:
    username: str
    label: str
    days: tuple[DayContribution, ...]
    weeks: tuple[tuple[DayContribution, ...], ...]
    total: int
    restricted_contributions: int
    includes_private_counts: bool
    token_source: str
    viewer: str
    window_start: str
    window_end: str


def redact(text: str, secrets: list[str]) -> str:
    cleaned = text
    for secret in secrets:
        if secret:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    return TOKEN_PATTERN.sub("[REDACTED]", cleaned)


def to_github_datetime(value: datetime) -> str:
    current = value.astimezone(timezone.utc).replace(microsecond=0)
    return current.strftime("%Y-%m-%dT%H:%M:%SZ")


def contribution_window(now: datetime | None = None) -> DateWindow:
    """Return one shared window that stays strictly under GitHub's one-year limit."""
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    end = current.astimezone(timezone.utc).replace(hour=23, minute=59, second=59, microsecond=0)
    start = (end - timedelta(days=364)).replace(hour=0, minute=0, second=0, microsecond=0)
    return DateWindow(to_github_datetime(start), to_github_datetime(end))


def resolve_token(account: AccountConfig) -> tuple[str, str]:
    names: list[str] = []
    if account.token_env:
        names.append(account.token_env)
    for fallback in ("CONTRIBUTIONS_TOKEN", "GITHUB_TOKEN"):
        if fallback not in names:
            names.append(fallback)
    for name in names:
        value = os_environ_value(name)
        if value:
            return value, name
    setting = account.token_env or "CONTRIBUTIONS_TOKEN"
    raise AuthenticationError(f"No token is available for {account.username}. Set {setting}.")


def os_environ_value(name: str) -> str:
    import os

    return os.environ.get(name, "").strip()


class ContributionClient:
    def __init__(
        self,
        *,
        timeout: float = 30,
        max_attempts: int = 4,
        sleeper: Callable[[float], None] = time.sleep,
        session: Any | None = None,
        minimum_days: int = 300,
    ) -> None:
        self.timeout = timeout
        self.max_attempts = max_attempts
        self.sleeper = sleeper
        self.session = session or requests.Session()
        self.minimum_days = minimum_days

    def viewer_login(self, token: str) -> str:
        data = self._post(token, VIEWER_QUERY, {})
        viewer = (data.get("viewer") or {}).get("login")
        if not isinstance(viewer, str) or not viewer:
            raise AuthenticationError("GitHub did not return the token owner.")
        return viewer

    def fetch_account(
        self,
        account: AccountConfig,
        token: str,
        token_source: str,
        window: DateWindow,
        viewer: str,
    ) -> AccountContributions:
        data = self._post(
            token,
            CALENDAR_QUERY,
            {"login": account.username, "from": window.start, "to": window.end},
        )
        account_result = parse_calendar(
            data,
            account,
            viewer,
            token_source,
            window,
            self.minimum_days,
        )
        logger.info(
            "Fetched %s (%s): total=%s restricted=%s private_counts_included=%s viewer=%s token_source=%s days=%s",
            account_result.username,
            account_result.label,
            account_result.total,
            account_result.restricted_contributions,
            account_result.includes_private_counts,
            account_result.viewer,
            account_result.token_source,
            len(account_result.days),
        )
        return account_result

    def _post(self, token: str, query: str, variables: dict[str, str]) -> dict[str, Any]:
        last_error: ContributionError | None = None
        for attempt in range(1, self.max_attempts + 1):
            try:
                response = self.session.post(
                    ENDPOINT,
                    json={"query": query, "variables": variables},
                    headers={
                        "Authorization": f"Bearer {token}",
                        "Accept": "application/vnd.github+json",
                        "Content-Type": "application/json",
                        "User-Agent": "github-contribution-aggregator",
                    },
                    timeout=self.timeout,
                )
            except (requests.Timeout, requests.ConnectionError) as exc:
                last_error = ContributionError(
                    f"GitHub request failed on attempt {attempt}: {exc.__class__.__name__}"
                )
                logger.warning("%s", last_error)
                if attempt == self.max_attempts:
                    break
                self.sleeper(float(2 ** (attempt - 1)))
                continue

            logger.info(
                "GitHub API status=%s rate_limit_remaining=%s",
                response.status_code,
                response.headers.get("X-RateLimit-Remaining", "unknown"),
            )

            if response.status_code == 401:
                raise AuthenticationError(
                    "GitHub rejected the token. Use a classic token with only the read:user scope."
                )

            if response.status_code in RETRYABLE_STATUS or _is_rate_limited(response):
                delay = _retry_delay(response, attempt)
                last_error = RateLimitError(
                    f"GitHub rate limit or temporary error (HTTP {response.status_code})."
                )
                if delay is None or attempt == self.max_attempts:
                    raise last_error
                logger.warning("Retrying GitHub request in %s seconds.", delay)
                self.sleeper(delay)
                continue

            if response.status_code >= 400:
                message = redact(_response_text(response), [token])
                raise ContributionAccessError(
                    f"GitHub request failed with HTTP {response.status_code}: {message}"
                )

            try:
                payload = response.json()
            except ValueError as exc:
                raise ContributionError("GitHub returned a response that was not JSON.") from exc

            errors = payload.get("errors") or []
            if errors:
                message = "; ".join(str(item.get("message", "unknown error")) for item in errors)
                message = redact(message, [token])
                if attempt < self.max_attempts and _transient_message(message):
                    logger.warning("Retrying after a temporary GraphQL error.")
                    self.sleeper(float(2 ** (attempt - 1)))
                    continue
                raise ContributionAccessError(message)

            data = payload.get("data")
            if not isinstance(data, dict):
                raise ContributionError("GitHub response did not include data.")
            return data

        raise last_error or ContributionError("GitHub request failed.")


def parse_calendar(
    data: dict[str, Any],
    account: AccountConfig,
    viewer: str,
    token_source: str,
    window: DateWindow,
    minimum_days: int,
) -> AccountContributions:
    user = data.get("user")
    if user is None:
        raise ContributionAccessError(
            f"GitHub user '{account.username}' was not found or this token cannot view that account."
        )

    collection = user["contributionsCollection"]
    calendar = collection["contributionCalendar"]
    restricted = collection["restrictedContributionsCount"]
    has_restricted = collection["hasAnyRestrictedContributions"]
    reported_total = calendar["totalContributions"]
    _require_count(restricted, "restrictedContributionsCount", account.username)
    _require_count(reported_total, "totalContributions", account.username)
    if not isinstance(has_restricted, bool):
        raise InconsistentDataError(f"Private-contribution flag was missing for {account.username}.")

    weeks: list[tuple[DayContribution, ...]] = []
    days: list[DayContribution] = []
    seen_dates: set[str] = set()
    for week in calendar["weeks"]:
        week_days: list[DayContribution] = []
        seen_weekdays: set[int] = set()
        for item in week["contributionDays"]:
            day = _parse_day(item, account.username)
            if day.date in seen_dates:
                raise InconsistentDataError(f"Duplicate contribution date {day.date} for {account.username}.")
            if day.weekday in seen_weekdays:
                raise InconsistentDataError(f"Duplicate weekday in one week for {account.username}.")
            seen_dates.add(day.date)
            seen_weekdays.add(day.weekday)
            week_days.append(day)
            days.append(day)
        weeks.append(tuple(week_days))

    if len(days) < minimum_days:
        raise InconsistentDataError(
            f"Expected at least {minimum_days} contribution days for {account.username}, received {len(days)}."
        )

    counted = sum(day.count for day in days)
    if counted != reported_total:
        raise InconsistentDataError(
            f"Daily counts for {account.username} add up to {counted}, but GitHub reported {reported_total}."
        )
    if restricted > reported_total:
        raise InconsistentDataError(
            f"Private counts for {account.username} are not included in the daily calendar. "
            "The run stopped instead of publishing an incomplete graph."
        )

    return AccountContributions(
        username=account.username,
        label=account.label,
        days=tuple(days),
        weeks=tuple(weeks),
        total=reported_total,
        restricted_contributions=restricted,
        includes_private_counts=has_restricted or restricted > 0,
        token_source=token_source,
        viewer=viewer,
        window_start=window.start,
        window_end=window.end,
    )


def _parse_day(item: dict[str, Any], username: str) -> DayContribution:
    raw_date = item.get("date")
    weekday = item.get("weekday")
    count = item.get("contributionCount")
    if not isinstance(raw_date, str) or DATE_PATTERN.fullmatch(raw_date) is None:
        raise InconsistentDataError(f"Invalid contribution date for {username}.")
    try:
        datetime.strptime(raw_date, "%Y-%m-%d")
    except ValueError as exc:
        raise InconsistentDataError(f"Invalid contribution date {raw_date} for {username}.") from exc
    if not isinstance(weekday, int) or weekday not in range(7):
        raise InconsistentDataError(f"Invalid weekday for {username} on {raw_date}.")
    _require_count(count, "contributionCount", username)
    return DayContribution(raw_date, count, weekday)


def _require_count(value: Any, field: str, username: str) -> None:
    if not isinstance(value, int) or value < 0:
        raise InconsistentDataError(f"Invalid {field} for {username}.")


def _response_text(response: requests.Response) -> str:
    text = response.text or ""
    return text[:300]


def _is_rate_limited(response: requests.Response) -> bool:
    if response.status_code == 429:
        return True
    if response.status_code != 403:
        return False
    body = (response.text or "").lower()
    return "rate limit" in body or "secondary rate" in body


def _retry_delay(response: requests.Response, attempt: int) -> float | None:
    retry_after = response.headers.get("Retry-After")
    if retry_after:
        try:
            seconds = float(retry_after)
        except ValueError:
            seconds = 2 ** (attempt - 1)
        return seconds if seconds <= 60 else None

    remaining = response.headers.get("X-RateLimit-Remaining")
    reset = response.headers.get("X-RateLimit-Reset")
    if remaining == "0" and reset:
        try:
            wait = float(reset) - time.time()
        except ValueError:
            return None
        return wait if 0 <= wait <= 60 else None

    return float(2 ** (attempt - 1))


def _transient_message(message: str) -> bool:
    lowered = message.lower()
    markers = ("timeout", "something went wrong", "rate limit", "secondary rate", "temporarily")
    return any(marker in lowered for marker in markers)
