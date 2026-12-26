# Grandma Hive 🐝🧶

**Grandma Hive is a beehive-grandma agent living in a Sprite: she reads the
hive's temperature, humidity and sound, judges how the colony is doing, knits
that judgment into a gloriously ugly sweater, and commits the sweater plus a
hive diary to GitHub — then she sleeps when the bees sleep.**

住在 Sprite 里的蜂箱管家奶奶：读蜂箱温湿度与声音、判断蜂群状态、把状态织成
一件配色灾难的丑毛衣，并经 GitHub connector 把毛衣和蜂箱日记 commit 到公开
仓库；没人敲门时她就睡，敲门就醒。

<!-- TODO before submission: sweater screenshot + demo video link -->

## Demo

- Sprite public URL: https://grandma-hive-cak3h.sprites.app (deployed
  2026-12-26, home + /sweater.svg verified 200, wake-from-suspend 1.99s)
- Code + diary repo: https://github.com/ferrarothomasin-sudo/grandma-hive
  (diary commits land in `diary/YYYY-MM-DD/` via the GitHub connector)
- Demo video: _not recorded yet （未验证）_
- 30-second script: open the URL → knock → she wakes and knits one row →
  today's readings and her verdict → colour/pattern/sleeve legend →
  "Write today's diary" → real GitHub commit link.

## How it works

```
HTTP request (knock)
  -> read today's sample reading
  -> rule engine judges the colony (8 statuses)
  -> knit one sweater row (colour/pattern/sleeves from the readings)
  -> persist to SQLite (knock_log / diary_log) on the Sprite's durable disk
  -> return the page
"Write today's diary"
  -> generate diary.md + sweater.svg locally
  -> commit both via the Fly.io GitHub connector gateway
     (credentials live organisation-side; no secret ever enters the Sprite)
Idle -> the Sprite sleeps. Next knock -> she wakes, sweater intact.
```

Python 3 standard library only — no dependencies, no build step.

## The sweater is data

| Reading | Sweater part | Mapping |
|---|---|---|
| Temperature | Row colour | <5°C deep purple · 5–15 ice blue · 15–25 mustard yellow · 25–33 christmas red · 33–38 bright orange · >38 neon pink |
| Humidity | Row pattern | <35% solid · 35–55 dots · 55–75 snowflakes · 75–85 waves · >85 mold-green circles |
| Sound activity | Sleeve length | <0.2 short · 0.2–0.6 normal · 0.6–0.85 long & droopy · >0.85 floor-length with fringe |

Every knock knits one more row; the sweater *is* the knock history, replayed
from SQLite. Adjacent rows are never colour-coordinated. That is the point.

## Sample data & honesty

**Sample data.** All 14 readings in `samples.json` are fictional demo data —
not real hive monitoring, no real location, no real time series. The status
thresholds are demo heuristics inspired by winter-cluster common sense, **not
a hive-health diagnosis** and not research conclusions. For real beekeeping
decisions, ask a professional. Wiring this to a real sensor feed is future
work.

## Persistence & sleep/wake

SQLite, two tables: `knock_log` (every knock: sample, readings, status,
knitted row) and `diary_log` (one diary per day, unique date, commit URL).
The database sits on the Sprite's durable disk, so the sweater survives
sleep and restarts.

Sleep/wake verification: deployed 2026-12-26; after suspend, first home
request returned 200 in 1.99s with knock count and sweater rows intact.
Three-round timing table: _not measured yet （未验证）_.

## Run it yourself

Locally (Python 3.10+):

```bash
python3 app.py            # http://localhost:8000
python3 test_rules.py     # rule-engine assertions
```

Endpoints: `GET /` page · `POST /api/knock` knit a row ·
`POST /api/sample` demo sample switcher · `POST /api/diary` write diary ·
`GET /sweater.svg` standalone sweater · `GET /api/state` JSON state.

GitHub diary commits go through the Fly.io connector gateway and are **off
by default**. To enable inside a Sprite with a GitHub connector authorised
for that Sprite:

```bash
GRANDMA_GITHUB_CONNECTOR_ENABLED=1
GRANDMA_GATEWAY_BASE=http://sprite.internal/v1/gateway   # Sprites 2
# GRANDMA_GATEWAY_BASE=https://api.sprites.dev/v1/gateway  # Sprites 1
GRANDMA_GITHUB_CONNECTION_ID=<connection id from the dashboard>
GRANDMA_GITHUB_REPO=<owner>/<repo>
```

No token is configured here and none is sent: the gateway authenticates by
Sprite identity. If the connector is not enabled/configured, diary writing
saves files locally and reports the failure — it never fakes a commit.

Sprite deployment (as done 2026-12-26): create the Sprite, put `app.py` +
`samples.json` in `/home/sprite/app/`, register an `http` service
(`sprite-env services create http --cmd python3 --args app.py
--dir /home/sprite/app --http-port 8000 --env PORT=8000,...`), set the
Sprite URL public, authorise the GitHub connector for that Sprite only,
then re-create the service with the `GRANDMA_*` env vars above.

## Built during Hack-mas

Designed 2026-12-25; code written during Fly.io Hack-mas 2026
(2026-12-26 – 2027-01-01 PST), starting 2026-12-26 after 16:00 Beijing time
(= 00:00 PST). Built with AI assistance (Muse); design and verification by
the author.

## License

MIT
