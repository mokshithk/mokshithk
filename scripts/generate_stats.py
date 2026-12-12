from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import urllib.request
from xml.sax.saxutils import escape

ROOT_DIR = Path(__file__).resolve().parent.parent

RAMP = ".:+#@"
LEVEL_MAP = {
    "NONE": 0,
    "FIRST_QUARTILE": 1,
    "SECOND_QUARTILE": 2,
    "THIRD_QUARTILE": 3,
    "FOURTH_QUARTILE": 4,
}


def run_query(token, query, variables):
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": query, "variables": variables}).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "profile-updater",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        payload = json.loads(resp.read().decode("utf-8"))

    if payload.get("errors"):
        raise RuntimeError(f"GitHub GraphQL error: {payload['errors']}")
    user = payload.get("data", {}).get("user")
    if user is None:
        raise RuntimeError("GitHub GraphQL returned no user data")
    return user["contributionsCollection"]["contributionCalendar"]


def fetch_graphql_calendar(token, login, date_from, date_to):
    query = """
    query($login: String!, $from: DateTime!, $to: DateTime!) {
      user(login: $login) {
        contributionsCollection(from: $from, to: $to) {
          contributionCalendar {
            totalContributions
            weeks {
              contributionDays {
                contributionCount
                contributionLevel
                weekday
                date
              }
            }
          }
        }
      }
    }
    """
    return run_query(token, query, {"login": login, "from": date_from, "to": date_to})


def fetch_public_calendar(login, now):
    url = f"https://github.com/users/{login}/contributions"
    req = urllib.request.Request(url, headers={"User-Agent": "profile-updater"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        html = resp.read().decode("utf-8")

    tips = dict(
        re.findall(
            r'for="(contribution-day-component-\d+-\d+)"[^>]*>([^<]+)</tool-tip>',
            html,
        )
    )

    today_str = now.strftime("%Y-%m-%d")
    start_str = (now - timedelta(days=364)).strftime("%Y-%m-%d")
    days = []
    for tag in re.findall(r"<td[^>]*ContributionCalendar-day[^>]*>", html):
        m_date = re.search(r'data-date="(\d{4}-\d{2}-\d{2})"', tag)
        m_id = re.search(r'id="(contribution-day-component-(\d+)-(\d+))"', tag)
        m_lvl = re.search(r'data-level="(\d)"', tag)
        if not m_date or not m_id:
            continue
        date_str = m_date.group(1)
        if not (start_str <= date_str <= today_str):
            continue
        cid = m_id.group(1)
        weekday = int(m_id.group(2))
        tip = tips.get(cid, "")
        m_cnt = re.search(r"(\d+)\s+contribution", tip)
        count = int(m_cnt.group(1)) if m_cnt else 0
        level = int(m_lvl.group(1)) if m_lvl else _count_to_level(count)
        days.append(
            {
                "date": date_str,
                "weekday": weekday,
                "contributionCount": count,
                "level": level,
            }
        )

    if not days:
        raise RuntimeError(f"Could not parse public contributions for {login}")

    days.sort(key=lambda d: d["date"])
    weeks = []
    current_week = []
    for d in days:
        if d["weekday"] == 0 and current_week:
            weeks.append({"contributionDays": current_week})
            current_week = []
        current_week.append(d)
    if current_week:
        weeks.append({"contributionDays": current_week})

    return {
        "totalContributions": sum(d["contributionCount"] for d in days),
        "weeks": weeks,
    }


def _count_to_level(count):
    if count <= 0:
        return 0
    if count == 1:
        return 1
    if count <= 3:
        return 2
    if count <= 6:
        return 3
    return 4


def _day_level(day):
    if "level" in day:
        return max(0, min(4, int(day["level"])))
    lvl = day.get("contributionLevel")
    if lvl in LEVEL_MAP:
        return LEVEL_MAP[lvl]
    return _count_to_level(day.get("contributionCount", 0))


def calculate_streak(days):
    longest = 0
    running = 0
    for d in days:
        if d["contributionCount"] > 0:
            running += 1
            if running > longest:
                longest = running
        else:
            running = 0

    # Keep active streak intact if today has 0 commits so far (e.g. early morning cron)
    idx = len(days) - 1
    if idx >= 0 and days[idx]["contributionCount"] == 0:
        idx -= 1
    current = 0
    while idx >= 0 and days[idx]["contributionCount"] > 0:
        current += 1
        idx -= 1
    return current, longest


def _plural_days(n):
    return f"{n} {'day' if n == 1 else 'days'}"


def render_year_svg(weeks):
    cell_w = 12
    cell_h = 14
    pad_x = 4
    top_y = 14
    cols = max(1, len(weeks))
    svg_w = pad_x * 2 + cols * cell_w
    svg_h = top_y + 7 * cell_h + 18

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" xml:space="preserve" viewBox="0 0 {svg_w} {svg_h}" width="{svg_w}" height="{svg_h}">',
        "  <style>",
        "    text { font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; font-size: 11px; white-space: pre; }",
        "    .lbl { font-size: 9px; fill: #57606a; }",
        "    .l0 { fill: #d0d7de; }",
        "    .l1 { fill: #6e7781; }",
        "    .l2 { fill: #57606a; }",
        "    .l3 { fill: #24292f; }",
        "    .l4 { fill: #1f2328; font-weight: 700; }",
        "    @media (prefers-color-scheme: dark) {",
        "      .lbl { fill: #8b949e; }",
        "      .l0 { fill: #30363d; }",
        "      .l1 { fill: #6e7681; }",
        "      .l2 { fill: #8b949e; }",
        "      .l3 { fill: #c9d1d9; }",
        "      .l4 { fill: #f0f6fc; font-weight: 700; }",
        "    }",
        "  </style>",
    ]

    last_month = None
    last_label_col = -10
    for col, week in enumerate(weeks):
        days = week.get("contributionDays", [])
        if not days:
            continue
        first_date = days[0].get("date")
        if first_date:
            month_name = datetime.strptime(first_date, "%Y-%m-%d").strftime("%b")
            if month_name != last_month and col < cols - 1 and (col - last_label_col) >= 3:
                mx = pad_x + col * cell_w
                lines.append(f'  <text x="{mx}" y="9" class="lbl">{escape(month_name)}</text>')
                last_month = month_name
                last_label_col = col

        for idx, d in enumerate(days):
            row = d.get("weekday", idx)
            lvl = _day_level(d)
            ch = RAMP[lvl]
            x = pad_x + col * cell_w + cell_w // 2
            y = top_y + row * cell_h + 11
            lines.append(
                f'  <text x="{x}" y="{y}" text-anchor="middle" class="l{lvl}">{escape(ch)}</text>'
            )

    # Compact ramp legend at bottom right
    legend_y = top_y + 7 * cell_h + 13
    legend_x = svg_w - pad_x
    lines.append(
        f'  <text x="{legend_x}" y="{legend_y}" text-anchor="end" class="lbl">'
        'less <tspan class="l0">.</tspan> <tspan class="l1">:</tspan> '
        '<tspan class="l2">+</tspan> <tspan class="l3">#</tspan> '
        '<tspan class="l4">@</tspan> more</text>'
    )
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def render_stat_line_svg(label, value):
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" xml:space="preserve" viewBox="0 0 400 30" width="400" height="30">\n'
        "  <style>\n"
        "    text { font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; font-size: 13px; fill: #24292f; white-space: pre; }\n"
        "    .dim { fill: #57606a; }\n"
        "    @media (prefers-color-scheme: dark) { text { fill: #f0f6fc; } .dim { fill: #8b949e; } }\n"
        "  </style>\n"
        f'  <text x="0" y="20">{escape(label)}: <tspan class="dim">{escape(value)}</tspan></text>\n'
        "</svg>\n"
    )


def main():
    token = os.environ.get("GITHUB_TOKEN")
    login = os.environ.get("GH_LOGIN", "mokshithk")

    now = datetime.now(timezone.utc)
    date_to = now.replace(hour=23, minute=59, second=59, microsecond=0).isoformat()
    date_from = (now - timedelta(days=364)).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()

    if token:
        calendar = fetch_graphql_calendar(token, login, date_from, date_to)
    else:
        calendar = fetch_public_calendar(login, now)

    weeks = calendar["weeks"]
    days = [d for week in weeks for d in week["contributionDays"]]
    current, longest = calculate_streak(days)
    total = calendar["totalContributions"]

    (ROOT_DIR / "year.svg").write_text(render_year_svg(weeks), encoding="utf-8", newline="\n")
    (ROOT_DIR / "stats.svg").write_text(
        render_stat_line_svg("contributions", f"{total} in past year"),
        encoding="utf-8",
        newline="\n",
    )
    (ROOT_DIR / "streak.svg").write_text(
        render_stat_line_svg("streak", f"{_plural_days(current)} (longest: {longest})"),
        encoding="utf-8",
        newline="\n",
    )


if __name__ == "__main__":
    main()
    print("Generated stats SVGs successfully!")
