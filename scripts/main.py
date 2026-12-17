"""Build the combined contribution graph and refresh the README section."""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from scripts.aggregate_contributions import aggregate
from scripts.fetch_contributions import (
    AccountConfig,
    ContributionClient,
    ContributionError,
    DateWindow,
    contribution_window,
    resolve_token,
)
from scripts.generate_svg import render_readme_section, replace_marked_section, write_assets

logger = logging.getLogger("contributions.main")
USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build a combined GitHub contribution graph.")
    parser.add_argument("--config", type=Path, default=Path("config.json"))
    parser.add_argument("--output-dir", type=Path, default=Path("assets"))
    parser.add_argument("--readme", type=Path, default=Path("README.md"))
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    load_dotenv(args.env_file)
    try:
        run(args.config, args.output_dir, args.readme)
    except ContributionError as exc:
        logger.error("%s", exc)
        return 1
    return 0


def run(config_path: Path, output_dir: Path, readme_path: Path, now: datetime | None = None) -> None:
    accounts = load_config(config_path)
    window = contribution_window(now)
    fetched = fetch_all(ContributionClient(), accounts, window)
    today = (now.astimezone(timezone.utc) if now else datetime.now(timezone.utc)).date()
    result = aggregate(fetched, today=today)
    write_assets(result, output_dir)
    _update_readme(readme_path, render_readme_section(result))
    logger.info(
        "Combined %s contributions across %s active days. Current streak %s. Longest streak %s.",
        result.total,
        result.active_days,
        result.current_streak,
        result.longest_streak,
    )


def fetch_all(client: ContributionClient, accounts: list[AccountConfig], window: DateWindow):
    fetched = []
    known_viewers: list[tuple[str, str]] = []
    for account in accounts:
        token, source = resolve_token(account)
        viewer = next((login for known, login in known_viewers if known == token), None)
        if viewer is None:
            viewer = client.viewer_login(token)
            known_viewers.append((token, viewer))
            logger.info("Token from %s belongs to %s.", source, viewer)
        fetched.append(client.fetch_account(account, token, source, window, viewer))
    return fetched


def load_config(path: Path) -> list[AccountConfig]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ContributionError(f"Config file was not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ContributionError(f"Config file is not valid JSON: {path}") from exc

    entries = raw.get("accounts") if isinstance(raw, dict) else None
    if not isinstance(entries, list) or not entries:
        raise ContributionError("config.json must contain an accounts list.")

    accounts: list[AccountConfig] = []
    seen: set[str] = set()
    for entry in entries:
        username = str(entry.get("username", "")).strip()
        label = str(entry.get("label", "")).strip()
        token_env = str(entry.get("token_env", "CONTRIBUTIONS_TOKEN")).strip()
        if USERNAME_PATTERN.fullmatch(username) is None:
            raise ContributionError(
                f"Replace the placeholder username for '{label or username}' in {path.name}."
            )
        if not label:
            raise ContributionError(f"Account {username} needs a label.")
        if username.lower() in seen:
            raise ContributionError(f"Duplicate account username: {username}")
        seen.add(username.lower())
        accounts.append(AccountConfig(username, label, token_env))
    return accounts


def load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def _update_readme(path: Path, section: str) -> None:
    if not path.exists():
        logger.info("README was not updated because %s does not exist.", path)
        return
    current = path.read_text(encoding="utf-8")
    updated = replace_marked_section(current, section)
    if updated is None:
        logger.info("README has no contribution markers, so only the SVG files were written.")
        return
    if updated != current:
        path.write_text(updated, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    raise SystemExit(main())
