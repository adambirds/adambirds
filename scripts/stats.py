"""Render the README stats cards in assets/ from the GitHub API.

Usage: python3 scripts/stats.py [activity] [totals]

"activity" renders the contribution card using GITHUB_TOKEN. "totals" renders
the overview and languages cards. Those cover private repositories too, so it
also needs a token per owner in TOKEN_<OWNER>, for example
TOKEN_ADB_SOFTWARE_SOLUTIONS, that can read repository metadata and pull
requests.

Nothing is written unless every request succeeds, so a failed run leaves the
previous cards in place. Never print repository names: the logs are public.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from html import escape
from pathlib import Path
from typing import Any

LOGIN = "adambirds"
OWNERS = ("adambirds", "adb-software-solutions", "switchonyourcode")
# Left out of the language figures: a third-party theme, and older copies of code
# that now lives in a single repository.
EXCLUDED_REPOS = {
    "adambirds/hyper-react-theme-ts",
    "adb-software-solutions/fliplytics-admin",
    "adb-software-solutions/fliplytics-frontend",
    "adb-software-solutions/fliplytics-website",
}
TOP_LANGUAGES = 6
ATTEMPTS = 4
OUTPUT = Path(__file__).resolve().parent.parent / "assets"
FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI','Noto Sans',Helvetica,Arial,sans-serif"


@dataclass(frozen=True)
class Theme:
    name: str
    surface: str
    border: str
    ink: str
    muted: str
    grid: str
    accent: str


THEMES = (
    Theme("light", "#ffffff", "#d1d9e0", "#1f2328", "#59636e", "#e6eaef", "#0891b2"),
    Theme("dark", "#0d1117", "#3d444d", "#f0f6fc", "#9198a1", "#262c36", "#0ea5c6"),
)


@dataclass(frozen=True)
class Streak:
    length: int
    start: date | None
    end: date | None


@dataclass(frozen=True)
class Totals:
    since: int
    contributions: int
    merged_prs: int
    repos: int
    stars: int
    followers: int
    languages: list[tuple[str, float]]


def call_api(path: str, token: str, body: dict[str, Any] | None = None) -> Any:
    request = urllib.request.Request(
        f"https://api.github.com/{path}",
        data=None if body is None else json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "profile-stats",
        },
    )
    for attempt in range(1, ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except OSError as error:
            rejected = isinstance(error, urllib.error.HTTPError) and error.code < 500
            if rejected or attempt == ATTEMPTS:
                raise
            time.sleep(2**attempt)
    raise AssertionError("unreachable")


def graphql(query: str, token: str, **variables: Any) -> dict[str, Any]:
    payload = call_api("graphql", token, {"query": query, "variables": variables})
    if payload.get("errors"):
        types = {error.get("type", "unknown") for error in payload["errors"]}
        raise RuntimeError(f"GitHub API error: {', '.join(sorted(types))}")
    return payload["data"]


def fetch_days(now: datetime, token: str) -> dict[date, int]:
    query = "query($login: String!) { user(login: $login) { contributionsCollection { contributionYears } } }"
    data = graphql(query, token, login=LOGIN)
    years = data["user"]["contributionsCollection"]["contributionYears"]
    fields = []
    for year in years:
        end = min(datetime(year, 12, 31, 23, 59, 59, tzinfo=UTC), now)
        fields.append(
            f'y{year}: contributionsCollection(from: "{year}-01-01T00:00:00Z", '
            f'to: "{end:%Y-%m-%dT%H:%M:%SZ}") {{ contributionCalendar {{ weeks {{ '
            "contributionDays { date contributionCount } } } }"
        )
    data = graphql(f'{{ user(login: "{LOGIN}") {{ {" ".join(fields)} }} }}', token)
    return {
        date.fromisoformat(day["date"]): day["contributionCount"]
        for collection in data["user"].values()
        for week in collection["contributionCalendar"]["weeks"]
        for day in week["contributionDays"]
        if day["date"] <= now.date().isoformat()
    }


def fetch_repos(owner: str, token: str) -> list[dict[str, Any]]:
    query = """
      query($owner: String!, $after: String) {
        repositoryOwner(login: $owner) {
          repositories(first: 100, after: $after, isFork: false, ownerAffiliations: OWNER) {
            pageInfo { hasNextPage endCursor }
            nodes { nameWithOwner isPrivate stargazerCount }
          }
        }
      }"""
    repos: list[dict[str, Any]] = []
    after = None
    while True:
        page = graphql(query, token, owner=owner, after=after)["repositoryOwner"]["repositories"]
        repos += page["nodes"]
        if not page["pageInfo"]["hasNextPage"]:
            return repos
        after = page["pageInfo"]["endCursor"]


def language_shares(repo_sizes: list[dict[str, int]]) -> list[tuple[str, float]]:
    sizes: dict[str, int] = {}
    for repo in repo_sizes:
        for name, size in repo.items():
            sizes[name] = sizes.get(name, 0) + size
    total = sum(sizes.values())
    ranked = sorted(sizes.items(), key=lambda item: item[1], reverse=True)
    return [(name, size / total) for name, size in ranked[:TOP_LANGUAGES]]


def owner_token(owner: str) -> str:
    return os.environ[f"TOKEN_{owner.upper().replace('-', '_')}"]


def count_merged_prs(scope: str, token: str) -> int:
    query = "query($q: String!) { search(query: $q, type: ISSUE, first: 1) { issueCount } }"
    search = f"author:{LOGIN} type:pr is:merged {scope}"
    count: int = graphql(query, token, q=search)["search"]["issueCount"]
    return count


def fetch_totals(days: dict[date, int], token: str) -> Totals:
    query = "query($login: String!) { user(login: $login) { followers { totalCount } } }"
    followers = graphql(query, token, login=LOGIN)["user"]["followers"]["totalCount"]
    # Everyone else's public repositories, then each owner's own ones.
    elsewhere = " ".join(f"-user:{owner}" for owner in OWNERS)
    merged_prs = count_merged_prs(f"is:public {elsewhere}", token)
    repos: list[dict[str, Any]] = []
    repo_sizes: list[dict[str, int]] = []
    for owner in OWNERS:
        private_token = owner_token(owner)
        merged_prs += count_merged_prs(f"user:{owner}", private_token)
        owned = fetch_repos(owner, private_token)
        repos += owned
        names = [repo["nameWithOwner"] for repo in owned]
        paths = [f"repos/{name}/languages" for name in names if name not in EXCLUDED_REPOS]
        with ThreadPoolExecutor(8) as pool:
            repo_sizes += pool.map(lambda path: call_api(path, private_token), paths)
    if not any(repo["isPrivate"] for repo in repos):
        raise RuntimeError("The owner tokens can't see any private repositories")
    return Totals(
        since=min(day for day, count in days.items() if count).year,
        contributions=sum(days.values()),
        merged_prs=merged_prs,
        repos=len(repos),
        stars=sum(repo["stargazerCount"] for repo in repos),
        followers=followers,
        languages=language_shares(repo_sizes),
    )


def streaks(days: dict[date, int], today: date) -> tuple[Streak, Streak]:
    """Return the current and longest streaks.

    A day without contributions only ends the current streak once it's over.
    """
    longest = Streak(0, None, None)
    length = 0
    current = Streak(0, None, None)
    for day in sorted(days):
        length = length + 1 if days[day] else 0
        if length:
            streak = Streak(length, day - timedelta(days=length - 1), day)
            if length > longest.length:
                longest = streak
            if day >= today - timedelta(days=1):
                current = streak
    return current, longest


def weekly_totals(days: dict[date, int], today: date) -> list[tuple[date, int]]:
    """Return 52 totals for the seven-day periods ending today."""
    weeks = []
    for index in range(51, -1, -1):
        start = today - timedelta(days=index * 7 + 6)
        weeks.append((start, sum(days.get(start + timedelta(days=i), 0) for i in range(7))))
    return weeks


def axis_step(maximum: int) -> int:
    """Return a round step that covers maximum in at most four intervals."""
    magnitude = 1
    while True:
        for factor in (1, 2, 5):
            if factor * magnitude * 4 >= maximum:
                return factor * magnitude
        magnitude *= 10


def format_day(day: date) -> str:
    return f"{day.day} {day:%b %Y}"


def text(
    x: float, y: float, value: str, colour: str, size: int = 14, weight: int = 400,
    anchor: str = "start",
) -> str:
    return (
        f'<text x="{x:g}" y="{y:g}" fill="{colour}" font-size="{size}" '
        f'font-weight="{weight}" text-anchor="{anchor}">{escape(value)}</text>'
    )


def card(width: int, height: int, title: str, description: str, theme: Theme, body: list[str]) -> str:
    return "\n".join(
        [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}" role="img" font-family="{FONT}">',
            f"<title>{escape(title)}</title>",
            f"<desc>{escape(description)}</desc>",
            f'<rect x=".5" y=".5" width="{width - 1}" height="{height - 1}" rx="8" '
            f'fill="{theme.surface}" stroke="{theme.border}"/>',
            text(24, 36, title, theme.ink, 16, 600),
            *body,
            "</svg>\n",
        ]
    )


def activity_card(days: dict[date, int], today: date, theme: Theme) -> str:
    current, longest = streaks(days, today)
    weeks = weekly_totals(days, today)
    last_year = sum(total for _, total in weeks)

    def period(streak: Streak) -> str:
        if streak.start is None or streak.end is None:
            return "No contributions yet"
        return f"{format_day(streak.start)} – {format_day(streak.end)}"

    def plural(streak: Streak) -> str:
        return f"{streak.length:,} day{'' if streak.length == 1 else 's'}"

    figures = (
        ("Last 52 weeks", f"{last_year:,}", "contributions"),
        ("Current streak", plural(current), period(current)),
        ("Longest streak", plural(longest), period(longest)),
    )
    body = []
    for index, (label, value, note) in enumerate(figures):
        x = 24 + index * 270
        body += [
            text(x, 70, label, theme.muted),
            text(x, 104, value, theme.ink, 30, 600),
            text(x, 126, note, theme.muted, 13),
        ]

    left, right, top, base = 64, 806, 182, 302
    step = axis_step(max(1, max(total for _, total in weeks)))
    peak = max(total for _, total in weeks)
    intervals = max(1, -(-peak // step))
    scale = (base - top) / (step * intervals)
    body.append(text(24, 160, "Contributions per week", theme.muted, 13))
    for tick in range(intervals + 1):
        y = base - tick * step * scale
        body.append(
            f'<path d="M{left} {y:g}H{right}" stroke="{theme.border if tick == 0 else theme.grid}"/>'
        )
        body.append(text(left - 10, y + 4, f"{tick * step:,}", theme.muted, 12, anchor="end"))
    slot = (right - left) / len(weeks)
    bar = slot - 4
    month = weeks[0][0].month
    for index, (start, total) in enumerate(weeks):
        x = left + index * slot + 2
        if start.month != month:
            month = start.month
            body.append(text(x, base + 20, f"{start:%b}", theme.muted, 12))
        if total:
            height = max(2, total * scale)
            radius = min(4, height)
            body.append(
                f'<path fill="{theme.accent}" d="M{x:.1f} {base}v-{height - radius:.1f}'
                f"q0-{radius:.1f} {radius:.1f}-{radius:.1f}h{bar - 2 * radius:.1f}"
                f'q{radius:.1f} 0 {radius:.1f} {radius:.1f}v{height - radius:.1f}z"/>'
            )
    description = "; ".join(f"{label}: {value} ({note})" for label, value, note in figures)
    return card(830, 342, "Contribution activity", description, theme, body)


def overview_card(totals: Totals, theme: Theme) -> str:
    rows = (
        (f"Contributions since {totals.since}", totals.contributions),
        ("Pull requests merged", totals.merged_prs),
        ("Repositories, public and private", totals.repos),
        ("Stars earned", totals.stars),
        ("Followers", totals.followers),
    )
    body = []
    for index, (label, value) in enumerate(rows):
        y = 76 + index * 34
        body += [
            text(24, y, label, theme.muted, 15),
            text(381, y, f"{value:,}", theme.ink, 17, 600, "end"),
        ]
        if index:
            body.append(f'<path d="M24 {y - 22}H381" stroke="{theme.grid}"/>')
    description = "; ".join(f"{label}: {value:,}" for label, value in rows)
    return card(405, 240, "GitHub overview", description, theme, body)


def languages_card(languages: list[tuple[str, float]], theme: Theme) -> str:
    body = [text(24, 58, "By code size, across public and private repositories", theme.muted, 13)]
    largest = languages[0][1]
    for index, (name, share) in enumerate(languages):
        y = 86 + index * 25
        width = max(3, 180 * share / largest)
        radius = min(4, width)
        body += [
            text(24, y, name, theme.ink),
            f'<path fill="{theme.accent}" d="M130 {y - 10}h{width - radius:.1f}'
            f"q{radius:.1f} 0 {radius:.1f} {radius:.1f}v{10 - 2 * radius:.1f}"
            f'q0 {radius:.1f}-{radius:.1f} {radius:.1f}h-{width - radius:.1f}z"/>',
            text(130 + width + 10, y, f"{share:.1%}", theme.muted),
        ]
    description = "; ".join(f"{name}: {share:.1%}" for name, share in languages)
    return card(405, 240, "Most used languages", description, theme, body)


def main() -> None:
    wanted = sys.argv[1:] or ["activity", "totals"]
    now = datetime.now(UTC)
    token = os.environ["GITHUB_TOKEN"]
    days = fetch_days(now, token)
    if not any(days.values()):
        raise RuntimeError("GitHub returned no contributions")
    rendered: dict[str, str] = {}
    if "activity" in wanted:
        for theme in THEMES:
            rendered[f"activity-{theme.name}.svg"] = activity_card(days, now.date(), theme)
    if "totals" in wanted:
        totals = fetch_totals(days, token)
        for theme in THEMES:
            rendered[f"overview-{theme.name}.svg"] = overview_card(totals, theme)
            rendered[f"languages-{theme.name}.svg"] = languages_card(totals.languages, theme)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for filename, svg in rendered.items():
        (OUTPUT / filename).write_text(svg)
    print(f"Wrote {len(rendered)} cards")


if __name__ == "__main__":
    main()
