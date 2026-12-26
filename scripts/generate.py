"""Generate animated SVG cards for the profile README and refresh its activity feed.

Standard library only. Reads a token from GITHUB_TOKEN (the Actions token is enough,
since everything shown is public data).

    python scripts/generate.py --out dist --readme README.md
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import re
import sys
import urllib.request
from pathlib import Path

API = "https://api.github.com"
ROOT = Path(__file__).resolve().parent.parent

THEMES = {
    "dark": {
        "bg": "#0d1117", "border": "#30363d", "text": "#e6edf3", "muted": "#8b949e",
        "accent": "#38bdf8", "accent2": "#a78bfa", "track": "#21262d", "grid": "#161b22",
    },
    "light": {
        "bg": "#ffffff", "border": "#d0d7de", "text": "#1f2328", "muted": "#656d76",
        "accent": "#0369a1", "accent2": "#6d28d9", "track": "#eaeef2", "grid": "#f6f8fa",
    },
}
FONT = "font-family:'Segoe UI',Ubuntu,'Helvetica Neue',Sans-Serif"


# ---------------------------------------------------------------- GitHub API

def _request(url: str, data: dict | None = None):
    token = os.environ.get("GITHUB_TOKEN", "")
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "profile-readme-generator"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


QUERY = """
query($login: String!) {
  user(login: $login) {
    name
    followers { totalCount }
    repositories(ownerAffiliations: OWNER, isFork: false, privacy: PUBLIC, first: 100) {
      totalCount
      nodes {
        name description url stargazerCount forkCount pushedAt isEmpty
        primaryLanguage { name color }
        languages(first: 12, orderBy: {field: SIZE, direction: DESC}) {
          edges { size node { name color } }
        }
      }
    }
    contributionsCollection {
      totalCommitContributions
      totalPullRequestContributions
      totalIssueContributions
      contributionCalendar {
        totalContributions
        weeks { contributionDays { date contributionCount } }
      }
    }
  }
}
"""


def fetch_user(login: str) -> dict:
    res = _request(f"{API}/graphql", {"query": QUERY, "variables": {"login": login}})
    if res.get("errors"):
        raise SystemExit(f"GraphQL error: {res['errors']}")
    return res["data"]["user"]


def fetch_commit_dates(login: str, repos: list) -> list[dt.date]:
    """Author dates of the user's commits on the default branch of each own public repo."""
    dates = []
    for repo in repos:
        if repo.get("isEmpty"):
            continue
        for page in range(1, 11):
            try:
                batch = _request(f"{API}/repos/{login}/{repo['name']}/commits?author={login}&per_page=100&page={page}")
            except Exception as exc:
                print(f"warning: commits for {repo['name']}: {exc}", file=sys.stderr)
                break
            dates += [dt.date.fromisoformat(c["commit"]["author"]["date"][:10]) for c in batch]
            if len(batch) < 100:
                break
    return sorted(dates)


def fetch_events(login: str) -> list:
    try:
        return _request(f"{API}/users/{login}/events/public?per_page=60")
    except Exception as exc:  # the feed is a nice-to-have; never fail the run on it
        print(f"warning: could not load events: {exc}", file=sys.stderr)
        return []


# ---------------------------------------------------------------- helpers

def esc(text) -> str:
    return html.escape(str(text), quote=True)


def wrap(text: str, width: int, max_lines: int) -> list[str]:
    words, lines, line = text.split(), [], ""
    for word in words:
        if len(line) + len(word) + (1 if line else 0) <= width:
            line = f"{line} {word}".strip()
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][: width - 1].rstrip() + "…"
    return lines


def compact(n: int) -> str:
    return f"{n / 1000:.1f}k" if n >= 1000 else str(n)


def streaks(dates: list[dt.date], today: dt.date) -> tuple[int, int]:
    days = sorted(set(dates))
    longest = run = 0
    prev = None
    for d in days:
        run = run + 1 if prev and (d - prev).days == 1 else 1
        longest = max(longest, run)
        prev = d
    active, current = set(days), 0
    cursor = today if today in active else today - dt.timedelta(days=1)
    while cursor in active:
        current += 1
        cursor -= dt.timedelta(days=1)
    return current, longest


def month_keys(today: dt.date, n: int = 12) -> list[tuple[int, int]]:
    y, m, keys = today.year, today.month, []
    for _ in range(n):
        keys.append((y, m))
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return keys[::-1]


def svg(width: int, height: int, theme: dict, body: str, extra_css: str = "") -> str:
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img">
<style>
  text {{ {FONT}; fill: {theme['text']}; }}
  .muted {{ fill: {theme['muted']}; }}
  .title {{ font-size: 17px; font-weight: 600; fill: {theme['accent']}; }}
  .fade {{ opacity: 0; animation: fade .6s ease-out forwards; }}
  @keyframes fade {{ from {{ opacity: 0; transform: translateY(6px); }} to {{ opacity: 1; transform: none; }} }}
  {extra_css}
  @media (prefers-reduced-motion: reduce) {{ * {{ animation: none !important; opacity: 1 !important; }} }}
</style>
<rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="10" fill="{theme['bg']}" stroke="{theme['border']}"/>
{body}
</svg>
"""


# ---------------------------------------------------------------- cards

def stats_card(user: dict, commits: list[dt.date], theme: dict, today: dt.date) -> str:
    repos = user["repositories"]["nodes"]
    year_ago = today - dt.timedelta(days=365)
    current, longest = streaks(commits, today)
    rows = [
        ("Commits (all public repos)", len(commits)),
        ("Commits in the last year", sum(1 for d in commits if d > year_ago)),
        ("Contributions (last year)", user["contributionsCollection"]["contributionCalendar"]["totalContributions"]),
        ("Public repositories", user["repositories"]["totalCount"]),
        ("Stars earned", sum(r["stargazerCount"] for r in repos)),
        ("Followers", user["followers"]["totalCount"]),
    ]
    parts = ['<text x="25" y="36" class="title fade">GitHub at a glance</text>']
    for i, (label, value) in enumerate(rows):
        y = 70 + i * 26
        parts.append(
            f'<g class="fade" style="animation-delay:{0.15 + i * 0.12:.2f}s">'
            f'<circle cx="31" cy="{y - 5}" r="4" fill="{theme["accent2"] if i % 2 else theme["accent"]}"/>'
            f'<text x="45" y="{y}" font-size="14">{esc(label)}</text>'
            f'<text x="285" y="{y}" font-size="14" font-weight="700" text-anchor="end">{compact(value)}</text></g>'
        )
    # ring: months with commits out of the last 12
    keys = month_keys(today)
    active = len({(d.year, d.month) for d in commits} & set(keys))
    cx, cy, r = 385, 112, 48
    circ = 2 * 3.14159 * r
    parts.append(
        f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{theme["track"]}" stroke-width="9"/>'
        f'<circle class="ring" cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{theme["accent"]}" stroke-width="9" '
        f'stroke-linecap="round" stroke-dasharray="{circ:.1f}" stroke-dashoffset="{circ:.1f}" '
        f'transform="rotate(-90 {cx} {cy})" style="--off:{circ * (1 - active / 12):.1f}"/>'
        f'<text x="{cx}" y="{cy + 4}" font-size="28" font-weight="700" text-anchor="middle" class="fade" style="animation-delay:.8s">{active}<tspan font-size="15" class="muted">/12</tspan></text>'
        f'<text x="{cx}" y="{cy + 22}" font-size="11" text-anchor="middle" class="muted">active months</text>'
        f'<text x="{cx}" y="{cy + 78}" font-size="12" text-anchor="middle" class="muted fade" style="animation-delay:1s">Longest streak: {longest} day{"s" if longest != 1 else ""}</text>'
    )
    css = ".ring { animation: ring 1.4s ease-out .3s forwards; } @keyframes ring { to { stroke-dashoffset: var(--off); } }"
    return svg(480, 230, theme, "\n".join(parts), css)


def languages_card(user: dict, theme: dict, exclude: set[str]) -> str:
    totals: dict[str, list] = {}
    for repo in user["repositories"]["nodes"]:
        for edge in repo["languages"]["edges"]:
            name = edge["node"]["name"]
            if name in exclude:
                continue
            entry = totals.setdefault(name, [0, edge["node"]["color"] or theme["muted"]])
            entry[0] += edge["size"]
    top = sorted(totals.items(), key=lambda kv: kv[1][0], reverse=True)[:6]
    total = sum(v[0] for _, v in top) or 1
    parts = [f'<text x="25" y="36" class="title fade">Most used languages</text>']
    # stacked bar
    x = 25
    bar_w = 430
    parts.append(f'<rect x="25" y="52" width="{bar_w}" height="10" rx="5" fill="{theme["track"]}"/>')
    parts.append('<clipPath id="bar"><rect x="25" y="52" width="430" height="10" rx="5"/></clipPath><g clip-path="url(#bar)">')
    for i, (name, (size, color)) in enumerate(top):
        w = bar_w * size / total
        parts.append(
            f'<rect class="grow" x="{x:.1f}" y="52" width="{w:.1f}" height="10" fill="{color}" '
            f'style="animation-delay:{0.2 + i * 0.12:.2f}s"/>'
        )
        x += w
    parts.append("</g>")
    for i, (name, (size, color)) in enumerate(top):
        col, row = i % 2, i // 2
        lx, ly = 30 + col * 220, 92 + row * 30
        parts.append(
            f'<g class="fade" style="animation-delay:{0.5 + i * 0.1:.2f}s">'
            f'<circle cx="{lx}" cy="{ly - 4}" r="5" fill="{color}"/>'
            f'<text x="{lx + 12}" y="{ly}" font-size="13">{esc(name)}</text>'
            f'<text x="{lx + 190}" y="{ly}" font-size="13" text-anchor="end" class="muted">{100 * size / total:.1f}%</text></g>'
        )
    css = (".grow { transform-box: fill-box; transform-origin: left; transform: scaleX(0); "
           "animation: grow .8s ease-out forwards; } @keyframes grow { to { transform: scaleX(1); } }")
    return svg(480, 190, theme, "\n".join(parts), css)


def activity_card(commits: list[dt.date], theme: dict, today: dt.date) -> str:
    keys = month_keys(today)
    counts = {k: 0 for k in keys}
    for d in commits:
        if (d.year, d.month) in counts:
            counts[(d.year, d.month)] += 1
    totals = [counts[k] for k in keys]
    peak = max(totals) or 1
    w, h, left, top, chart_h = 980, 200, 30, 55, 105
    step = (w - 2 * left) / max(len(totals), 1)
    parts = [
        f'<text x="{left}" y="36" class="title fade">Commits per month · last 12 months</text>',
        f'<text x="{w - left}" y="36" font-size="12" text-anchor="end" class="muted fade">peak {peak} / month</text>',
    ]
    for g in range(4):
        gy = top + chart_h * g / 3
        parts.append(f'<line x1="{left}" x2="{w - left}" y1="{gy:.1f}" y2="{gy:.1f}" stroke="{theme["grid"]}"/>')
    for i, total in enumerate(totals):
        bh = max(chart_h * total / peak, 2)
        bx = left + i * step + step * 0.18
        color = theme["accent"] if i % 2 == 0 else theme["accent2"]
        parts.append(
            f'<rect class="bar" x="{bx:.1f}" y="{top + chart_h - bh:.1f}" width="{step * 0.64:.1f}" height="{bh:.1f}" '
            f'rx="3" fill="{color}" style="animation-delay:{i * 0.06:.2f}s"><title>{total} commits</title></rect>'
        )
        label = dt.date(keys[i][0], keys[i][1], 1).strftime("%b %y")
        parts.append(f'<text x="{bx + step * 0.32:.1f}" y="{top + chart_h + 20}" font-size="11" text-anchor="middle" class="muted">{label}</text>')
        if total:
            parts.append(f'<text x="{bx + step * 0.32:.1f}" y="{top + chart_h - bh - 6:.1f}" font-size="11" text-anchor="middle" class="fade" style="animation-delay:{0.6 + i * 0.06:.2f}s">{total}</text>')
    css = (".bar { transform-box: fill-box; transform-origin: bottom; transform: scaleY(0); "
           "animation: rise .7s cubic-bezier(.2,.8,.2,1) forwards; } @keyframes rise { to { transform: scaleY(1); } }")
    return svg(w, h, theme, "\n".join(parts), css)


def project_card(repo: dict, meta: dict, theme: dict) -> str:
    lang = repo.get("primaryLanguage") or {"name": "Mixed", "color": theme["muted"]}
    lines = wrap(meta.get("tagline") or repo.get("description") or "", 52, 3)
    updated = dt.datetime.fromisoformat(repo["pushedAt"].replace("Z", "+00:00")).strftime("%b %Y")
    parts = [
        f'<rect x="0.5" y="0.5" width="4" height="149" fill="{theme["accent"]}" rx="2"/>',
        f'<g class="fade"><path transform="translate(22 18) scale(1.1)" fill="{theme["muted"]}" d="M2 2.5A2.5 2.5 0 0 1 4.5 0h8.75a.75.75 0 0 1 .75.75v12.5a.75.75 0 0 1-.75.75h-2.5a.75.75 0 0 1 0-1.5h1.75v-2h-8a1 1 0 0 0-.714 1.7.75.75 0 1 1-1.072 1.05A2.495 2.495 0 0 1 2 11.5Zm10.5-1h-8a1 1 0 0 0-1 1v6.708A2.486 2.486 0 0 1 4.5 9h8ZM5 12.25a.25.25 0 0 1 .25-.25h3.5a.25.25 0 0 1 .25.25v3.25a.25.25 0 0 1-.4.2l-1.45-1.087a.25.25 0 0 0-.3 0L5.4 15.7a.25.25 0 0 1-.4-.2Z"/>',
        f'<text x="44" y="32" class="title">{esc(meta.get("title") or repo["name"])}</text></g>',
    ]
    for i, line in enumerate(lines):
        parts.append(f'<text x="22" y="{60 + i * 19}" font-size="13" class="muted fade" style="animation-delay:{0.15 + i * 0.1:.2f}s">{esc(line)}</text>')
    parts.append(
        f'<g class="fade" style="animation-delay:.5s">'
        f'<circle cx="28" cy="128" r="6" fill="{lang["color"] or theme["muted"]}"/>'
        f'<text x="40" y="132" font-size="12">{esc(lang["name"])}</text>'
        f'<text x="160" y="132" font-size="12" class="muted">★ {repo["stargazerCount"]}</text>'
        f'<text x="210" y="132" font-size="12" class="muted">⑂ {repo["forkCount"]}</text>'
        f'<text x="380" y="132" font-size="12" text-anchor="end" class="muted">updated {updated}</text>'
        f'<text x="380" y="32" font-size="12" text-anchor="end" fill="{theme["accent"]}" class="arrow">open ↗</text></g>'
    )
    css = (f".arrow {{ animation: nudge 2.4s ease-in-out 1s infinite; }} "
           "@keyframes nudge { 0%,100% { transform: none; } 50% { transform: translateX(3px); } }")
    return svg(400, 150, theme, "\n".join(parts), css)


# ---------------------------------------------------------------- activity feed

def describe(event: dict) -> str | None:
    repo = event["repo"]["name"]
    link = f"[{repo}](https://github.com/{repo})"
    p, kind = event.get("payload", {}), event["type"]
    if kind == "PushEvent":
        n = p.get("size") or len(p.get("commits", [])) or 1
        return f"⬆️ Pushed {n} commit{'s' if n != 1 else ''} to {link}"
    if kind == "CreateEvent" and p.get("ref_type") == "repository":
        return f"🆕 Created repository {link}"
    if kind == "CreateEvent":
        return f"🌱 Created {p.get('ref_type')} `{p.get('ref')}` in {link}"
    if kind == "PullRequestEvent":
        pr = p["pull_request"]
        action = "Merged" if p.get("action") == "closed" and pr.get("merged") else p.get("action", "").capitalize()
        return f"🔀 {action} PR [#{pr['number']}]({pr['html_url']}) in {link}"
    if kind == "IssuesEvent":
        i = p["issue"]
        return f"🐛 {p.get('action', '').capitalize()} issue [#{i['number']}]({i['html_url']}) in {link}"
    if kind == "WatchEvent":
        return f"⭐ Starred {link}"
    if kind == "ForkEvent":
        return f"🍴 Forked {link}"
    if kind == "ReleaseEvent":
        return f"🚀 Released `{p['release']['tag_name']}` in {link}"
    if kind == "PublicEvent":
        return f"📢 Made {link} public"
    return None


def update_readme(path: Path, events: list, repos: list, login: str, limit: int = 6) -> bool:
    lines, seen = [], set()
    for event in events:
        line = describe(event)
        if line and line not in seen:
            seen.add(line)
            day = event["created_at"][:10]
            lines.append(f"{len(lines) + 1}. {line} <sub>· {day}</sub>")
        if len(lines) == limit:
            break
    if not lines:
        # GitHub only keeps 90 days of public events; fall back to recently updated repos
        recent = sorted(
            (r for r in repos if r["name"] != login and not r["isEmpty"]),
            key=lambda r: r["pushedAt"], reverse=True,
        )[:limit]
        for r in recent:
            lines.append(f"{len(lines) + 1}. 🛠️ Updated [{r['name']}]({r['url']}) <sub>· {r['pushedAt'][:10]}</sub>")
    if not lines:
        return False  # keep whatever is there rather than blanking the section
    text = path.read_text(encoding="utf-8")
    block = "<!--RECENT_ACTIVITY:start-->\n" + "\n".join(lines) + "\n<!--RECENT_ACTIVITY:end-->"
    new = re.sub(r"<!--RECENT_ACTIVITY:start-->.*?<!--RECENT_ACTIVITY:end-->", lambda _: block, text, flags=re.S)
    if new != text:
        path.write_text(new, encoding="utf-8")
        return True
    return False


SNAKE = """<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/{login}/{login}/output/github-contribution-grid-snake-dark.svg">
    <img alt="Snake eating the contribution graph" src="https://raw.githubusercontent.com/{login}/{login}/output/github-contribution-grid-snake.svg" width="98%"/>
  </picture>
</p>"""


def update_snake(path: Path, login: str, show: bool) -> bool:
    """Show the snake only when GitHub's contribution graph has something for it to eat."""
    text = path.read_text(encoding="utf-8")
    inner = "\n" + SNAKE.format(login=login) + "\n" if show else "\n"
    block = "<!--SNAKE:start-->" + inner + "<!--SNAKE:end-->"
    new = re.sub(r"<!--SNAKE:start-->.*?<!--SNAKE:end-->", lambda _: block, text, flags=re.S)
    if new != text:
        path.write_text(new, encoding="utf-8")
        return True
    return False


# ---------------------------------------------------------------- main

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="dist")
    ap.add_argument("--readme", default=None)
    ap.add_argument("--config", default=str(ROOT / "profile.json"))
    args = ap.parse_args()

    config = json.loads(Path(args.config).read_text(encoding="utf-8"))
    login = config["login"]
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    user = fetch_user(login)
    repos = {r["name"]: r for r in user["repositories"]["nodes"]}
    exclude = set(config.get("exclude_languages", []))
    today = dt.datetime.now(dt.timezone.utc).date()
    commits = fetch_commit_dates(login, user["repositories"]["nodes"])

    for mode, theme in THEMES.items():
        (out / f"stats-{mode}.svg").write_text(stats_card(user, commits, theme, today), encoding="utf-8")
        (out / f"languages-{mode}.svg").write_text(languages_card(user, theme, exclude), encoding="utf-8")
        (out / f"activity-{mode}.svg").write_text(activity_card(commits, theme, today), encoding="utf-8")
        for meta in config.get("featured", []):
            repo = repos.get(meta["repo"])
            if not repo:
                print(f"warning: featured repo {meta['repo']} not found", file=sys.stderr)
                continue
            (out / f"project-{meta['repo']}-{mode}.svg").write_text(project_card(repo, meta, theme), encoding="utf-8")

    print(f"wrote cards to {out}")
    if args.readme:
        changed = update_readme(Path(args.readme), fetch_events(login), user["repositories"]["nodes"], login)
        print("README activity updated" if changed else "README activity unchanged")
        has_graph = user["contributionsCollection"]["contributionCalendar"]["totalContributions"] > 0
        if update_snake(Path(args.readme), login, has_graph):
            print(f"README snake {'shown' if has_graph else 'hidden'}")


if __name__ == "__main__":
    main()
