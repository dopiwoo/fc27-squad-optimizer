# FC 27 squad optimizer

Collect FC 27 card data from FUTBIN with a browser extension, then let a Python
optimizer pick the best formation, starting XI and bench.

```
edge-extension/   browser collector -> saves futbin-*.json
optimize_squad.py entry point       -> best-squad.json
custom_squad.py   chemistry-aware MILP optimizer (club / custom pools)
futbin-formations.json   captured FC 27 formation slot layouts
```

## 1. Collect (Edge extension)

FUTBIN is protected by a Cloudflare managed challenge, so the collector runs
inside your own logged-in browser. Load it once: open `edge://extensions`,
enable *Developer mode*, click *Load unpacked*, pick `edge-extension/`. Then
click the toolbar icon on a supported FC 27 page to open the panel.

| Goal | Page to open | Use |
| --- | --- | --- |
| Your personal club | `futbin.com/27/my-club/club-players` (clear all filters) | *Collect all* -> *Save JSON* |
| A league / pool | `futbin.com/27/players` **with at least one filter** | *Collect all* -> *Save JSON* |
| Specific cards | `futbin.com/27/players` | *Custom IDs* -> search or paste IDs -> *Collect* -> *Save JSON* |

Exports land in your Downloads folder, e.g.
`futbin-club-2026-11-28T14-22-10-123Z.json`.

The collector runs **4 workers at 0.5 s apart per worker (~8 requests/s)**, which
is 8x the original one-request-per-second loop. Each request waits 0.5 s, so a
club item costs two requests (spotlight + player page) and a 400-item club takes
roughly 2 minutes instead of 13.

> **Rate limiting:** at ~8 req/s FUTBIN's Cloudflare sometimes answers
> `Error - 403. Your client does not have permission to access this page at this
> time`, which lasts several minutes. If that happens, stop, wait 5-15 minutes,
> and continue - **do not reload the tab**, the collected cards live in it; click
> *Collect all* again. To collect more gently, edit the constants at the top of
> `content.js`, `club.js`, `custom.js`:
>
> ```js
> const WORKERS = 2;   // was 4
> const WAIT_MS = 1000; // was 500  (~2 req/s)
> ```

Collection must reach *Complete* before you save: the optimizer rejects exports
that are not marked complete.

## 2. Optimize (Python)

Requires Python 3.10+ with `numpy` and `scipy` (the `tiger` env here has both).

```powershell
# best formation + XI + 7-man bench (default: 6 outfield + 1 goalkeeper)
python optimize_squad.py --players futbin-club-2026-11-28T14-22-10-123Z.json
```

Output goes to `custom-best-squad.json` (or `best-squad.json` for listing
exports) unless you pass `--output`. It refuses to overwrite a default output
file - use `--output <path>` to write again.

### From Spyder

`optimize_squad.py` is a plain argparse script, so pass arguments through
Spyder's runner (there is no asyncio involved, so nothing else is needed):

```python
runfile("optimize_squad.py",
        args="--players C:/Users/hlx12/Downloads/futbin-club-2026-11-28T14-22-10-123Z.json")
```

or from the IPython console:

```python
%run optimize_squad.py --players club.json
```

`--players` is required; there is no sample export in the repo. `--formations`
defaults to `futbin-formations.json`.

### Options

| flag | meaning |
| --- | --- |
| `--players PATH` | collector export to optimize (required) |
| `--formations PATH` | formation definitions (default `futbin-formations.json`) |
| `--output PATH` | where to write the result |
| `--drop-design TOKEN` | also discard cards whose design slug contains TOKEN (repeatable) |
| `--explain` | show each starter's club/league/nation link counts |
| `--basic-only` | assume Basic chemistry styles only |

Every formation in `futbin-formations.json` is always evaluated and the best one
wins, so there is no flag for that. Each starter is printed with the chemistry
role and style the optimizer actually chose for them (e.g. `Advanced Forward /
Finisher`), which is the best available for their chemistry level.

Everything except `--players`, `--formations` and `--output` requires a pool with
card identity - a club export, a custom-ID export, or a listing export made with
the current extension. A plain older listing export is optimized differently: it
maximizes printed ratings at chemistry 3 and takes no bench, because it carries
no club/league/nation data.

### Output

```
Best FUTBIN total: 927.6

4-3-2-1
  Manager: Chile / Premier League
  CAM Jamal Musiala                 89.5 chem 3  Playmaker / Engine
  ...
  Reserves (zero chemistry; best listed position):
  CM  Rodrigo Zalazar               82.4  Playmaker+
  ...
  GK  Wojciech Szczęsny             77.4  Goalkeeper
```

The JSON contains every evaluated formation's total (`formation_totals`), the
winning squads (`best_squads`), and the infeasible formations.

## Card types and chemistry rules

The rules below are the EA FC 27 Ultimate Team rules, confirmed by hand; every
slug was read from a real saved FUTBIN page, not guessed.

| shape | verified design | rule |
| --- | --- | --- |
| **standard** | `3_team_of_the_week`, `151_ultimate_scream`, `0_gold`, `0_silver`, `0_bronze`, `87_squad_foundations` | club + league + nation links, one each |
| **icon** | `12_base_icon` | always 3 chemistry in a preferred position; club ignored; gives **+1 to every league** and +1 to its own nation |
| **hero** | `72_base_hero`, and any `hall_of_fut` design | always 3 chemistry in a preferred position; club ignored; gives +1 to its own nation and +1 to its own league |
| **discarded** | `69_ads_and_sponsorships` | never selected (see below) |

Chemistry thresholds, confirmed for FC 27: **club 2/4/7, league 3/5/8, nation
2/5/8**, and a manager adds +1 league and +1 nation.

**Scream cards are standard on purpose.** Their boosted stats only last for the
event week, so the boost is not a persistent chemistry rule and must not be
modelled as one - an Ultimate Scream card links through its club, league and
nation like any gold card.

**Icons and Heroes carry a fake club in FUTBIN's data** - `EA FC ICONS` for icons
and `HERO` for heroes (and Hall of FUT). Every card of that kind shares it, so
counting it would make every icon club-link with every other icon. The optimizer
ignores the club for those shapes; that is the only reason the club is read at
all for them.

Anything the slug logic does not recognise falls back to **standard**, so a new
or renamed promo never blocks a run. Every run prints the classification it
used, so a mistake is visible before you act on the squad:

```
card designs: 12_base_icon x1 -> icon, 151_ultimate_scream x1 -> standard,
              3_team_of_the_week x2 -> standard, 72_base_hero x1 -> hero, ...
```

If FUTBIN's slug is inconclusive for a card, override it in the export JSON:

```json
{ "id": "24161", "card_design": "2_scream_team_1", "chemistry_type": "standard" }
```

`chemistry_type` accepts `standard`, `icon` or `hero` and always wins over the
slug.

**Position assumption:** an icon/hero is only ever placed in a position it has
FUTBIN ratings for, so it is always "in a preferred position" and always gets the
guaranteed 3 chemistry.

### Checking a squad against the game

`--explain` prints the link counts behind every starter's chemistry, so you can
compare it with what the game shows:

```
  CAM Jamal Musiala      89.5 chem 3  Playmaker / Engine    [club 2 league 3 nation 4]
  CAM Diego Maradona     95.9 chem 3  Shadow Striker+ / ...  [icon: always 3]
  ST  David Ginola       94.6 chem 3  Advanced Forward / ... [hero: always 3]
  CM  Alexia Putellas    96.3 chem 2  Playmaker++ / Artist  [club 1 league 3 nation 2]
  CB  Murillo Costa ...  81.2 chem 1  Stopper / Sentinel    [club 1 league 3 nation 1]
```

Each category scores 1 point per threshold reached - club 2/4/7, league 3/5/8,
nation 2/5/8 - capped at 3. In the example above Putellas gets her 2 points from
league 3 (1) and nation 2 (1); Murillo gets 1 from league 3 only.

## Cards that are never selected

**Ads and Sponsorships** cards (`69_ads_and_sponsorships`, league `Partners
League`, club `Spiritual Home`) are promotional filler, not real players, so
they are removed from the pool before the solver runs and can never appear in
the XI or on the bench:

```
discarded 1 card(s) that are not real players: 69_ads_and_sponsorships x1
```

The run reports them in `cards_discarded` and `discarded_designs`, and there is
an escape hatch for any future filler design - `--drop-design TOKEN` discards
cards whose design slug contains `TOKEN`, and can be repeated:

```powershell
python optimize_squad.py --players pool.json --drop-design ultimate_scream
```

## Request budget

Every request is a chance to get rate limited, so the cheapest fix is to make
fewer of them rather than make them faster.

| workflow | requests | at ~1.2 req/s |
| --- | --- | --- |
| a 67-item club (2 listing pages + 2 per item) | **~136** | **~2 min** |
| full 85+ pool with the listing collector | ~44 listing pages + 1312 player pages = **~1356** | ~19 min |

Ways to spend fewer requests:

* **Collect your club, not the whole game.** A club is a couple of minutes; an
  85+ pool is a quarter of an hour.
* Narrow the pool before collecting (`player_rating=88-99`, one league, one
  position) instead of pulling everything.
* Collect once and keep the JSON; never re-collect what you already have.
* Never run two collectors at once on the same tab.

### Pacing

The collectors use **2 requests in flight, one every ~700 ms, on a single shared
clock** - measured **1.1-1.2 requests/s with no bursts**
(`WORKERS = 2`, `WAIT_MS = 700` at the top of `content.js`, `club.js` and
`custom.js`).

Every request in a tab goes through the same pacer (`core.createPacer`): listing
pages, and *both* requests of a club item (the spotlight fragment and the player
page). A worker that needs two requests calls `pace()` again between them, so it
cannot fire a pair back-to-back and slip past the rate.

Two knobs with two different jobs:

* `WORKERS` - how many requests may be in flight at once. Only hides latency;
  it does **not** raise the request rate.
* `WAIT_MS` - the minimum gap between requests. This is the rate knob:
  requests/s ≈ 1 / (`WAIT_MS` x 1.15), jittered to 0.85x-1.45x.

Workers share one clock rather than each sleeping on their own. With a
per-worker sleep they all wake at the same instant and fire a burst of `WORKERS`
requests together, which is worse for a WAF than the average rate suggests.
Measured with 10 items and an 800 ms page:

```
club-style (2 requests/item): 20 requests in 17.5 s = 1.14 req/s, peak 2 in flight
listing-style (1 request/item): 10 requests in 8.9 s = 1.13 req/s, peak 2 in flight
```

4 workers at 0.5 s reached ~8 req/s and triggered a Cloudflare rate limit after
about 130 requests, so the shipped setting is ~7x gentler. If you do get blocked
with `Error - 403 ... does not have permission`, stop for 15-30 minutes - the
block is temporary and your account is fine.

## Known limitations

**Exports need card identity for chemistry.** A chemistry-aware run needs
`nation`, `league`, `portrait_id` and `card_design` on every card (icons and
heroes have no club, which is fine). The current listing collector stores all of
them, so a fresh collection works. An export made with an older build only has
`id, overall, position, ratings, title, url`; the optimizer refuses it with:

```
Error: The export must be filtered to exactly one FUTBIN league. This export also
carries no card identity (club/league/nation), so chemistry cannot be applied.
Re-collect it with the current extension ... (Found card fields: id, overall, position,
ratings, title, url.)
```

Re-collect that pool with the current extension (same filters, same duration -
the extra fields come from the player page it was already fetching) or use the
*Custom IDs* panel. Collection resumes in the same tab: if it stops, click
*Collect all* again and it skips what is already in memory. Do not reload the
tab.

**Big pools take longer.** The whole pool is always evaluated against every
formation - there is no trimming and no single-formation shortcut - and the MILP
proves optimality for each one. Measured:

| pool | time / formation | all 29 formations |
| --- | --- | --- |
| 67 cards (a typical club) | ~1.8 s | ~53 s |
| 1273 cards (85+ whole-game pool) | ~17 s | ~8-10 min |

To search a smaller space, collect a smaller pool - the optimizer no longer has
a way to skip formations.

**Accented player names crash the console** - on a Chinese-locale Windows
console the original print path raises
`'gbk' codec can't encode character ... illegal multibyte sequence` as soon as a
name like *Szczęsny* appears, and can truncate the run. Fix it for the session:

```powershell
$env:PYTHONIOENCODING = "utf-8"; chcp 65001 > $null
```

Spyder's console is UTF-8 already, so this mostly affects the terminal.

## Notes on the model

* The squad is always 11 starters plus a fixed bench of **6 outfield players and
  1 goalkeeper** (`BENCH_OUTFIELD` / `BENCH_GOALKEEPERS` in `custom_squad.py`,
  should you ever want a different shape). Bench players are scored at zero
  chemistry for their best listed position, and the keeper is chosen together
  with the outfield six so the best total wins rather than the best keeper.
* A player's identity is the FUTBIN portrait ID, so two versions of the same
  player never appear in one squad.
* The objective is the sum of the 11 starters' FUTBIN role ratings at the
  chemistry they actually reach; the bench is a secondary objective.
* Chemistry thresholds: club 2/4/7, league 3/5/8, nation 2/5/8, and the manager
  is assumed to be a free choice of any nationality and league.

## Layout

```
edge-extension/
  manifest.json     MV3 manifest, three page-specific collectors
  core.js           DOM/URL contract shared by all three (and mapPool)
  content.js        filtered player listing -> futbin-ratings-*.json
  club.js           My Club listing -> futbin-club-*.json
  custom.js         explicit card IDs -> futbin-custom-*.json
  formations.js     squad builder -> futbin-formations.json
  background.js     toolbar click -> open the panel
optimize_squad.py   CLI, hybrid optimizer, reporting
custom_squad.py     chemistry-aware MILP optimizer for club/custom pools
futbin-formations.json   captured formation slot layouts
```
