#!/usr/bin/env python3
"""Grandma Hive — a beehive-grandma agent for Fly.io Hack-mas 2026.

Python 3 standard library only. Sample data only: fictional demo readings,
heuristic thresholds, not a hive-health diagnosis.

Flow per knock: read sample -> rule judgment -> knit one sweater row ->
persist to SQLite -> return page/JSON. Diary writing generates local files
and, only when explicitly configured, calls the GitHub connector gateway.
Connector credentials never live here; the gateway authenticates by Sprite
identity (per Fly.io Connectors docs, see DESIGN.md section 2.4).
"""
import base64
import html
import json
import os
import random
import sqlite3
import urllib.error
import urllib.request
from datetime import date, datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("GRANDMA_DB_PATH", BASE_DIR / "grandma_hive.db"))
DIARY_DIR = Path(os.environ.get("GRANDMA_DIARY_DIR", BASE_DIR / "diary"))
SAMPLES_PATH = BASE_DIR / "samples.json"
MAX_SWEATER_ROWS = 16

# ---------------------------------------------------------------- rules (§3)

COPY_EN = {
    "cozy": "32 degrees and huddled tight. The girls are fine — don't open the hive, you'll let the warmth out.",
    "too_cold": "Brr. It's colder in there than grandma likes. Check the insulation, and make sure they still have honey to burn.",
    "too_hot": "Too hot! The bees are fanning like tiny ceiling fans. Give them some air.",
    "too_damp": "Damp as a basement. Watch for mold — a wet hive is a sick hive.",
    "too_dry": "Dry as toast. The bees will sort it out, but keep an eye on their water.",
    "restless": "Listen to that buzz — somebody's upset. Could be weather, could be a visitor. Peek, don't poke.",
    "too_quiet": "Too quiet. A healthy hive hums. Time for a careful check.",
    "watch": "Nothing alarming, nothing perfect. Grandma is watching. Come back tomorrow.",
}
COPY_ZH = {
    "cozy": "箱里暖和，蜂团抱得紧紧的，一切正常——别开箱，开箱就把暖气放跑了。",
    "too_cold": "太冷了，奶奶看着都哆嗦。查查保温，再确认它们还有蜜可吃。",
    "too_hot": "太热啦，蜜蜂都在扇翅膀当小风扇，给它们通通风。",
    "too_damp": "潮得像地下室，小心发霉——蜂箱一潮，蜂就容易病。",
    "too_dry": "干得像烤面包片。蜜蜂自己会想办法，但留意它们的水源。",
    "restless": "听这动静，有谁不高兴了。可能是天气，也可能是来了客人。远远看，别乱捅。",
    "too_quiet": "太安静了。健康的蜂箱是有嗡嗡声的，该小心检查一下了。",
    "watch": "没什么大事，也谈不上完美。奶奶盯着呢，明天再来。",
}


def judge(temp_c, humidity_pct, sound_activity):
    """Status判定表 §3.2: first match wins, top to bottom."""
    if temp_c < 5:
        return "too_cold"
    if temp_c > 38:
        return "too_hot"
    if humidity_pct > 85:
        return "too_damp"
    if humidity_pct < 35:
        return "too_dry"
    if sound_activity > 0.85:
        return "restless"
    if sound_activity < 0.08:
        return "too_quiet"
    if 28 <= temp_c <= 36 and 45 <= humidity_pct <= 75 and 0.15 <= sound_activity <= 0.7:
        return "cozy"
    return "watch"


def row_color(temp_c):
    """§3.3 temperature -> row colour. Bands: [lo, hi), top band inclusive."""
    if temp_c < 5:
        return ("deep purple", "#5B2A86")
    if temp_c < 15:
        return ("ice blue", "#7FD4FF")
    if temp_c < 25:
        return ("mustard yellow", "#E3B505")
    if temp_c < 33:
        return ("christmas red", "#D7263D")
    if temp_c <= 38:
        return ("bright orange", "#FF7B00")
    return ("neon pink", "#FF2ECC")


def row_pattern(humidity_pct):
    """§3.3 humidity -> row pattern."""
    if humidity_pct < 35:
        return "solid"
    if humidity_pct < 55:
        return "dots"
    if humidity_pct < 75:
        return "snowflakes"
    if humidity_pct <= 85:
        return "waves"
    return "mold"


def sleeve_tier(sound_activity):
    """§3.3 sound -> sleeve length tier."""
    if sound_activity < 0.2:
        return "short"
    if sound_activity <= 0.6:
        return "normal"
    if sound_activity <= 0.85:
        return "long"
    return "floor"


def knit_row(sample):
    color_name, color_hex = row_color(sample["temp_c"])
    return {
        "color_name": color_name,
        "color": color_hex,
        "pattern": row_pattern(sample["humidity_pct"]),
        "sleeve": sleeve_tier(sample["sound_activity"]),
    }


# ---------------------------------------------------------------- samples (§5)

def load_samples():
    with open(SAMPLES_PATH, encoding="utf-8") as f:
        return json.load(f)["samples"]


SAMPLES = load_samples()
SAMPLES_BY_ID = {s["sample_id"]: s for s in SAMPLES}


def todays_sample(today=None):
    """Deterministic by date seed: same day, same reading (§5.2)."""
    today = today or date.today()
    return SAMPLES[today.toordinal() % len(SAMPLES)]


# ---------------------------------------------------------------- storage (§2.3)

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS knock_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            knocked_at TEXT NOT NULL,
            sample_id TEXT NOT NULL,
            temp_c REAL NOT NULL,
            humidity_pct REAL NOT NULL,
            sound_activity REAL NOT NULL,
            status_key TEXT NOT NULL,
            sweater_row TEXT NOT NULL,
            diary_commit_url TEXT
        );
        CREATE TABLE IF NOT EXISTS diary_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            diary_date TEXT NOT NULL UNIQUE,
            status_key TEXT NOT NULL,
            sweater_svg_path TEXT NOT NULL,
            commit_url TEXT,
            created_at TEXT NOT NULL
        );
        """
    )
    return conn


def knock(sample):
    """One full round: judge -> knit one row -> persist. Returns record."""
    status = judge(sample["temp_c"], sample["humidity_pct"], sample["sound_activity"])
    row = knit_row(sample)
    now = datetime.now(timezone.utc).isoformat()
    with db() as conn:
        cur = conn.execute(
            "INSERT INTO knock_log (knocked_at, sample_id, temp_c, humidity_pct,"
            " sound_activity, status_key, sweater_row) VALUES (?,?,?,?,?,?,?)",
            (now, sample["sample_id"], sample["temp_c"], sample["humidity_pct"],
             sample["sound_activity"], status, json.dumps(row)),
        )
        knock_id = cur.lastrowid
    return {"id": knock_id, "knocked_at": now, "sample": sample,
            "status_key": status, "sweater_row": row}


def sweater_rows():
    """All knitted rows, oldest first; the sweater replays from knock_log."""
    with db() as conn:
        rows = conn.execute(
            "SELECT sweater_row FROM knock_log ORDER BY id").fetchall()
    return [json.loads(r["sweater_row"]) for r in rows]


def knock_count():
    with db() as conn:
        return conn.execute("SELECT COUNT(*) AS n FROM knock_log").fetchone()["n"]


# ---------------------------------------------------------------- sweater SVG (§4)

LIGHT_COLORS = ["#FF2E2E", "#FFE600", "#2E9BFF", "#2EFF6B", "#FF2ECC"]


def _pattern_layer(pattern, x, y, w, h):
    """Pattern overlay for one sweater row; colours clash on purpose."""
    parts = []
    if pattern == "dots":
        for i in range(9):
            cx = x + 18 + i * (w - 36) / 8
            parts.append(f'<circle cx="{cx:.0f}" cy="{y + h / 2:.0f}" r="6" fill="#FFF200" stroke="#000" stroke-width="1.5"/>')
    elif pattern == "snowflakes":
        for i in range(6):
            cx = x + 26 + i * (w - 52) / 5
            cy = y + h / 2
            parts.append(
                f'<g stroke="#FFFFFF" stroke-width="2.5" stroke-linecap="round">'
                f'<line x1="{cx-8:.0f}" y1="{cy:.0f}" x2="{cx+8:.0f}" y2="{cy:.0f}"/>'
                f'<line x1="{cx:.0f}" y1="{cy-8:.0f}" x2="{cx:.0f}" y2="{cy+8:.0f}"/>'
                f'<line x1="{cx-6:.0f}" y1="{cy-6:.0f}" x2="{cx+6:.0f}" y2="{cy+6:.0f}"/>'
                f'<line x1="{cx-6:.0f}" y1="{cy+6:.0f}" x2="{cx+6:.0f}" y2="{cy-6:.0f}"/></g>')
    elif pattern == "waves":
        pts = []
        for i in range(25):
            px = x + 6 + i * (w - 12) / 24
            py = y + h / 2 + (7 if i % 2 else -7)
            pts.append(f"{px:.0f},{py:.0f}")
        parts.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="#00E5FF" stroke-width="4"/>')
    elif pattern == "mold":
        rng = random.Random(42)
        for i in range(10):
            cx = x + 20 + i * (w - 40) / 9 + rng.uniform(-6, 6)
            cy = y + h / 2 + rng.uniform(-6, 6)
            parts.append(f'<circle cx="{cx:.0f}" cy="{cy:.0f}" r="{rng.uniform(5, 9):.0f}" fill="#4CAF50" stroke="#1B5E20" stroke-width="2" opacity="0.9"/>')
    return "".join(parts)


def _bee(cx, cy):
    """Central motif: bee in a Santa hat hugging a honey pot, clutter included."""
    return f"""
<g>
  <ellipse cx="{cx-38}" cy="{cy-34}" rx="34" ry="18" fill="#E1F5FE" stroke="#000" stroke-width="2" transform="rotate(-30 {cx-38} {cy-34})"/>
  <ellipse cx="{cx+38}" cy="{cy-34}" rx="34" ry="18" fill="#E1F5FE" stroke="#000" stroke-width="2" transform="rotate(30 {cx+38} {cy-34})"/>
  <ellipse cx="{cx}" cy="{cy}" rx="46" ry="54" fill="#FFD600" stroke="#000" stroke-width="3"/>
  <path d="M {cx-44} {cy-14} Q {cx} {cy+2} {cx+44} {cy-14} L {cx+42} {cy+6} Q {cx} {cy+20} {cx-42} {cy+6} Z" fill="#212121"/>
  <path d="M {cx-40} {cy+24} Q {cx} {cy+38} {cx+40} {cy+24} L {cx+34} {cy+42} Q {cx} {cy+54} {cx-34} {cy+42} Z" fill="#212121"/>
  <circle cx="{cx-16}" cy="{cy-32}" r="6" fill="#000"/>
  <circle cx="{cx+16}" cy="{cy-32}" r="6" fill="#000"/>
  <path d="M {cx-14} {cy-16} Q {cx} {cy-6} {cx+14} {cy-16}" fill="none" stroke="#000" stroke-width="3" stroke-linecap="round"/>
  <circle cx="{cx-30}" cy="{cy-18}" r="8" fill="#FF8A80" opacity="0.85"/>
  <circle cx="{cx+30}" cy="{cy-18}" r="8" fill="#FF8A80" opacity="0.85"/>
  <path d="M {cx-34} {cy-48} Q {cx+6} {cy-96} {cx+40} {cy-66} Q {cx+52} {cy-50} {cx+34} {cy-44} Z" fill="#D7263D" stroke="#000" stroke-width="2.5"/>
  <rect x="{cx-38}" y="{cy-54}" width="78" height="14" rx="7" fill="#FFFFFF" stroke="#000" stroke-width="2"/>
  <circle cx="{cx+42}" cy="{cy-62}" r="11" fill="#FFFFFF" stroke="#000" stroke-width="2"/>
  <g transform="translate({cx+52},{cy+34})">
    <path d="M -20 -12 L 20 -12 L 15 26 Q 0 34 -15 26 Z" fill="#8D6E63" stroke="#000" stroke-width="2.5"/>
    <ellipse cx="0" cy="-12" rx="21" ry="7" fill="#FFB300" stroke="#000" stroke-width="2"/>
    <text x="0" y="14" text-anchor="middle" font-size="13" font-weight="bold" fill="#FFF8E1" font-family="'Comic Sans MS',cursive">HONEY</text>
  </g>
  <g stroke="#D7263D" stroke-width="7" fill="none" stroke-linecap="round">
    <path d="M {cx-86} {cy+44} L {cx-86} {cy-6} Q {cx-86} {cy-24} {cx-70} {cy-22}"/>
    <path d="M {cx+86} {cy+44} L {cx+86} {cy-6} Q {cx+86} {cy-24} {cx+70} {cy-22}"/>
  </g>
  <circle cx="{cx-88}" cy="{cy+58}" r="12" fill="#FFD700" stroke="#B8860B" stroke-width="2.5"/>
  <circle cx="{cx+88}" cy="{cy+58}" r="12" fill="#FFD700" stroke="#B8860B" stroke-width="2.5"/>
</g>"""


def sweater_svg(rows, standalone=False):
    """Ugly sweater SVG. Rows accumulate; sleeve length from latest reading."""
    shown = rows[-MAX_SWEATER_ROWS:]
    scrolled = len(rows) - len(shown)
    sleeve = rows[-1]["sleeve"] if rows else "normal"
    sleeve_end_y = {"short": 330, "normal": 430, "long": 540, "floor": 690}[sleeve]

    rng = random.Random(20261226)
    snow = "".join(
        f'<circle cx="{rng.uniform(8, 632):.0f}" cy="{rng.uniform(8, 752):.0f}" r="{rng.uniform(1.5, 3.5):.1f}" fill="#FFFFFF" opacity="0.8"/>'
        for _ in range(90))
    lights = []
    for i in range(14):
        cx = 30 + i * (580 / 13)
        cy = 34 + (16 if i % 2 else 0)
        lights.append(
            f'<circle class="bulb b{i % 2}" cx="{cx:.0f}" cy="{cy}" r="10" '
            f'fill="{LIGHT_COLORS[i % len(LIGHT_COLORS)]}" stroke="#FFD700" stroke-width="2"/>')
    border_lights = []
    positions = ([(24 + i * 46, 24) for i in range(14)]
                 + [(24 + i * 46, 736) for i in range(14)]
                 + [(24, 70 + i * 46) for i in range(15)]
                 + [(616, 70 + i * 46) for i in range(15)])
    for i, (cx, cy) in enumerate(positions):
        border_lights.append(
            f'<circle class="bulb b{(i + 1) % 2}" cx="{cx}" cy="{cy}" r="7" '
            f'fill="{LIGHT_COLORS[(i + 2) % len(LIGHT_COLORS)]}"/>')

    body_x, body_w, row_h, top_y = 190, 260, 30, 215
    row_parts = []
    if shown:
        for i, row in enumerate(shown):
            y = top_y + i * row_h
            highlight = (' stroke="#FFF200" stroke-width="5"'
                         if i == len(shown) - 1 and rows else
                         ' stroke="#FFD700" stroke-width="1.5"')
            row_parts.append(
                f'<rect x="{body_x}" y="{y}" width="{body_w}" height="{row_h}" '
                f'fill="{row["color"]}"{highlight}/>'
                + _pattern_layer(row["pattern"], body_x, y, body_w, row_h))
        hem_y = top_y + len(shown) * row_h
    else:
        hem_y = top_y + row_h * 4
        row_parts.append(
            f'<rect x="{body_x}" y="{top_y}" width="{body_w}" height="{row_h * 4}" '
            f'fill="#D7263D" stroke="#FFD700" stroke-width="2"/>'
            f'<text x="320" y="{top_y + 72}" text-anchor="middle" font-size="21" '
            f'font-weight="bold" fill="#FFFFFF" stroke="#000" stroke-width="0.8" '
            f'font-family="\'Comic Sans MS\',cursive">knock to knit row 1!</text>')
    ribbing = "".join(
        f'<line x1="{body_x + 10 + i * 16}" y1="{hem_y}" x2="{body_x + 10 + i * 16}" y2="{hem_y + 26}" stroke="#000" stroke-width="2"/>'
        for i in range(16))
    fringe = ""
    if sleeve == "floor":
        fringe = "".join(
            f'<line x1="{x}" y1="{sleeve_end_y}" x2="{x - 4}" y2="{sleeve_end_y + 34}" stroke="#FF2ECC" stroke-width="4"/>'
            for x in list(range(96, 176, 14)) + list(range(472, 552, 14)))

    today = date.today().isoformat()
    comment = (f"<!-- Grandma Hive ugly sweater, generated {today}. "
               f"sample data: fictional demo readings, not real hive monitoring. "
               f"Rows knitted: {len(rows)}. -->")
    xmlns = ' xmlns="http://www.w3.org/2000/svg"' if standalone else ""
    return f"""{comment}
<svg{xmlns} viewBox="0 0 640 760" width="100%" role="img"
     aria-label="Grandma Hive ugly sweater knitted from sample hive data">
<style>
  .bulb {{ animation: blink 1s steps(2, start) infinite; }}
  .b1 {{ animation-delay: 0.5s; }}
  @keyframes blink {{ 50% {{ opacity: 0.15; }} }}
  .sway {{ transform-origin: 320px 120px; animation: sway 4s ease-in-out infinite; }}
  @keyframes sway {{ 0%,100% {{ transform: rotate(-1.2deg); }} 50% {{ transform: rotate(1.2deg); }} }}
</style>
<rect x="0" y="0" width="640" height="760" fill="#0B3D2E"/>
{snow}
<path d="M 20 26 Q 320 86 620 26" fill="none" stroke="#FFD700" stroke-width="3"/>
{''.join(lights)}
<g class="sway">
  <polygon points="196,225 108,{sleeve_end_y} 172,{sleeve_end_y + 18} 206,300" fill="#7FD4FF" stroke="#FFD700" stroke-width="3"/>
  <polygon points="444,225 532,{sleeve_end_y} 468,{sleeve_end_y + 18} 434,300" fill="#FF7B00" stroke="#FFD700" stroke-width="3"/>
  {fringe}
  {''.join(row_parts)}
  <rect x="{body_x}" y="{hem_y}" width="{body_w}" height="26" fill="#5B2A86" stroke="#FFD700" stroke-width="2"/>
  {ribbing}
  <path d="M 262 196 Q 320 238 378 196 L 378 178 Q 320 214 262 178 Z" fill="#E3B505" stroke="#FFD700" stroke-width="3"/>
  {_bee(320, 360)}
</g>
{''.join(border_lights)}
<text x="320" y="726" text-anchor="middle" font-size="20" font-weight="bold"
      fill="#FFFFFF" stroke="#000" stroke-width="0.7"
      font-family="'Comic Sans MS',cursive">sample data · {len(rows)} row(s) knitted{
        f' · oldest {scrolled} row(s) scrolled off' if scrolled else ''}</text>
</svg>"""


# ---------------------------------------------------------------- diary + connector (§2.4)

class ConnectorNotConfigured(Exception):
    pass


def connector_config():
    """Configurable gateway stub. Two gateway shapes (§2.4):
    Sprites 2: http://sprite.internal/v1/gateway/<provider>/<connection_id>/<path>
    Sprites 1: https://api.sprites.dev/v1/gateway/<provider>/<connection_id>/<path>
    connection_id / repo come from the environment; no secrets here.
    """
    return {
        "enabled": os.environ.get("GRANDMA_GITHUB_CONNECTOR_ENABLED", "") == "1",
        "gateway_base": os.environ.get(
            "GRANDMA_GATEWAY_BASE", "http://sprite.internal/v1/gateway").rstrip("/"),
        "connection_id": os.environ.get("GRANDMA_GITHUB_CONNECTION_ID", ""),
        "repo": os.environ.get("GRANDMA_GITHUB_REPO", ""),  # owner/repo placeholder
    }


def github_commit_files(files):
    """Commit files via the GitHub connector gateway. Raises on any problem;
    never pretends success. Returns the commit URL from GitHub's response."""
    cfg = connector_config()
    if not cfg["enabled"]:
        raise ConnectorNotConfigured(
            "GitHub connector not enabled (GRANDMA_GITHUB_CONNECTOR_ENABLED != 1); "
            "diary saved locally only, nothing was committed.")
    if not cfg["connection_id"] or not cfg["repo"]:
        raise ConnectorNotConfigured(
            "GitHub connector not configured: set GRANDMA_GITHUB_CONNECTION_ID "
            "and GRANDMA_GITHUB_REPO (owner/repo). Nothing was committed.")
    commit_url = None
    for repo_path, content in files:
        url = (f"{cfg['gateway_base']}/github/{cfg['connection_id']}"
               f"/repos/{cfg['repo']}/contents/{repo_path}")
        payload = json.dumps({
            "message": f"Grandma Hive diary: {repo_path} (sample data)",
            "content": base64.b64encode(content.encode("utf-8")).decode("ascii"),
        }).encode("utf-8")
        # No Authorization header: the gateway authenticates by Sprite identity.
        req = urllib.request.Request(
            url, data=payload, method="PUT",
            headers={"Content-Type": "application/json",
                     "Accept": "application/vnd.github+json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise RuntimeError(
                f"GitHub connector gateway returned HTTP {e.code} for {repo_path}") from e
        except urllib.error.URLError as e:
            raise RuntimeError(
                f"GitHub connector gateway unreachable for {repo_path}: {e.reason}") from e
        commit_url = (data.get("commit") or {}).get("html_url") or commit_url
    if not commit_url:
        raise RuntimeError("GitHub connector responded without a commit URL; "
                           "treating as failure, not success.")
    return commit_url


def write_diary(sample):
    """Generate today's diary + sweater locally, record in diary_log, then
    try the connector. One diary per day: a committed day returns its
    existing commit; an uncommitted day may be retried."""
    today = date.today().isoformat()
    status = judge(sample["temp_c"], sample["humidity_pct"], sample["sound_activity"])
    rows = sweater_rows()
    svg = sweater_svg(rows, standalone=True)
    diary_md = f"""# Grandma Hive diary — {today}

> **sample data**: fictional demo readings, not real hive monitoring.
> Heuristic rules, not a hive-health diagnosis.

- Sample: `{sample['sample_id']}` — {sample['note']}
- Temperature: {sample['temp_c']} °C
- Humidity: {sample['humidity_pct']} %
- Sound activity: {sample['sound_activity']}
- Status: `{status}`
- Sweater rows knitted so far: {len(rows)}

Grandma says: {COPY_EN[status]}

奶奶说：{COPY_ZH[status]}
"""
    day_dir = DIARY_DIR / today
    repo_svg_path = f"diary/{today}/sweater.svg"
    repo_diary_path = f"diary/{today}/diary.md"

    with db() as conn:
        lookup = "SELECT * FROM diary_log WHERE diary_date = ?"
        existing = conn.execute(lookup, (today,)).fetchone()
        if not existing or not existing["commit_url"]:
            day_dir.mkdir(parents=True, exist_ok=True)
            (day_dir / "diary.md").write_text(diary_md, encoding="utf-8")
            (day_dir / "sweater.svg").write_text(svg, encoding="utf-8")
            # Another request may have saved the day during the file writes.
            existing = conn.execute(lookup, (today,)).fetchone()
    if existing and existing["commit_url"]:
        return {"ok": True, "already_committed": True, "diary_date": today,
                "status_key": existing["status_key"],
                "commit_url": existing["commit_url"],
                "local_saved": all((day_dir / name).is_file() for name in ("diary.md", "sweater.svg"))}

    result = {"ok": False, "diary_date": today, "status_key": status,
              "local_saved": True,
              "local_files": [str(day_dir / "diary.md"), str(day_dir / "sweater.svg")],
              "commit_url": None}
    try:
        commit_url = github_commit_files(
            [(repo_svg_path, svg), (repo_diary_path, diary_md)])
        result.update(ok=True, commit_url=commit_url)
    except (ConnectorNotConfigured, RuntimeError) as e:
        result["error"] = str(e)

    now = datetime.now(timezone.utc).isoformat()
    with db() as conn:
        if existing:
            conn.execute(
                "UPDATE diary_log SET status_key=?, sweater_svg_path=?,"
                " commit_url=?, created_at=? WHERE diary_date=?",
                (status, repo_svg_path, result["commit_url"], now, today))
        else:
            conn.execute(
                "INSERT INTO diary_log (diary_date, status_key, sweater_svg_path,"
                " commit_url, created_at) VALUES (?,?,?,?,?)",
                (today, status, repo_svg_path, result["commit_url"], now))
        if result["commit_url"]:
            conn.execute(
                "UPDATE knock_log SET diary_commit_url=? WHERE id="
                "(SELECT MAX(id) FROM knock_log)", (result["commit_url"],))
    return result


# ---------------------------------------------------------------- page

# Current demo sample selection (manual switch is a demo affordance, §5.2).
_state = {"sample_id": None}


def current_sample():
    if _state["sample_id"] in SAMPLES_BY_ID:
        return SAMPLES_BY_ID[_state["sample_id"]]
    return todays_sample()


def state_payload(sample=None):
    sample = sample or current_sample()
    status = judge(sample["temp_c"], sample["humidity_pct"], sample["sound_activity"])
    rows = sweater_rows()
    return {
        "sample": sample, "sample_data": True, "status_key": status,
        "copy_en": COPY_EN[status], "copy_zh": COPY_ZH[status],
        "knock_count": knock_count(), "sweater_rows": len(rows),
        "latest_row": rows[-1] if rows else None,
        "connector": {k: (bool(v) if k == "enabled" else v)
                      for k, v in connector_config().items()},
    }


def render_page():
    sample = current_sample()
    st = state_payload(sample)
    rows = sweater_rows()
    options = "".join(
        f'<option value="{s["sample_id"]}"'
        f'{" selected" if s["sample_id"] == sample["sample_id"] else ""}>'
        f'{s["sample_id"]} — {html.escape(s["note"])}</option>'
        for s in SAMPLES)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Grandma Hive 🐝🧶</title>
<style>
 body {{ margin:0; font-family:Verdana,Geneva,sans-serif; background:#0B3D2E; color:#212121; }}
 .wrap {{ max-width:680px; margin:0 auto; padding:14px; }}
 h1 {{ font-family:'Comic Sans MS','Comic Neue',cursive; text-align:center; color:#FFE600;
       text-shadow:3px 3px 0 #D7263D,-2px -2px 0 #2E9BFF; font-size:2.1rem; margin:10px 0 2px; }}
 .sub {{ text-align:center; color:#FFF; font-family:'Comic Sans MS',cursive; margin:0 0 12px; }}
 .card {{ background:#FFF8E1; border:5px dashed #FF2ECC; border-radius:18px; padding:14px; margin:12px 0; }}
 .badge {{ display:inline-block; background:#D7263D; color:#FFF; font-weight:bold;
           padding:2px 10px; border-radius:999px; transform:rotate(-3deg); }}
 .readings {{ display:flex; gap:10px; flex-wrap:wrap; margin:10px 0; }}
 .reading {{ flex:1 1 30%; background:#E1F5FE; border:3px solid #5B2A86; border-radius:12px;
             text-align:center; padding:8px 4px; }}
 .reading b {{ font-size:1.35rem; display:block; }}
 .verdict {{ font-size:1.08rem; line-height:1.5; }}
 .verdict-zh {{ color:#555; font-size:0.92rem; line-height:1.6; }}
 button {{ font-family:'Comic Sans MS',cursive; font-size:1.05rem; font-weight:bold;
           border:3px solid #000; border-radius:999px; padding:10px 18px; cursor:pointer; margin:4px; }}
 #knock {{ background:#FFE600; }} #diary {{ background:#FF8A80; }} #next {{ background:#7FD4FF; }}
 select {{ max-width:100%; padding:8px; border-radius:10px; border:3px solid #5B2A86; }}
 .legend {{ color:#FFF; line-height:1.7; }}
 .legend b {{ color:#FFE600; }}
 #msg {{ white-space:pre-wrap; word-break:break-word; }}
 footer {{ color:#C8E6C9; font-size:0.85rem; line-height:1.6; padding-bottom:20px; }}
 a {{ color:#FFE600; }}
</style></head><body><div class="wrap">
<h1>Grandma Hive 🐝🧶</h1>
<p class="sub">She sleeps when the bees sleep. Knock, and she wakes.</p>
{sweater_svg(rows)}
<div class="card">
  <span class="badge">sample data</span>
  <span> {html.escape(sample['sample_id'])} · {html.escape(sample['note'])}</span>
  <div class="readings">
    <div class="reading"><b>{sample['temp_c']}°C</b>temperature</div>
    <div class="reading"><b>{sample['humidity_pct']}%</b>humidity</div>
    <div class="reading"><b>{sample['sound_activity']}</b>sound activity</div>
  </div>
  <p class="verdict"><b>{html.escape(st['status_key'])}</b> — {html.escape(st['copy_en'])}</p>
  <p class="verdict-zh">{html.escape(st['copy_zh'])}</p>
  <p>Grandma has been knocked awake <b>{st['knock_count']}</b> time(s);
     sweater rows knitted: <b>{st['sweater_rows']}</b>.</p>
  <button id="knock">Knock knock / 敲敲蜂箱</button>
  <button id="diary">Write today's diary</button>
  <p><label>Demo sample switcher （换个样本看看）:<br>
  <select id="sample">{options}</select></label>
  <button id="next">Next sample</button></p>
  <p id="msg" role="status"></p>
</div>
<p class="legend"><b>Temperature</b> picks the row colour ·
<b>Humidity</b> picks the pattern · <b>Sound</b> picks the sleeves.</p>
<footer>Sample data: fictional demo readings, heuristic rules — not real hive
monitoring and not a hive-health diagnosis. Built for Fly.io Hack-mas 2026.
<a href="/sweater.svg">Download the sweater SVG</a></footer>
</div>
<script>
const msg = document.getElementById('msg');
async function post(path, body) {{
  const r = await fetch(path, {{method:'POST', headers:{{'Content-Type':'application/json'}},
                                body: JSON.stringify(body || {{}})}});
  return {{status: r.status, data: await r.json()}};
}}
document.getElementById('knock').onclick = async () => {{
  msg.textContent = 'Knock knock… grandma is waking up…';
  const sample_id = document.getElementById('sample').value;
  const {{data}} = await post('/api/knock', {{sample_id}});
  msg.textContent = 'She knitted row ' + data.knock_count + ' (' + data.sweater_row.color_name +
    ', ' + data.sweater_row.pattern + ', ' + data.sweater_row.sleeve + ' sleeves). Reloading…';
  setTimeout(() => location.reload(), 700);
}};
document.getElementById('sample').onchange = async (e) => {{
  await post('/api/sample', {{sample_id: e.target.value}});
  location.reload();
}};
document.getElementById('next').onclick = async () => {{
  await post('/api/sample', {{next: true}});
  location.reload();
}};
document.getElementById('diary').onclick = async () => {{
  msg.textContent = 'Writing today\\'s diary…';
  const {{data}} = await post('/api/diary', {{}});
  msg.textContent = data.ok
    ? 'Diary committed: ' + data.commit_url
    : 'Diary saved locally, GitHub commit did NOT happen: ' + (data.error || 'unknown error');
}};
</script></body></html>"""


# ---------------------------------------------------------------- HTTP

class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, content_type):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False),
                   "application/json; charset=utf-8")

    def _body_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/":
            self._send(200, render_page(), "text/html; charset=utf-8")
        elif path == "/api/state":
            self._json(200, state_payload())
        elif path == "/sweater.svg":
            self._send(200, sweater_svg(sweater_rows(), standalone=True),
                       "image/svg+xml; charset=utf-8")
        elif path == "/healthz":
            self._json(200, {"ok": True, "knock_count": knock_count()})
        else:
            self._json(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        path = urlparse(self.path).path
        body = self._body_json()
        if path == "/api/knock":
            sample = SAMPLES_BY_ID.get(body.get("sample_id")) or current_sample()
            _state["sample_id"] = sample["sample_id"]
            rec = knock(sample)
            self._json(200, {"ok": True, **rec, **state_payload(sample)})
        elif path == "/api/sample":
            if body.get("next"):
                ids = [s["sample_id"] for s in SAMPLES]
                cur = current_sample()["sample_id"]
                _state["sample_id"] = ids[(ids.index(cur) + 1) % len(ids)]
            elif body.get("sample_id") in SAMPLES_BY_ID:
                _state["sample_id"] = body["sample_id"]
            else:
                return self._json(400, {"ok": False, "error": "unknown sample_id"})
            self._json(200, {"ok": True, **state_payload()})
        elif path == "/api/diary":
            sample = SAMPLES_BY_ID.get(body.get("sample_id")) or current_sample()
            result = write_diary(sample)
            # 503 when the GitHub commit did not happen: local save is not success.
            self._json(200 if result["ok"] else 503, result)
        else:
            self._json(404, {"ok": False, "error": "not found"})

    def log_message(self, fmt, *args):
        print(f"{self.address_string()} {fmt % args}", flush=True)


def main():
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8000"))
    db().close()  # create tables on boot
    print(f"Grandma Hive listening on {host}:{port} (sample data)", flush=True)
    ThreadingHTTPServer((host, port), Handler).serve_forever()


if __name__ == "__main__":
    main()
