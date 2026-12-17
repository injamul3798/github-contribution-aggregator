"""Render a GitHub-style contribution heatmap as light and dark SVG files."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from scripts.aggregate_contributions import AggregateResult, DayTotal

CELL = 11
GAP = 3
PAD = 20
LABEL_WIDTH = 32
START_MARKER = "<!-- COMBINED_CONTRIBUTIONS:START -->"
END_MARKER = "<!-- COMBINED_CONTRIBUTIONS:END -->"
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
WEEKDAY_LABELS = ((1, "Mon"), (3, "Wed"), (5, "Fri"))
FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"

THEMES = {
    "light": {
        "background": "#ffffff",
        "text": "#1f2328",
        "muted": "#656d76",
        "levels": ("#ebedf0", "#9be9a8", "#40c463", "#30a14e", "#216e39"),
    },
    "dark": {
        "background": "#0d1117",
        "text": "#e6edf3",
        "muted": "#8b949e",
        "levels": ("#161b22", "#0e4429", "#006d32", "#26a641", "#39d353"),
    },
}


@dataclass(frozen=True)
class Layout:
    width: int
    height: int
    grid_left: int
    grid_top: int
    grid_height: int
    lines: tuple[str, ...]


def render_svg(result: AggregateResult, theme: str) -> str:
    colors = THEMES[theme]
    layout = layout_for(result)
    levels = _levels(result)
    labels = month_labels(result.weeks)
    title = summary_text(result)
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{layout.width}" height="{layout.height}" '
            f'viewBox="0 0 {layout.width} {layout.height}" role="img" aria-label="{_escape(title)}" '
            f'font-family="{FONT}">'
        ),
        f"<title>{_escape(title)}</title>",
        (
            f'<rect width="{layout.width}" height="{layout.height}" rx="8" '
            f'fill="{colors["background"]}"/>'
        ),
        (
            f'<text x="{PAD}" y="{PAD + 16}" font-size="16" font-weight="600" '
            f'fill="{colors["text"]}">Combined GitHub Contributions</text>'
        ),
    ]

    text_y = PAD + 38
    for index, line in enumerate(layout.lines):
        is_range = index == len(layout.lines) - 1
        fill = colors["muted"] if is_range else colors["text"]
        size = 12 if is_range else 13
        parts.append(
            f'<text x="{PAD}" y="{text_y}" font-size="{size}" fill="{fill}">{_escape(line)}</text>'
        )
        text_y += 18

    for index, label in labels:
        x = layout.grid_left + index * (CELL + GAP)
        y = layout.grid_top - 8
        parts.append(
            f'<text x="{x}" y="{y}" font-size="10" fill="{colors["muted"]}">{label}</text>'
        )

    for row, label in WEEKDAY_LABELS:
        y = layout.grid_top + row * (CELL + GAP) + 9
        parts.append(
            f'<text x="{layout.grid_left - 8}" y="{y}" text-anchor="end" font-size="9" '
            f'fill="{colors["muted"]}">{label}</text>'
        )

    for week_index, week in enumerate(result.weeks):
        for day in week:
            if day is None:
                continue
            level = levels[day.date]
            x, y = day_origin(week_index, day.weekday, layout.grid_left, layout.grid_top)
            parts.append(
                f'<rect x="{x}" y="{y}" width="{CELL}" height="{CELL}" rx="2" ry="2" '
                f'fill="{colors["levels"][level]}" data-date="{day.date}" data-count="{day.count}" '
                f'data-level="{level}" data-weekday="{day.weekday}">'
                f"<title>{_escape(_tooltip(day))}</title></rect>"
            )

    _append_legend(parts, layout, colors)
    footer_y = layout.grid_top + layout.grid_height + 48
    parts.append(
        f'<text x="{PAD}" y="{footer_y}" font-size="11" fill="{colors["muted"]}">'
        "Daily totals come from GitHub's contribution calendar. Private repository names are not collected."
        "</text>"
    )
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def layout_for(result: AggregateResult) -> Layout:
    lines = tuple(_header_lines(result))
    week_count = max(1, len(result.weeks))
    grid_width = week_count * CELL + max(0, week_count - 1) * GAP
    grid_height = 7 * CELL + 6 * GAP
    width = max(PAD + LABEL_WIDTH + grid_width + PAD, 760)
    grid_top = PAD + 22 + (len(lines) * 18) + 22
    height = grid_top + grid_height + 64
    return Layout(width, height, PAD + LABEL_WIDTH, grid_top, grid_height, lines)


def day_origin(week_index: int, weekday: int, grid_left: int, grid_top: int) -> tuple[int, int]:
    return (
        grid_left + week_index * (CELL + GAP),
        grid_top + weekday * (CELL + GAP),
    )


def month_labels(weeks: tuple[tuple[DayTotal | None, ...], ...] | list) -> list[tuple[int, str]]:
    labels: list[tuple[int, str]] = []
    previous_month: int | None = None
    previous_index = -10
    for index, week in enumerate(weeks):
        first = next((day for day in week if day is not None), None)
        if first is None:
            continue
        month = date.fromisoformat(first.date).month
        if month == previous_month:
            continue
        previous_month = month
        if index - previous_index < 2:
            continue
        labels.append((index, MONTHS[month - 1]))
        previous_index = index
    return labels


def summary_text(result: AggregateResult) -> str:
    parts = [f"{account.label} {account.total}" for account in result.accounts]
    parts.append(f"Combined {result.total}")
    return "Combined GitHub contributions. " + ". ".join(parts) + "."


def render_readme_section(result: AggregateResult) -> str:
    lines = ["**Combined GitHub Contributions**", ""]
    for account in result.accounts:
        note = "includes private counts" if account.includes_private_counts else "visible profile counts"
        lines.append(f"- {account.label} contributions: {account.total:,} ({note})")
    lines.extend(
        [
            f"- Combined contributions: {result.total:,}",
            f"- Active days: {result.active_days}",
            f"- Current streak: {_days(result.current_streak)}",
            f"- Longest streak: {_days(result.longest_streak)}",
            "",
            "<picture>",
            '  <source media="(prefers-color-scheme: dark)" srcset="assets/contributions-dark.svg" />',
            '  <img alt="Combined GitHub contribution graph" src="assets/contributions-light.svg" width="100%" />',
            "</picture>",
            "",
        ]
    )
    return "\n".join(lines)


def replace_marked_section(text: str, section: str) -> str | None:
    pattern = re.compile(re.escape(START_MARKER) + r".*?" + re.escape(END_MARKER), re.DOTALL)
    if pattern.search(text) is None:
        return None
    replacement = f"{START_MARKER}\n{section.rstrip()}\n{END_MARKER}"
    return pattern.sub(replacement, text, count=1)


def write_assets(result: AggregateResult, output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    files = {
        "contributions-light.svg": render_svg(result, "light"),
        "contributions-dark.svg": render_svg(result, "dark"),
    }
    for name, content in files.items():
        _atomic_write(output_dir / name, content)


def _header_lines(result: AggregateResult) -> list[str]:
    lines = []
    for account in result.accounts:
        note = "includes private counts" if account.includes_private_counts else "visible profile counts"
        lines.append(f"{account.label} contributions: {account.total:,} ({note})")
    lines.append(
        f"Combined: {result.total:,}    Active days: {result.active_days}    "
        f"Current streak: {_days(result.current_streak)}    "
        f"Longest streak: {_days(result.longest_streak)}"
    )
    lines.append(f"{_format_date(result.start_date)} – {_format_date(result.end_date)}")
    return lines


def _levels(result: AggregateResult) -> dict[str, int]:
    positive = [
        day.count
        for week in result.weeks
        for day in week
        if day is not None and day.count > 0
    ]
    levels: dict[str, int] = {}
    for week in result.weeks:
        for day in week:
            if day is None:
                continue
            levels[day.date] = _intensity(day.count, positive)
    return levels


def _intensity(count: int, positive: list[int]) -> int:
    if count <= 0 or not positive:
        return 0
    rank = sum(1 for value in positive if value <= count) / len(positive)
    if rank <= 0.25:
        return 1
    if rank <= 0.5:
        return 2
    if rank <= 0.75:
        return 3
    return 4


def _tooltip(day: DayTotal) -> str:
    noun = "contribution" if day.count == 1 else "contributions"
    details = ", ".join(f"{label} {count}" for label, count in day.by_account)
    return f"{day.date}: {day.count} {noun} ({details})"


def _append_legend(parts: list[str], layout: Layout, colors: dict) -> None:
    legend_y = layout.grid_top + layout.grid_height + 16
    squares = 5 * CELL + 4 * GAP
    legend_width = 34 + squares + 36
    legend_x = layout.width - PAD - legend_width
    parts.append(
        f'<text x="{legend_x}" y="{legend_y + 9}" font-size="11" fill="{colors["muted"]}">Less</text>'
    )
    square_x = legend_x + 34
    for level, color in enumerate(colors["levels"]):
        parts.append(
            f'<rect x="{square_x + level * (CELL + GAP)}" y="{legend_y}" width="{CELL}" height="{CELL}" '
            f'rx="2" fill="{color}"/>'
        )
    more_x = square_x + squares + 8
    parts.append(
        f'<text x="{more_x}" y="{legend_y + 9}" font-size="11" fill="{colors["muted"]}">More</text>'
    )


def _days(count: int) -> str:
    return "1 day" if count == 1 else f"{count} days"


def _format_date(value: str) -> str:
    current = date.fromisoformat(value)
    return current.strftime("%b %d, %Y").replace(" 0", " ")


def _escape(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _atomic_write(path: Path, content: str) -> None:
    if path.exists() and path.read_text(encoding="utf-8") == content:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(content, encoding="utf-8", newline="\n")
    os.replace(temporary, path)
