#!/usr/bin/env python3
"""Rule-engine + sample-coverage assertions (DESIGN.md §3.2, §3.3, §5)."""
import os
import tempfile
from collections import Counter
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("GRANDMA_DB_PATH", tempfile.mktemp(suffix=".db"))
import app  # noqa: E402

# §3.2: one case per status_key, incl. priority order
cases = [
    ((2, 60, 0.3), "too_cold"),
    ((40, 50, 0.6), "too_hot"),
    ((20, 90, 0.4), "too_damp"),
    ((22, 28, 0.4), "too_dry"),
    ((26, 60, 0.92), "restless"),
    ((25, 60, 0.04), "too_quiet"),
    ((32, 60, 0.4), "cozy"),
    ((24, 60, 0.4), "watch"),
    # priority: cold beats damp/restless; hot beats damp; damp beats restless
    ((2, 95, 0.95), "too_cold"),
    ((40, 95, 0.95), "too_hot"),
    ((20, 90, 0.95), "too_damp"),
    # cozy boundaries inclusive
    ((28, 45, 0.15), "cozy"),
    ((36, 75, 0.7), "cozy"),
    ((36.1, 60, 0.4), "watch"),
]
for (t, h, s), expected in cases:
    got = app.judge(t, h, s)
    assert got == expected, f"judge({t},{h},{s})={got}, want {expected}"
print(f"judge: {len(cases)} cases OK (8 status_keys + priority + boundaries)")

# §5: 14 samples, all 8 statuses, cozy/watch x3
assert len(app.SAMPLES) == 14, len(app.SAMPLES)
counts = Counter(app.judge(s["temp_c"], s["humidity_pct"], s["sound_activity"])
                 for s in app.SAMPLES)
assert set(counts) == set(app.COPY_EN), counts
assert counts["cozy"] == 3 and counts["watch"] == 3, counts
print(f"samples: 14 OK, status counts {dict(sorted(counts.items()))}")

# §3.4 copy present for every status, both languages
assert set(app.COPY_EN) == set(app.COPY_ZH) and len(app.COPY_EN) == 8
print("copy: EN+ZH for all 8 statuses OK")

# §3.3 mappings
assert app.row_color(2)[0] == "deep purple"
assert app.row_color(10)[0] == "ice blue"
assert app.row_color(20)[0] == "mustard yellow"
assert app.row_color(30)[0] == "christmas red"
assert app.row_color(36)[0] == "bright orange"
assert app.row_color(40)[0] == "neon pink"
assert [app.row_pattern(h) for h in (28, 45, 65, 80, 90)] == \
    ["solid", "dots", "snowflakes", "waves", "mold"]
assert [app.sleeve_tier(s) for s in (0.1, 0.4, 0.7, 0.9)] == \
    ["short", "normal", "long", "floor"]
print("mappings: colour/pattern/sleeve bands OK")

# SVG: standalone, self-contained, labelled
svg = app.sweater_svg([app.knit_row(s) for s in app.SAMPLES[:3]], standalone=True)
assert svg.startswith("<!--") and "sample data" in svg
assert 'xmlns="http://www.w3.org/2000/svg"' in svg
assert "http://" not in svg.split("-->", 1)[1].replace(
    'xmlns="http://www.w3.org/2000/svg"', ""), "external reference in SVG"
print("svg: standalone + sample-data label + no external refs OK")

# connector stub: unconfigured must fail loudly, never fake success
os.environ.pop("GRANDMA_GITHUB_CONNECTOR_ENABLED", None)
try:
    app.github_commit_files([("diary/x/diary.md", "hi")])
    raise AssertionError("unconfigured connector should have raised")
except app.ConnectorNotConfigured as e:
    print(f"connector stub: fails loudly when unconfigured OK ({e})")

# A committed diary keeps its original readings and knitted rows.
with (
    tempfile.TemporaryDirectory() as tmp,
    patch.multiple(app, DB_PATH=":memory:", DIARY_DIR=Path(tmp)),
    closing(app.db()) as conn,
    patch.object(app, "db", return_value=conn),
    patch.object(app, "date") as clock,
    patch.object(app, "github_commit_files", return_value="https://example.org/commit/1") as commit,
):
    clock.today.return_value.isoformat.return_value = "2026-12-26"
    first = app.SAMPLES_BY_ID["winter-01"]
    second = app.SAMPLES_BY_ID["winter-07"]
    app.knock(first)
    saved = app.write_diary(first)
    files = [Path(path) for path in saved["local_files"]]
    original = [path.read_bytes() for path in files]
    app.knock(second)
    repeat = app.write_diary(second)
    assert repeat["already_committed"] and repeat["local_saved"]
    assert repeat["commit_url"] == saved["commit_url"]
    assert repeat["status_key"] == "cozy"
    assert [path.read_bytes() for path in files] == original, "committed diary files changed"
    files[1].unlink()
    assert not app.write_diary(second)["local_saved"]
    commit.assert_called_once()
print("diary: committed files preserved OK")

print("ALL TESTS PASSED")
