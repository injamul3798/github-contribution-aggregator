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
PAD = 32
LABEL_WIDTH = 40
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
        "line": "#d0d7de",
        "accent": "#1a7f37",
        "levels": ("#ebedf0", "#9be9a8", "#40c463", "#30a14e", "#216e39"),
    },
    "dark": {
        "background": "#0d1117",
        "text": "#e6edf3",
        "muted": "#8b949e",
        "line": "#30363d",
        "accent": "#3fb950",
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
    title_y: int
    number_y: int
    label_y: int
    rule_y: int
    legend_y: int
    footer_y: int
    stat_centers: tuple[int, ...]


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
            f'<rect x="0.5" y="0.5" width="{layout.width - 1}" height="{layout.height - 1}" rx="12" '
            f'fill="{colors["background"]}" stroke="{colors["line"]}"/>'
        ),
        (
            f'<text x="{PAD}" y="{layout.title_y}" font-size="18" font-weight="600" '
            f'fill="{colors["text"]}">Combined GitHub Contributions</text>'
        ),
        (
            f'<text x="{layout.width - PAD}" y="{layout.title_y}" text-anchor="end" font-size="13" '
            f'fill="{colors["muted"]}">{_escape(_format_date(result.start_date))} – '
            f"{_escape(_format_date(result.end_date))}</text>"
        ),
    ]

    for index, (value, label, emphasize) in enumerate(_stats(result)):
        center = layout.stat_centers[index]
        value_fill = colors["accent"] if emphasize else colors["text"]
        parts.append(
            f'<text x="{center}" y="{layout.number_y}" text-anchor="middle" font-size="22" '
            f'font-weight="600" fill="{value_fill}" data-role="stat-value">{_escape(value)}</text>'
        )
        parts.append(
            f'<text x="{center}" y="{layout.label_y}" text-anchor="middle" font-size="12" '
            f'fill="{colors["muted"]}" data-role="stat-label">{_escape(label)}</text>'
        )

    parts.append(
        f'<line x1="{PAD}" y1="{layout.rule_y}" x2="{layout.width - PAD}" y2="{layout.rule_y}" '
        f'stroke="{colors["line"]}" stroke-width="1"/>'
    )

    for index, label in labels:
        x = layout.grid_left + index * (CELL + GAP)
        y = layout.grid_top - 16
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
    parts.append(
        f'<text x="{PAD}" y="{layout.footer_y}" font-size="12" fill="{colors["muted"]}">'
        "Includes private contribution counts. Repository names are not shown."
        "</text>"
    )
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def layout_for(result: AggregateResult) -> Layout:
    week_count = max(1, len(result.weeks))
    grid_width = week_count * CELL + max(0, week_count - 1) * GAP
    grid_height = 7 * CELL + 6 * GAP
    width = max(PAD + LABEL_WIDTH + grid_width + PAD, 860)
    title_y = 46
    number_y = 96
    label_y = 126
    rule_y = 156
    grid_top = 196
    legend_y = grid_top + grid_height + 28
    footer_y = legend_y + 36
    height = footer_y + 28
    centers = _stat_centers(len(_stats(result)), width)
    return Layout(
        width,
        height,
        PAD + LABEL_WIDTH,
        grid_top,
        grid_height,
        title_y,
        number_y,
        label_y,
        rule_y,
        legend_y,
        footer_y,
        centers,
    )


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
    del result
    return "\n".join(
        [
            "<picture>",
            '  <source media="(prefers-color-scheme: dark)" srcset="assets/contributions-dark.svg" />',
            '  <img alt="Combined GitHub contribution graph" src="assets/contributions-light.svg" width="100%" />',
            "</picture>",
            "",
        ]
    )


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


def _stats(result: AggregateResult) -> list[tuple[str, str, bool]]:
    stats = [(f"{account.total:,}", account.label, False) for account in result.accounts]
    stats.append((f"{result.total:,}", "Combined", True))
    stats.append((f"{result.active_days:,}", "Active days", False))
    stats.append((str(result.current_streak), "Current streak", False))
    stats.append((str(result.longest_streak), "Longest streak", False))
    return stats


def _stat_centers(count: int, width: int) -> tuple[int, ...]:
    if count <= 0:
        return ()
    span = width - (2 * PAD)
    return tuple(int(PAD + (span * (index + 0.5) / count)) for index in range(count))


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
    legend_y = layout.legend_y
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
