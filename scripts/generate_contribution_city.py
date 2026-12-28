"""Generate the self-hosted profile SVGs: header, 3D contribution city and streak strip.

Standard library only. GitHub renders README SVGs through <img>, where web fonts never load,
so every string is drawn from the glyph outlines in type_outlines.json instead of <text>.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from xml.sax.saxutils import escape

USERNAME = "amilasuranjith-dev"
TIMEZONE = "Asia/Colombo"
CONTRIB_API_URL = f"https://github-contributions-api.jogruber.de/v4/{USERNAME}?y=last"
STREAK_SVG_URL = (
    f"https://streak-stats.demolab.com/?user={USERNAME}"
    f"&theme=dark&hide_border=true&timezone=Asia%2FColombo"
)
OUTLINES_PATH = Path(__file__).resolve().parent / "type_outlines.json"
ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
HEADER_PATH = ASSETS_DIR / "header.svg"
OUTPUT_PATH = ASSETS_DIR / "contribution-city.svg"
STREAK_DARK_PATH = ASSETS_DIR / "streak-dark.svg"
STREAK_LIGHT_PATH = ASSETS_DIR / "streak-light.svg"

# Design tokens taken from amilasuranjith.me
SURFACE = "#050508"
PANEL = "#08090d"
HAIRLINE = "#22232a"
CONTOUR = "#1b1b1f"
ACCENT = "#ff6b00"
CREAM = "#eae0cc"
MUTED = "#9ca3af"

STREAK_THEMES = {
    "dark": {"panel": PANEL, "line": HAIRLINE, "number": CREAM, "accent": ACCENT, "muted": MUTED},
    "light": {
        "panel": "#ffffff",
        "line": "#d9d9de",
        "number": SURFACE,
        "accent": "#e05c00",
        "muted": "#52525b",
    },
}

# One-hue orange ramp as (top, left, right) faces per intensity tier; tier 0 is the empty day
TIER_FACES = (
    ("#1d1e25", "#16171c", "#101115"),
    ("#7a3300", "#5c2600", "#421c00"),
    ("#b84d00", "#8c3a00", "#632900"),
    (ACCENT, "#c25100", "#8a3a00"),
    ("#ffb27a", "#f08a42", "#b85e20"),
)

# Canvas layout
CANVAS_W = 860
HEADER_H = 300
CITY_H = 616
STREAK_H = 148
MARGIN = 24
CITY_SCALE = 1.3
CITY_X = 56.4
CITY_Y = 88.0

# Isometric grid geometry matching the 53x7 3D contribution city layout
ORIGIN_X = 67.8125
ORIGIN_Y = 41.42
STEP_X = 9.6875
STEP_Y = 5.5931
CUBE_SIZE = 8.72
BASE_HEIGHT = 2.6
MAX_HEIGHT = 74.18
MIN_ACTIVE_HEIGHT = 5.24
SCALE_Y = 1.15
RIM_DEPTH = 6.0


class Typesetter:
    """Set text as vector outlines, emitting each glyph once in <defs>."""

    faces = json.loads(OUTLINES_PATH.read_text(encoding="utf-8"))["faces"]

    def __init__(self) -> None:
        self.used: dict[str, str] = {}

    def width(self, face: str, text: str, size: float, tracking: float = 0.0) -> float:
        """Return the advance width in px, without tracking after the last glyph."""
        return self._layout(face, text, tracking)[1] * size / 1000

    def _layout(self, face: str, text: str, tracking: float) -> tuple[list[tuple[str, int]], float]:
        glyphs, kern = self.faces[face]["glyphs"], self.faces[face]["kern"]
        cursor, prev = 0.0, ""
        placed: list[tuple[str, int]] = []
        for char in text:
            char = char if char in glyphs else " "
            cursor += kern.get(prev + char, 0)
            placed.append((char, round(cursor)))
            cursor += glyphs[char][0] + tracking
            prev = char
        return placed, max(cursor - tracking, 0.0)

    def text(
        self,
        face: str,
        text: str,
        x: float,
        y: float,
        size: float,
        fill: str,
        anchor: str = "start",
        tracking: float = 0.0,
    ) -> str:
        """Render one line with its baseline at y. Tracking is in thousandths of an em."""
        placed, units = self._layout(face, text, tracking)
        scale = size / 1000
        x -= units * scale * {"start": 0.0, "middle": 0.5, "end": 1.0}[anchor]
        uses = []
        for char, offset in placed:
            outline = self.faces[face]["glyphs"][char][1]
            if not outline:
                continue
            glyph_id = f"{face[0]}{ord(char)}"
            self.used[glyph_id] = outline
            uses.append(f'<use href="#{glyph_id}" x="{offset}"/>')
        return (
            f'<g data-text="{escape(text, {chr(34): "&quot;"})}" fill="{fill}" '
            f'transform="translate({x:.2f} {y:.2f}) scale({scale:.5f})">{"".join(uses)}</g>'
        )

    def defs(self) -> str:
        """Return glyph definitions for everything set so far."""
        return "<defs>" + "".join(f'<path id="{k}" d="{v}"/>' for k, v in self.used.items()) + "</defs>"


def panel(x: float, y: float, w: float, h: float, fill: str = PANEL, line: str = HAIRLINE) -> str:
    """Square-cornered container with the portfolio's 1px hairline border."""
    return (
        f'<rect x="{x + 0.5}" y="{y + 0.5}" width="{w - 1}" height="{h - 1}" '
        f'fill="{fill}" stroke="{line}"/>'
    )


def corner_tick(x: float, y: float, size: float = 16, color: str = ACCENT) -> str:
    """Top-left accent bracket used on amilasuranjith.me cards."""
    return f'<path d="M{x + 1} {y + size}V{y + 1}H{x + size}" fill="none" stroke="{color}" stroke-width="2"/>'


def contour_lines(width: int, height: int, hills: list[tuple[float, ...]], levels: int = 13, cell: int = 20) -> str:
    """Trace topographic contours of a smooth height field with marching squares.

    Each hill is (center_x, center_y, radius_x, radius_y, angle_deg, weight) in canvas fractions
    of the width, so the terrain is deterministic and identical on every run.
    """
    cols, rows = width // cell + 3, height // cell + 3

    def elevation(px: float, py: float) -> float:
        total = 0.10 * math.sin(px / 170 + py / 260) + 0.06 * math.sin(py / 95 - px / 310)
        for cx, cy, rx, ry, angle, weight in hills:
            dx, dy = px / width - cx, (py - cy * height) / width
            cos_a, sin_a = math.cos(math.radians(angle)), math.sin(math.radians(angle))
            u, v = (dx * cos_a + dy * sin_a) / rx, (dy * cos_a - dx * sin_a) / ry
            total += weight * math.exp(-(u * u + v * v))
        return total

    grid = [[elevation((c - 1) * cell, (r - 1) * cell) for c in range(cols)] for r in range(rows)]
    low, high = min(map(min, grid)), max(map(max, grid))
    paths: list[str] = []

    for step in range(1, levels + 1):
        level = low + (high - low) * step / (levels + 1)
        links: dict[tuple, list[tuple]] = {}
        points: dict[tuple, tuple[float, float]] = {}

        def crossing(r0: int, c0: int, r1: int, c1: int) -> tuple | None:
            a, b = grid[r0][c0], grid[r1][c1]
            if (a > level) == (b > level):
                return None
            t = (level - a) / (b - a)
            key = (r0, c0, r1, c1)
            points[key] = ((c0 - 1 + (c1 - c0) * t) * cell, (r0 - 1 + (r1 - r0) * t) * cell)
            return key

        for r in range(rows - 1):
            for c in range(cols - 1):
                edges = (
                    crossing(r, c, r, c + 1),
                    crossing(r, c + 1, r + 1, c + 1),
                    crossing(r + 1, c, r + 1, c + 1),
                    crossing(r, c, r + 1, c),
                )
                hits = [e for e in edges if e]
                for a, b in zip(hits[::2], hits[1::2]):
                    links.setdefault(a, []).append(b)
                    links.setdefault(b, []).append(a)

        # Open lines start at the canvas edge; whatever is left afterwards is a closed loop
        starts = [k for k, v in links.items() if len(v) == 1] + list(links)
        seen: set[tuple] = set()
        for start in starts:
            if start in seen:
                continue
            chain, node = [], start
            while node is not None:
                seen.add(node)
                chain.append(points[node])
                node = next((n for n in links[node] if n not in seen), None)
            if len(chain) < 5:
                continue
            closed = len(links[start]) == 2
            paths.append(smooth_path(chain, closed))

    return f'<path d="{"".join(paths)}" fill="none" stroke="{CONTOUR}" stroke-width="1.1"/>'


def smooth_path(points: list[tuple[float, float]], closed: bool) -> str:
    """Convert a polyline to a quadratic B-spline path that passes through segment midpoints."""

    def fmt(x: float, y: float) -> str:
        return f"{x:.1f} {y:.1f}"

    def mid(a: tuple[float, float], b: tuple[float, float]) -> str:
        return fmt((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)

    if closed:
        ring = points + points[:1]
        body = "".join(f"Q{fmt(*b)} {mid(b, c)}" for b, c in zip(ring[1:], ring[2:] + ring[1:2]))
        return f"M{mid(ring[0], ring[1])}{body}Z"
    body = "".join(f"Q{fmt(*b)} {mid(b, c)}" for b, c in zip(points[1:], points[2:]))
    return f"M{fmt(*points[0])}{body}L{fmt(*points[-1])}"


def svg_document(width: int, height: int, title: str, desc: str, body: str) -> str:
    """Wrap markup in an accessible standalone SVG document."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-labelledby="title desc">\n'
        f'<title id="title">{escape(title)}</title>\n<desc id="desc">{escape(desc)}</desc>\n'
        f"{body}\n</svg>\n"
    )


def fetch_text(url: str, timeout: int = 15) -> str:
    """Fetch UTF-8 response body from a URL with a standard User-Agent."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "amilasuranjith-dev-profile-generator/1.0",
            "Accept": "application/json,image/svg+xml,*/*",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def fetch_contributions() -> tuple[int, list[dict]]:
    """Fetch last-year contribution calendar entries from GitHub Contributions API."""
    payload = json.loads(fetch_text(CONTRIB_API_URL))
    total_obj = payload.get("total", {})
    year_total = int(total_obj.get("lastYear", 0))
    contributions = payload.get("contributions", [])
    if not contributions:
        raise ValueError("Contribution calendar API returned empty contributions list.")
    if year_total == 0:
        year_total = sum(int(day.get("count", 0)) for day in contributions)
    return year_total, contributions


def format_streak_range(start_iso: str, end_iso: str) -> str:
    """Format a streak date range matching M j[, Y] style (omitting year if same as current year)."""
    start_d = dt.date.fromisoformat(start_iso)
    end_d = dt.date.fromisoformat(end_iso)
    cur_year = end_d.year

    def fmt(d: dt.date) -> str:
        base = d.strftime("%b %d").replace(" 0", " ")
        return f"{base}, {d.year}" if d.year != cur_year else base

    return fmt(start_d) if start_d == end_d else f"{fmt(start_d)} - {fmt(end_d)}"


def compute_streaks_from_calendar(contributions: list[dict]) -> tuple[int, str, int, str]:
    """Compute current and longest streak lengths and date ranges from ordered calendar entries."""
    longest = 0
    longest_start = contributions[0]["date"]
    longest_end = contributions[0]["date"]

    running = 0
    run_start = ""
    for day in contributions:
        if int(day.get("count", 0)) > 0:
            if running == 0:
                run_start = day["date"]
            running += 1
            if running >= longest:
                longest = running
                longest_start = run_start
                longest_end = day["date"]
        else:
            running = 0

    current = 0
    idx = len(contributions) - 1
    if idx >= 0 and int(contributions[idx].get("count", 0)) == 0:
        idx -= 1
    cur_end = contributions[idx]["date"] if idx >= 0 else contributions[-1]["date"]
    cur_start = cur_end
    while idx >= 0 and int(contributions[idx].get("count", 0)) > 0:
        cur_start = contributions[idx]["date"]
        current += 1
        idx -= 1

    longest_range = format_streak_range(longest_start, longest_end) if longest > 0 else "N/A"
    current_range = format_streak_range(cur_start, cur_end) if current > 0 else "N/A"
    return current, current_range, longest, longest_range


def fetch_streak_stats(
    contributions: list[dict], year_total: int
) -> tuple[int, str, int, str, int, str]:
    """Fetch all-time total, current streak, and longest streak, cross-checked against calendar."""
    cal_current, cal_cur_range, cal_longest, cal_long_range = compute_streaks_from_calendar(contributions)
    first_d = dt.date.fromisoformat(contributions[0]["date"])
    best_total = year_total
    best_total_range = f"{first_d.strftime('%b %d').replace(' 0', ' ')}, {first_d.year} - Present"
    best_current = cal_current
    best_cur_range = cal_cur_range
    best_longest = cal_longest
    best_long_range = cal_long_range

    num_patterns = {
        "total": r"Total Contributions big number.*?>\s*([0-9,]+)\s*</text>",
        "current": r"Current Streak big number.*?>\s*([0-9,]+)\s*</text>",
        "longest": r"Longest Streak big number.*?>\s*([0-9,]+)\s*</text>",
    }
    range_patterns = {
        "total_range": r"Total Contributions range.*?>\s*([^<]+?)\s*</text>",
        "current_range": r"Current Streak range.*?>\s*([^<]+?)\s*</text>",
        "longest_range": r"Longest Streak range.*?>\s*([^<]+?)\s*</text>",
    }

    for attempt in range(3):
        try:
            url = f"{STREAK_SVG_URL}&_cb={int(time.time())}-{attempt}"
            svg_text = fetch_text(url, timeout=15)
            numbers: dict[str, int] = {}
            ranges: dict[str, str] = {}
            for key, pattern in num_patterns.items():
                match = re.search(pattern, svg_text, re.DOTALL)
                if match:
                    numbers[key] = int(match.group(1).replace(",", ""))
            for key, pattern in range_patterns.items():
                match = re.search(pattern, svg_text, re.DOTALL)
                if match:
                    ranges[key] = match.group(1).strip()

            if len(numbers) == 3:
                if numbers["total"] > best_total:
                    best_total = numbers["total"]
                    if "total_range" in ranges:
                        best_total_range = ranges["total_range"]
                if numbers["current"] > best_current:
                    best_current = numbers["current"]
                    if "current_range" in ranges:
                        best_cur_range = ranges["current_range"]
                if numbers["longest"] > best_longest:
                    best_longest = numbers["longest"]
                    if "longest_range" in ranges:
                        best_long_range = ranges["longest_range"]
                if numbers["current"] >= cal_current and numbers["total"] >= year_total:
                    break
        except (urllib.error.URLError, TimeoutError, ValueError):
            continue

    return (
        best_total,
        best_total_range,
        best_current,
        best_cur_range,
        best_longest,
        best_long_range,
    )


def format_short_date(iso_date: str) -> str:
    """Convert YYYY-MM-DD into a compact display label like 'Aug 26'."""
    parsed = dt.date.fromisoformat(iso_date)
    return parsed.strftime("%b %d").replace(" 0", " ")


def format_short_year_date(iso_date: str) -> str:
    """Convert YYYY-MM-DD into a compact display label with 2-digit year like \"Nov 16 '26\"."""
    parsed = dt.date.fromisoformat(iso_date)
    return f"{parsed.strftime('%b %d').replace(' 0', ' ')} '{parsed.strftime('%y')}"


def determine_tier(count: int, max_count: int) -> int:
    """Map daily contribution count to a 5-level intensity tier (0..4)."""
    if count <= 0:
        return 0
    if count <= 3:
        return 1
    if count <= 8:
        return 2
    if count <= 19:
        return 3
    if max_count > 0 and count >= 20:
        return 4
    return 3


def compute_bar_height(count: int, max_count: int) -> float:
    """Compute proportional 3D isometric column height using log + linear blend."""
    if count <= 0 or max_count <= 0:
        return BASE_HEIGHT
    log_ratio = math.log1p(count) / math.log1p(max_count)
    lin_ratio = count / max_count
    height = BASE_HEIGHT + log_ratio * 42.0 + lin_ratio * 29.58
    height = max(MIN_ACTIVE_HEIGHT, min(MAX_HEIGHT, height))
    return round(height, 2)


def build_cubes_svg(contributions: list[dict], max_count: int) -> tuple[str, tuple[float, float, float, float]]:
    """Build all 3D isometric column SVG groups sorted back-to-front."""
    # Keep the last 366 days max (GitHub rolling year fits cleanly in 53x7)
    days = contributions[-366:]
    first_date = dt.date.fromisoformat(days[0]["date"])
    # Python weekday(): Mon=0..Sun=6 -> shift to Sun=0..Sat=6
    first_dow = (first_date.weekday() + 1) % 7

    cubes_markup: list[str] = []
    min_col, max_col = 999, -1
    min_row, max_row = 7, -1

    for day in days:
        cur_date = dt.date.fromisoformat(day["date"])
        offset = first_dow + (cur_date - first_date).days
        col = offset // 7
        row = offset % 7
        min_col = min(min_col, col)
        max_col = max(max_col, col)
        min_row = min(min_row, row)
        max_row = max(max_row, row)

        count = int(day.get("count", 0))
        tier = determine_tier(count, max_count)
        height = compute_bar_height(count, max_count)

        x = round(ORIGIN_X + (col - row) * STEP_X, 2)
        y_base = round(ORIGIN_Y + (col + row) * STEP_Y, 2)

        if count <= 0:
            cubes_markup.append(
                f'<g transform="translate({x} {y_base})">'
                f'<rect stroke="none" x="0" y="0" width="{CUBE_SIZE}" height="{CUBE_SIZE}" '
                f'transform="skewY(-30) skewX(40.89) scale(1 {SCALE_Y})" class="c-top-0"/>'
                f'<rect stroke="none" x="0" y="0" width="{CUBE_SIZE}" height="{BASE_HEIGHT}" '
                f'transform="skewY(30) scale(1 {SCALE_Y})" class="c-left-0"/>'
                f'<rect stroke="none" x="0" y="0" width="{CUBE_SIZE}" height="{BASE_HEIGHT}" '
                f'transform="translate(8.72 5.03) skewY(-30) scale(1 {SCALE_Y})" class="c-right-0"/>'
                f"</g>"
            )
        else:
            y_top = round(y_base - (height - BASE_HEIGHT) * SCALE_Y, 2)
            cubes_markup.append(
                f'<g transform="translate({x} {y_top})">'
                f'<animateTransform attributeName="transform" type="translate" '
                f'values="{x} {y_base};{x} {y_top}" dur="2.8s" '
                f'calcMode="spline" keySplines="0.22 1 0.36 1" repeatCount="1"/>'
                f'<rect stroke="none" x="0" y="0" width="{CUBE_SIZE}" height="{CUBE_SIZE}" '
                f'transform="skewY(-30) skewX(40.89) scale(1 {SCALE_Y})" class="c-top-{tier}"/>'
                f'<rect stroke="none" x="0" y="0" width="{CUBE_SIZE}" height="{height}" '
                f'transform="skewY(30) scale(1 {SCALE_Y})" class="c-left-{tier}">'
                f'<animate attributeName="height" values="{BASE_HEIGHT};{height}" dur="2.8s" '
                f'calcMode="spline" keySplines="0.22 1 0.36 1" repeatCount="1"/>'
                f"</rect>"
                f'<rect stroke="none" x="0" y="0" width="{CUBE_SIZE}" height="{height}" '
                f'transform="translate(8.72 5.03) skewY(-30) scale(1 {SCALE_Y})" class="c-right-{tier}">'
                f'<animate attributeName="height" values="{BASE_HEIGHT};{height}" dur="2.8s" '
                f'calcMode="spline" keySplines="0.22 1 0.36 1" repeatCount="1"/>'
                f"</rect>"
                f"</g>"
            )

    # Isometric platform corner coordinates (with slight outer padding)
    pad = 0.55
    c0, c1 = -pad, max_col + pad
    r0, r1 = -pad, 6 + pad

    def corner_point(c: float, r: float, dx: float = 0.0, dy: float = 0.0) -> tuple[float, float]:
        px = ORIGIN_X + (c - r) * STEP_X + dx
        py = ORIGIN_Y + (c + r) * STEP_Y + dy
        return round(px, 2), round(py, 2)

    top_pt = corner_point(c0, r0, 8.72, -5.03)
    right_pt = corner_point(c1, r0, 17.44, 0.0)
    bottom_pt = corner_point(c1, r1, 8.72, 5.03 + BASE_HEIGHT * SCALE_Y)
    left_pt = corner_point(c0, r1, 0.0, BASE_HEIGHT * SCALE_Y)

    return "".join(cubes_markup), (top_pt, right_pt, bottom_pt, left_pt)


def generate_header_svg() -> str:
    """Render the profile title banner."""
    type_ = Typesetter()
    center = CANVAS_W / 2
    text = "".join(
        (
            type_.text(
                "label", "FULL-STACK & AI ENGINEERING — PANADURA, SRI LANKA", center, 62, 12.5, MUTED, "middle", 200
            ),
            type_.text("display", "I’M AMILA", center, 157, 104, CREAM, "middle", -28),
            type_.text("serif", "SURANJITH", center, 245, 106, ACCENT, "middle", -4),
        )
    )
    hills = [(0.21, 0.58, 0.25, 0.15, -24, 1.0), (0.80, 0.34, 0.27, 0.12, -52, 0.95)]
    body = "\n".join(
        (
            type_.defs(),
            panel(0, 0, CANVAS_W, HEADER_H, SURFACE),
            f'<svg x="1" y="1" width="{CANVAS_W - 2}" height="{HEADER_H - 2}">'
            f"{contour_lines(CANVAS_W, HEADER_H, hills)}</svg>",
            corner_tick(0, 0),
            text,
        )
    )
    return svg_document(
        CANVAS_W, HEADER_H, "I'm Amila Suranjith", "Full-stack and AI engineering. Panadura, Sri Lanka.", body
    )


def generate_svg(
    year_total: int,
    contributions: list[dict],
    all_time_total: int,
    current_streak: int,
    longest_streak: int,
) -> str:
    """Assemble the complete 3D Isometric Contribution City SVG document."""

    # Metrics over the rolling calendar window
    window = contributions[-365:] if len(contributions) >= 365 else contributions
    active_days = sum(1 for d in window if int(d.get("count", 0)) > 0)
    consistency_pct = round((active_days / max(len(window), 1)) * 100)
    active_avg = round(year_total / max(active_days, 1), 1)

    busiest_day = max(contributions, key=lambda d: int(d.get("count", 0)))
    busiest_count = int(busiest_day.get("count", 0))
    busiest_date = format_short_date(busiest_day["date"])

    window_label = (
        f"{format_short_year_date(contributions[0]['date'])} – {format_short_year_date(contributions[-1]['date'])}"
    )
    updated_stamp = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).strftime("%b %d, %Y")

    cubes_svg, (top_pt, right_pt, bottom_pt, left_pt) = build_cubes_svg(contributions, busiest_count)

    def polygon(points: list[tuple[float, float]], fill: str) -> str:
        coords = " ".join(f"{px:.2f},{py:.2f}" for px, py in points)
        return f'<polygon points="{coords}" fill="{fill}" stroke="{HAIRLINE}" stroke-width="0.8"/>'

    def lowered(point: tuple[float, float]) -> tuple[float, float]:
        return point[0], point[1] + RIM_DEPTH

    platform = (
        polygon([left_pt, bottom_pt, lowered(bottom_pt), lowered(left_pt)], "#0f1015")
        + polygon([bottom_pt, right_pt, lowered(right_pt), lowered(bottom_pt)], "#0b0c10")
        + polygon([top_pt, right_pt, bottom_pt, left_pt], PANEL)
    )

    type_ = Typesetter()
    right = CANVAS_W - MARGIN

    # Headline: the year total and its caption share one 330px measure, right-aligned over the
    # empty corner behind the skyline (sized to clear even maximum-height columns)
    measure = 330
    total_text = f"{year_total:,}"
    total_size = min(130.0, 130.0 * measure / type_.width("display", total_text, 130, -40))
    caption_size = 42 * measure / type_.width("serif", "CONTRIBUTIONS", 42)
    headline = "".join(
        (
            type_.text("label", "LAST 365 DAYS", right - measure, 42, 11.5, ACCENT, tracking=160),
            type_.text("label", window_label, right, 42, 11.5, MUTED, "end", 30),
            type_.text("display", total_text, right, 147, total_size, CREAM, "end", -40),
            type_.text("serif", "CONTRIBUTIONS", right, 203, caption_size, ACCENT, "end"),
        )
    )

    # Intensity legend and all-time total
    legend_w, legend_h, legend_y = 246, 44, 217
    legend_x = right - legend_w
    split_x = legend_x + 152
    swatches = "".join(
        f'<rect x="{legend_x + 45 + i * 13}" y="{legend_y + 17}" width="10" height="10" fill="{faces[0]}"/>'
        for i, faces in enumerate(TIER_FACES)
    )
    legend = "".join(
        (
            panel(legend_x, legend_y, legend_w, legend_h),
            f'<path d="M{split_x + 0.5} {legend_y}v{legend_h}" stroke="{HAIRLINE}"/>',
            type_.text("label", "Less", legend_x + 14, legend_y + 26, 11.5, MUTED),
            swatches,
            type_.text("label", "More", legend_x + 115, legend_y + 26, 11.5, MUTED),
            type_.text("display", f"{all_time_total:,}", split_x + 47, legend_y + 21, 15, CREAM, "middle"),
            type_.text("label", "all time", split_x + 47, legend_y + 35, 10.5, MUTED, "middle"),
        )
    )

    # 2x2 stat grid in the empty corner in front of the skyline
    cell_w, cell_h, grid_y = 160, 84, 404
    stats = (
        ("ACTIVE DAYS", "display", str(active_days), CREAM, f"{consistency_pct}% of the year"),
        ("BUSIEST DAY", "display", str(busiest_count), CREAM, f"{busiest_date} peak"),
        ("CURRENT STREAK", "serif", str(current_streak), ACCENT, f"Longest {longest_streak} days"),
        ("DAILY INTENSITY", "display", f"{active_avg:.1f}", CREAM, "avg per active day"),
    )
    cells = [
        type_.text("label", "CONTRIBUTION CITY", MARGIN, 392, 11.5, ACCENT, tracking=160),
        type_.text("label", f"@{USERNAME}", MARGIN + 2 * cell_w, 392, 11.5, MUTED, "end"),
        panel(MARGIN, grid_y, 2 * cell_w, 2 * cell_h),
        f'<path d="M{MARGIN + cell_w}.5 {grid_y}v{2 * cell_h}M{MARGIN} {grid_y + cell_h}.5h{2 * cell_w}" '
        f'stroke="{HAIRLINE}"/>',
        corner_tick(MARGIN, grid_y, 14),
    ]
    for i, (label, face, value, color, note) in enumerate(stats):
        x, y = MARGIN + 16 + (i % 2) * cell_w, grid_y + (i // 2) * cell_h
        cells.append(type_.text("label", label, x, y + 24, 10.5, MUTED, tracking=90))
        cells.append(type_.text(face, value, x, y + 55, 34, color, tracking=-20))
        cells.append(type_.text("label", note, x, y + 72, 11.5, MUTED))
    footer = type_.text("label", f"Synced {updated_stamp} · {TIMEZONE}", MARGIN, 594, 11, MUTED)

    faces_css = "".join(
        f".c-top-{i}{{fill:{top}}}.c-left-{i}{{fill:{left}}}.c-right-{i}{{fill:{side}}}"
        for i, (top, left, side) in enumerate(TIER_FACES)
    )
    hills = [(0.16, 0.74, 0.30, 0.20, -28, 1.0), (0.80, 0.24, 0.32, 0.17, -40, 0.95)]
    body = "\n".join(
        (
            f"<style>{faces_css}</style>",
            type_.defs(),
            panel(0, 0, CANVAS_W, CITY_H, SURFACE),
            f'<svg x="1" y="1" width="{CANVAS_W - 2}" height="{CITY_H - 2}">'
            f"{contour_lines(CANVAS_W, CITY_H, hills, levels=15)}</svg>",
            corner_tick(0, 0),
            f'<g id="city" transform="translate({CITY_X} {CITY_Y}) scale({CITY_SCALE})">{platform}{cubes_svg}</g>',
            f'<g id="headline">{headline}</g>',
            f'<g id="legend">{legend}</g>',
            f'<g id="stats">{"".join(cells)}{footer}</g>',
        )
    )
    desc = (
        f"{year_total:,} contributions in the last 365 days ({window_label}), {all_time_total:,} all time. "
        f"{active_days} active days, busiest day {busiest_count} on {busiest_date}, current streak "
        f"{current_streak} days, longest {longest_streak} days, {active_avg:.1f} per active day."
    )
    return svg_document(CANVAS_W, CITY_H, "Amila Suranjith's contribution city", desc, body)


def generate_streak_svg(
    all_time_total: int,
    total_range: str,
    current_streak: int,
    current_range: str,
    longest_streak: int,
    longest_range: str,
    theme: str = "dark",
) -> str:
    """Render the three-cell streak strip for the chosen theme."""
    palette = STREAK_THEMES[theme]
    type_ = Typesetter()
    columns = (
        ("TOTAL CONTRIBUTIONS", "display", f"{all_time_total:,}", palette["number"], total_range),
        ("CURRENT STREAK", "serif", str(current_streak), palette["accent"], current_range),
        ("LONGEST STREAK", "display", str(longest_streak), palette["number"], longest_range),
    )
    cell_w = CANVAS_W / len(columns)
    parts = [panel(0, 0, CANVAS_W, STREAK_H, palette["panel"], palette["line"]), corner_tick(0, 0)]
    for i, (label, face, value, color, date_range) in enumerate(columns):
        x = i * cell_w
        if i:
            parts.append(f'<path d="M{round(x)}.5 0v{STREAK_H}" stroke="{palette["line"]}"/>')
        parts.append(type_.text("label", label, x + MARGIN, 38, 11.5, palette["muted"], tracking=140))
        parts.append(type_.text(face, value, x + MARGIN, 94, 56, color, tracking=-20))
        parts.append(type_.text("label", date_range, x + MARGIN, 122, 13, palette["muted"]))
    desc = (
        f"{all_time_total:,} total contributions ({total_range}). Current streak {current_streak} days "
        f"({current_range}). Longest streak {longest_streak} days ({longest_range})."
    )
    return svg_document(CANVAS_W, STREAK_H, "GitHub streak", desc, "\n".join([type_.defs(), *parts]))


def write_svg(path: Path, markup: str) -> None:
    """Write an SVG with LF endings so local and CI output match."""
    path.write_text(markup, encoding="utf-8", newline="\n")
    print(f"Generated {path} ({len(markup)} bytes)")


def main() -> None:
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    year_total, contributions = fetch_contributions()
    (
        all_time_total,
        total_range,
        current_streak,
        current_range,
        longest_streak,
        longest_range,
    ) = fetch_streak_stats(contributions, year_total)

    write_svg(HEADER_PATH, generate_header_svg())
    write_svg(
        OUTPUT_PATH,
        generate_svg(
            year_total=year_total,
            contributions=contributions,
            all_time_total=all_time_total,
            current_streak=current_streak,
            longest_streak=longest_streak,
        ),
    )
    for theme, out_path in (("dark", STREAK_DARK_PATH), ("light", STREAK_LIGHT_PATH)):
        write_svg(
            out_path,
            generate_streak_svg(
                all_time_total=all_time_total,
                total_range=total_range,
                current_streak=current_streak,
                current_range=current_range,
                longest_streak=longest_streak,
                longest_range=longest_range,
                theme=theme,
            ),
        )


if __name__ == "__main__":
    main()
