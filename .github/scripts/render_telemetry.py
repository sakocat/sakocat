#!/usr/bin/env python3
"""Render the nightly lab telemetry SVGs for the sakocat profile README.

Queries the GitHub GraphQL API for rolling 12 month contribution counters and
the aggregated language byte distribution across public owned and collaborated
repositories, then renders telemetry-dark.svg and telemetry-light.svg.

Standard library only. Falls back to static defaults when no token is present
or the API is unreachable.
"""

import argparse
import html
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

API_URL = "https://api.github.com/graphql"

QUERY = """
query($login: String!) {
  user(login: $login) {
    contributionsCollection {
      totalCommitContributions
      totalPullRequestContributions
      totalPullRequestReviewContributions
      totalIssueContributions
    }
    repositories(ownerAffiliations: [OWNER, COLLABORATOR], privacy: PUBLIC, isFork: false, first: 50) {
      totalCount
      nodes {
        name
        nameWithOwner
        languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
          edges {
            size
            node { name color }
          }
        }
      }
    }
  }
  collabOwner: user(login: "skoqaq") {
    repositories(privacy: PUBLIC, isFork: false, first: 30) {
      nodes {
        name
        nameWithOwner
        languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
          edges {
            size
            node { name color }
          }
        }
      }
    }
  }
}
"""

ASSET_REPOS = {
    "skoqaq",
    "sakocat",
    "sko_assets",
    "profile-assets",
    "misc-archive",
    "tsec-clienterr",
    "nginx_error_page",
}

COLLAB_CODE_REPOS = {
    "skoqaq/win-sign-helper",
    "skoqaq/cloudflare_ip_scanner",
    "skoqaq/cdn-control-panel",
    "skoqaq/wechatpay-bill-utils",
    "skoqaq/del-gitlab-repos",
}

FALLBACK = {
    "commits": 412,
    "pull_requests": 37,
    "reviews": 128,
    "issues": 19,
    "repos": 34,
    "languages": [
        ("Python", "#3572A5", 58),
        ("Shell", "#89e051", 17),
        ("Go", "#00ADD8", 14),
        ("HTML", "#e34c26", 11),
    ],
}

THEMES = {
    "dark": {
        "card": "#15121C",
        "border": "#2E263D",
        "rack": "#0E0C14",
        "rack_border": "#251E33",
        "ink": "#F5EFFA",
        "body": "#B3A5C4",
        "muted": "#7D6E91",
        "rose": "#F472B6",
        "violet": "#C084FC",
        "mint": "#34D399",
        "track": "#251E33",
    },
    "light": {
        "card": "#FFFBFD",
        "border": "#E9D5E1",
        "rack": "#FDF4F9",
        "rack_border": "#E5C9DA",
        "ink": "#23182B",
        "body": "#5C4B6B",
        "muted": "#847194",
        "rose": "#DB2777",
        "violet": "#7C3AED",
        "mint": "#059669",
        "track": "#E5C9DA",
    },
}

FOCUS_ROWS = [
    ("rose", "Cloud & containers", "Debian, Alpine, Docker, Nginx, Cloudflare"),
    ("violet", "CI/CD & mirroring", "GitHub Actions, GitLab sync, Dependabot"),
    ("rose", "Tooling & review", "Python/Go tests & GPG-signed PR reviews"),
]

METRICS = [
    ("commits", "Commits"),
    ("pull_requests", "Pull requests"),
    ("reviews", "PR reviews"),
    ("issues", "Issues"),
]

SANS = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"
MONO = "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace"


def esc(text):
    return html.escape(str(text), quote=False)


def fetch(login, token):
    payload = json.dumps({"query": QUERY, "variables": {"login": login}}).encode("utf-8")
    request = urllib.request.Request(
        API_URL,
        data=payload,
        method="POST",
        headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
            "Accept": "application/vnd.github+json",
            "User-Agent": "sakocat-telemetry-renderer",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        body = json.loads(response.read().decode("utf-8"))
    if body.get("errors"):
        raise RuntimeError(body["errors"][0].get("message", "GraphQL error"))
    data = body.get("data") or {}
    user = data.get("user")
    if not user:
        raise RuntimeError("user %s not found" % login)
    user["_collabOwner"] = data.get("collabOwner")
    return user


def normalize(user):
    collection = user["contributionsCollection"]
    repos = user["repositories"]
    nodes = list(repos.get("nodes") or [])
    seen = {(n.get("nameWithOwner") or "").lower() for n in nodes}
    collab_nodes = ((user.get("_collabOwner") or {}).get("repositories") or {}).get("nodes") or []
    for cn in collab_nodes:
        nwo = (cn.get("nameWithOwner") or "").lower()
        if nwo in COLLAB_CODE_REPOS and nwo not in seen:
            nodes.append(cn)
            seen.add(nwo)

    totals = {}
    colors = {}
    for node in nodes:
        rname = (node.get("name") or (node.get("nameWithOwner") or "").split("/")[-1]).lower()
        if rname in ASSET_REPOS:
            continue
        for edge in (node.get("languages") or {}).get("edges") or []:
            name = edge["node"]["name"]
            totals[name] = totals.get(name, 0) + int(edge.get("size") or 0)
            colors.setdefault(name, edge["node"].get("color"))
    grand_total = sum(totals.values())
    languages = []
    if grand_total:
        top = sorted(totals.items(), key=lambda item: item[1], reverse=True)[:4]
        top_total = sum(sz for _, sz in top)
        for name, size in top:
            share = size / top_total * 100
            languages.append((name, colors.get(name) or "#7D6E91", share))
    else:
        languages = list(FALLBACK["languages"])
    repo_count = max(int(repos.get("totalCount") or 0), len(seen))
    return {
        "commits": collection["totalCommitContributions"],
        "pull_requests": collection["totalPullRequestContributions"],
        "reviews": collection["totalPullRequestReviewContributions"],
        "issues": collection["totalIssueContributions"],
        "repos": repo_count,
        "languages": languages,
    }


def build_svg(data, theme_name):
    p = THEMES[theme_name]
    out = []
    add = out.append

    add('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 880 188" width="880" height="188" '
        'role="img" aria-label="sakocat lab focus and collaboration telemetry">')
    add('  <title>sakocat lab focus and collaboration telemetry</title>')
    add('  <defs>')
    add('    <style>')
    add('      .sans { font-family: %s; }' % SANS)
    add('      .mono { font-family: %s; }' % MONO)
    add('    </style>')
    add('    <clipPath id="langbar"><rect x="474" y="120" width="382" height="9" rx="4.5"/></clipPath>')
    add('  </defs>')

    add('  <rect x="0.5" y="0.5" width="429" height="187" rx="12" fill="%s" stroke="%s" stroke-width="1"/>'
        % (p["card"], p["border"]))
    add('  <rect x="450.5" y="0.5" width="429" height="187" rx="12" fill="%s" stroke="%s" stroke-width="1"/>'
        % (p["card"], p["border"]))

    add('  <text class="sans" x="24" y="36" font-size="15" font-weight="700" fill="%s">Lab focus</text>' % p["ink"])
    add('  <text class="sans" x="406" y="36" font-size="11.5" fill="%s" text-anchor="end">Ops &amp; automation</text>'
        % p["muted"])
    add('  <line x1="24" y1="50" x2="406" y2="50" stroke="%s" stroke-width="1"/>' % p["border"])

    for index, (accent, title, stack) in enumerate(FOCUS_ROWS):
        top = 76 + index * 36
        add('  <circle cx="29" cy="%s" r="3.5" fill="%s"/>' % (top - 4.5, p[accent]))
        add('  <text class="sans" x="44" y="%d" font-size="13" font-weight="700" fill="%s">%s</text>'
            % (top, p["ink"], esc(title)))
        add('  <text class="sans" x="44" y="%d" font-size="11.5" fill="%s">%s</text>'
            % (top + 18, p["muted"], esc(stack)))

    add('  <text class="sans" x="474" y="36" font-size="15" font-weight="700" fill="%s">Collaboration telemetry</text>'
        % p["ink"])
    add('  <text class="sans" x="856" y="36" font-size="11.5" fill="%s" text-anchor="end">Rolling 12 months</text>'
        % p["muted"])
    add('  <line x1="474" y1="50" x2="856" y2="50" stroke="%s" stroke-width="1"/>' % p["border"])

    for index, (key, label) in enumerate(METRICS):
        left = 474 + index * 95.5
        if index:
            add('  <line x1="%g" y1="62" x2="%g" y2="110" stroke="%s" stroke-width="1"/>'
                % (left - 8, left - 8, p["border"]))
        add('  <text class="mono" x="%g" y="88" font-size="21" font-weight="700" fill="%s">%s</text>'
            % (left, p["ink"], esc(format(int(data[key]), ","))))
        add('  <text class="sans" x="%g" y="105" font-size="11" fill="%s">%s</text>'
            % (left, p["muted"], esc(label)))

    languages = data["languages"]
    add('  <rect x="474" y="120" width="382" height="9" rx="4.5" fill="%s"/>' % p["track"])
    add('  <g clip-path="url(#langbar)">')
    cursor = 474.0
    covered = 0.0
    for name, color, share in languages:
        width = 382.0 * share / 100.0
        add('    <rect x="%.2f" y="120" width="%.2f" height="9" fill="%s"/>' % (cursor, width, color))
        cursor += width
        covered += share
    if covered < 99.5:
        add('    <rect x="%.2f" y="120" width="%.2f" height="9" fill="%s"/>'
            % (cursor, 382.0 - (cursor - 474.0), p["track"]))
    add('  </g>')

    cursor = 474.0
    row = 0
    for name, color, share in languages:
        label = "%s %d%%" % (name, round(share))
        width = len(label) * 6.0 + 31
        if cursor > 474 and cursor + width - 18 > 856:
            row += 1
            cursor = 474.0
        baseline = 148 + row * 16
        add('  <circle cx="%g" cy="%d" r="4" fill="%s"/>' % (cursor + 4, baseline - 4, color))
        add('  <text class="sans" x="%g" y="%d" font-size="11.5" fill="%s">%s</text>'
            % (cursor + 13, baseline, p["body"], esc(label)))
        cursor += width

    add('  <text class="sans" x="474" y="176" font-size="10.5" fill="%s">%s public owned and collaborated '
        'repositories</text>' % (p["muted"], esc(format(int(data["repos"]), ","))))

    add('</svg>')
    raw_svg = "\n".join(out) + "\n"
    raw_svg = raw_svg.replace('class="sans"', f'font-family="{SANS}"')
    raw_svg = raw_svg.replace('class="mono"', f'font-family="{MONO}"')
    return raw_svg


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--user", default="sakocat", help="GitHub login to query")
    parser.add_argument("--out-dir", default="dist", help="directory for the rendered SVGs")
    args = parser.parse_args()

    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    data = None
    if token:
        try:
            data = normalize(fetch(args.user, token))
            print("telemetry: live data for %s" % args.user)
        except (urllib.error.URLError, RuntimeError, KeyError, ValueError, TypeError) as error:
            print("telemetry: falling back to defaults (%s)" % error, file=sys.stderr)
    else:
        print("telemetry: no GITHUB_TOKEN or GH_TOKEN, using defaults", file=sys.stderr)
    if data is None:
        data = dict(FALLBACK)

    out_dir = pathlib.Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for theme in ("dark", "light"):
        svg = build_svg(data, theme)
        ET.fromstring(svg)
        target = out_dir / ("telemetry-%s.svg" % theme)
        target.write_text(svg, encoding="utf-8", newline="\n")
        print("telemetry: wrote %s" % target.as_posix())


if __name__ == "__main__":
    main()
