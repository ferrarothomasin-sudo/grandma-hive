#!/usr/bin/env python3
"""Rule-engine + sample-coverage assertions (DESIGN.md §3.2, §3.3, §5)."""
import os
import tempfile
from collections import Counter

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

print("ALL TESTS PASSED")
