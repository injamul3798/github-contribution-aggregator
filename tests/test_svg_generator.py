"""Tests for the contribution heatmap SVG."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import date, timedelta

from scripts.aggregate_contributions import AccountTotal, AggregateResult, DayTotal
from scripts.generate_svg import (
    day_origin,
    layout_for,
    render_readme_section,
    render_svg,
    replace_marked_section,
    write_assets,
)


def sample_result() -> AggregateResult:
    start = date(2024, 2, 25)
    weeks = []
    flat: list[DayTotal] = []
    for week_index in range(8):
        slots: list[DayTotal | None] = []
        for weekday in range(7):
            current = start + timedelta(days=week_index * 7 + weekday)
            count = 0 if weekday == 0 else weekday * 3
            day = DayTotal(current.isoformat(), weekday, count, (("Personal", count), ("R&D", 0)))
            slots.append(day)
            flat.append(day)
        weeks.append(tuple(slots))
    total = sum(day.count for day in flat)
    return AggregateResult(
        accounts=(
            AccountTotal("injamul3798", "Personal", total, True),
            AccountTotal("injamul01-rf", "R&D", 0, False),
        ),
        weeks=tuple(weeks),
        total=total,
        active_days=sum(1 for day in flat if day.count > 0),
        current_streak=6,
        longest_streak=6,
        start_date=flat[0].date,
        end_date=flat[-1].date,
    )


def test_svg_contains_graph_details_for_both_themes() -> None:
    result = sample_result()
    light = render_svg(result, "light")
    dark = render_svg(result, "dark")
    assert light == render_svg(result, "light")
    assert 'fill="#ffffff"' in light
    assert 'fill="#0d1117"' in dark
    assert "#0d1117" not in light
    assert "#ffffff" not in dark
    assert "#40c463" in light
    assert "#39d353" in dark
    assert "Personal" in light
    assert f">{result.total:,}<" in light
    assert "Current streak" in light
    assert "Mon" in light and "Wed" in light and "Fri" in light
    assert ">Sun<" not in light
    assert "Feb" in light and "Apr" in light
    assert "Less" in light and "More" in light
    assert "R&amp;D" in light
    assert "Repository names are not shown." in light
    values = [element for element in ET.fromstring(light).iter(f"{SVG}text") if element.attrib.get("data-role") == "stat-value"]
    labels = [element for element in ET.fromstring(light).iter(f"{SVG}text") if element.attrib.get("data-role") == "stat-label"]
    assert values and labels
    assert int(labels[0].attrib["y"]) - int(values[0].attrib["y"]) >= 24
    ET.fromstring(light)
    ET.fromstring(dark)


SVG = "{http://www.w3.org/2000/svg}"


def _rects(svg: str):
    return [element for element in ET.fromstring(svg).iter(f"{SVG}rect")]


def test_day_cells_follow_weekday_rows() -> None:
    result = sample_result()
    layout = layout_for(result)
    rects = _rects(render_svg(result, "light"))
    leap = next(rect for rect in rects if rect.attrib.get("data-date") == "2024-02-29")
    expected_x, expected_y = day_origin(0, 4, layout.grid_left, layout.grid_top)
    assert leap.attrib["x"] == str(expected_x)
    assert leap.attrib["y"] == str(expected_y)
    assert leap.attrib["data-weekday"] == "4"
    day_cells = [rect for rect in rects if "data-date" in rect.attrib]
    assert len(day_cells) == 56


def test_zero_calendar_still_draws_cells() -> None:
    day = DayTotal("2026-01-04", 0, 0, (("Personal", 0),))
    result = AggregateResult(
        accounts=(AccountTotal("injamul3798", "Personal", 0, False),),
        weeks=((day, None, None, None, None, None, None),),
        total=0,
        active_days=0,
        current_streak=0,
        longest_streak=0,
        start_date=day.date,
        end_date=day.date,
    )
    cell = next(rect for rect in _rects(render_svg(result, "dark")) if rect.attrib.get("data-date") == day.date)
    assert cell.attrib["fill"] == "#161b22"
    assert cell.attrib["data-level"] == "0"


def test_readme_section_and_markers(tmp_path) -> None:
    result = sample_result()
    section = render_readme_section(result)
    assert "contributions-light.svg" in section
    assert "assets/contributions-dark.svg" in section
    assert replace_marked_section("no markers", section) is None
    document = "Intro\n<!-- COMBINED_CONTRIBUTIONS:START -->\nold\n<!-- COMBINED_CONTRIBUTIONS:END -->\nTail\n"
    updated = replace_marked_section(document, section)
    assert updated is not None
    assert "old" not in updated
    assert updated.startswith("Intro\n")
    assert updated.endswith("Tail\n")
    write_assets(result, tmp_path)
    assert (tmp_path / "contributions-light.svg").exists()
    assert (tmp_path / "contributions-dark.svg").exists()
