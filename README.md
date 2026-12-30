# FC 27 squad optimizer

Collect FC 27 card data from FUTBIN with a browser extension, then let a Python
optimizer pick the best formation, starting XI and bench.

```
edge-extension/   browser collector -> saves futbin-*.json
data/             collector exports, synced clubs and optimizer results
optimize_squad.py entry point       -> data/best-squad.json
custom_squad.py   chemistry-aware MILP optimizer (club / custom pools)
sbc_pick.py       choose the best SBC rewards to add -> data/sbc-picks.json
futbin-formations.json   captured FC 27 formation slot layouts
```

## 1. Collect (Edge extension)

FUTBIN is protected by a Cloudflare managed challenge, so the collector runs
inside your own logged-in browser. Load it once: open `edge://extensions`,
enable *Developer mode*, click *Load unpacked*, pick `edge-extension/`. Then
click the toolbar icon on a supported FC 27 page to open the panel.

| Goal | Page to open | Use |
| --- | --- | --- |
| Your personal club | `futbin.com/27/my-club/club-players` (any club filters, or none) | *List IDs* -> `diff_players.py` -> *Collect IDs*, or *Collect all* -> *Save JSON* |
| A league / pool | `futbin.com/27/players` **with at least one filter** | *Collect all* -> *Save JSON* |
| Specific cards | `futbin.com/27/players` | *Custom IDs* -> search or paste IDs -> *Collect* -> *Save JSON* |
| SBC reward players | `futbin.com/27/squad-building-challenges/Players` | *Collect SBC players* -> *Save JSON* |

Evolution cards use FUTBIN ids like `824_257` (base player id plus the evolution
path id) or an opaque c-prefixed id like `c92563656`. Both forms are supported
by the club, listing and *Custom IDs* collectors; paste the full id (including
the underscore or leading `c`).

Collector exports are saved as `futbin-*.json`. Move them into `data/` before
running the Python scripts. All collector, club and optimizer JSON files live
in `data/`; the formation file `futbin-formations.json` stays in the project
root.

The SBC collector reads every page of the SBC Players listing and saves the
full card data for its reward players using the same custom-card export format.
Each player also includes `sbc_set_id` and the SBC's required `sbc_item_score`.

The club collector keeps FUTBIN's own club filters on every page it reads. Both
`futbin.com/27/my-club/club-players?ovr=90plus&ovr=85to89&ovr=80to84` and
`futbin.com/27/my-club/club-players?type=gold&type=special` collect only the
matching cards, and the saved `club_source` records the filtered URL (with
`club_filtered` marking it as filtered). Leave every filter off to collect the
whole club. Filtered exports are still chemistry-aware - just leave enough
players to fill the XI and the 7-man bench.

The collector runs **one request at a time with a 1.0 s nominal gap** (the gap is
jittered to 0.85x-1.45x, so request starts are 0.85-1.45 s apart and the average
is roughly 0.9 requests/s with no bursts). A club item costs two requests
(spotlight + player page), so a 400-item club takes about 15 minutes and a
67-item club about 2.5 minutes.

> **Rate limiting:** Cloudflare can still answer `Error - 403. Your client does
> not have permission to access this page at this time` after a long run, which
> lasts several minutes. If that happens, stop, wait 5-15 minutes, and continue -
> **do not reload the tab**, the collected cards live in it; click *Collect all*
> again. The shipped pacing is deliberately conservative; if you need to go
> gentler, raise `WAIT_MS` at the top of `content.js`, `club.js`, `custom.js` and
> `sbc.js` and keep `WORKERS` at 1.

Collection must reach *Complete* before you save: the optimizer rejects exports
that are not marked complete.

## 2. Optimize (Python)

Requires Python 3.10+ with `numpy` and `scipy`.

```powershell
# best formation + XI + 7-man bench (default: 6 outfield + 1 goalkeeper)
python optimize_squad.py --players data/futbin-club-2026-11-28T14-22-10-123Z.json
```

Output goes to `data/custom-best-squad.json` (or `data/best-squad.json` for
listing exports) unless you pass `--output`. An existing output file is
overwritten; pass `--output <path>` to keep a separate result.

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

### Updating the club from List IDs

The club panel's **List IDs** button reads only the club listing pages. It does
not download player data, so it is cheap and gives you:

- opaque club item ids (`c...`)
- display names
- overall, position, card design and portrait metadata

Use `diff_players.py` to compare that list with `data/club.json`:

```powershell
python diff_players.py --club data/club.json --list data/futbin-club-ids-<time>.json
```

It writes:

- `data/needed-club-ids.txt` - new club item ids for **Collect IDs**
- `data/club-synced.json` - the current club with sold cards removed; only
  written when at least one card was added or removed

Matching uses name + version metadata; cards missing from the list are removed,
and cards in the list that are not in `data/club.json` are new. Cards already owned are
not downloaded again.

The List IDs filter may match the club export or be a narrower OVR selection.
For example, a club export collected with
`?ovr=80to84&ovr=85to89&ovr=90plus` can be compared with List IDs collected with
`?ovr=85to89&ovr=90plus`. The list is treated as the current club, so cards
missing from it are removed even if they fall outside the list's OVR bands.
Other filter parameters must be the same.

Paste `data/needed-club-ids.txt` into the club panel's **Collect IDs** box, click
**Collect IDs**, then **Save JSON**. That downloads only the new cards. Merge
them into the synced club:

```powershell
python simulate_add.py --club data/club-synced.json --add data/futbin-club-<time>.json --output data/club-updated.json
python optimize_squad.py --players data/club-updated.json --output data/club-updated-best-squad.json
```

If `data/needed-club-ids.txt` is empty, skip Collect IDs. Use
`data/club-synced.json` when it was written (cards were removed); if there was
no real diff, no synced file is generated and you can keep using
`data/club.json`. A full **Collect all** is still available when you want every
card in one pass, but List IDs avoids downloading cards you already own.

### Seasonal league requirements

For a seasonal objective such as "at least 7 Premier League starters", use the
standalone helper. It leaves `optimize_squad.py` unchanged:

```powershell
python seasonal_requirement.py --players data/club.json --league "Premier League" --min-players 7
```

`--league` accepts a league name or FUTBIN league ID. The count applies to the
11 starting players only - the manager and bench do not count. Add
`--output data/seasonal-best-squad.json` to save the full result. This script is
separate from the normal optimizer, so a temporary seasonal rule never changes a
regular run.

### Picking SBC rewards

Use `sbc_pick.py` to decide which reward players from `data/sbc.json` are worth
adding to the current club:

```powershell
python sbc_pick.py --club data/club.json --sbc data/sbc.json --max-picks 3
```

`--club` is the baseline pool and must not already contain the unowned SBC
rewards. A merged file such as `data/1.json` is the full club + SBC pool, so do
not pass it as `--club`; use the original club export. SBC cards whose IDs are
already in the club are treated as owned and skipped.

For every N from 1 through `--max-picks`, the script reports two lineups:

* **best pick (rating)** - the highest formation rating using exactly N new SBC
  players in the starting XI.
* **best value** - the largest formation-rating gain per 100k of SBC cost, using
  exactly N new SBC players. Cost defaults to the SBC's required
  `sbc_item_score`; use `--cost-field` to compare a different numeric field.
  Item Score is the SBC requirement shown on the FUTBIN listing, not the
  reward card's market price.

Every formation is evaluated for every N and for every value iteration, with
the SBC count enforced in the lineup MILP: each candidate lineup must start
exactly N new SBC players. The baseline is the best squad from the club alone.

Both rankings are monotonic in N. An N-SBC lineup is accepted only if it
strictly improves the formation rating of the previous accepted result for that
same ranking; otherwise that previous squad is kept and the extra pick slots
are unused. For best value, the gain-per-100k optimization is restricted to
exact-N lineups that clear that rating floor. A larger N therefore never
recommends a weaker squad than the previous N for the same ranking.

For example, an exact N=3 trio may be cheaper per rating point but produce a
lower formation rating than the N=2 best-value pair. The optimizer rejects that
downgrade and instead picks the highest-value N=3 trio that does improve the
rating, or keeps the N=2 squad if no improving N=3 trio exists.

Each result records `fallback` (also `worthless`) when the exact-N attempt was
rejected, `previous_total` for the rating floor, and `unused_pick_slots` for
unused SBC places. `picks`, `players`, `cost` and `value_per_100k` describe the
squad actually recommended; `raw_total`, `raw_formation`, `raw_picks` and
`raw_cost` describe the rejected exact-N attempt where one is available. Full
lineups, picks, costs and per-N results are written to `data/sbc-picks.json`
(override with `--output`).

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
python optimize_squad.py --players data/pool.json --drop-design ultimate_scream
```

## Request budget

Every request is a chance to get rate limited, so the cheapest fix is to make
fewer of them rather than make them faster.

| workflow | requests | at ~0.9 req/s |
| --- | --- | --- |
| a 67-item club (2 listing pages + 2 per item) | **~136** | **~2.5 min** |
| full 85+ pool with the listing collector | ~44 listing pages + 1312 player pages = **~1356** | ~26 min |

Ways to spend fewer requests:

* **Collect your club, not the whole game.** A typical club is a couple of
  minutes; an 85+ pool is half an hour.
* **Filter your club.** Collect only the OVR bands or card types you need, e.g.
  `?ovr=90plus&ovr=85to89` or `?type=gold&type=special`; the collector keeps the
  filters on every page, so it only spends requests on matching cards.
* **List IDs first.** Use the club List IDs button and `diff_players.py` so
  Collect IDs downloads only cards that are actually new.
* Narrow the pool before collecting (`player_rating=88-99`, one league, one
  position) instead of pulling everything.
* Collect once and keep the JSON; never re-collect what you already have.
* Never run two collectors at once on the same tab.

### Pacing

The collectors use **one request in flight, on a single shared clock, with a
1.0 s nominal gap** (`WORKERS = 1`, `WAIT_MS = 1000` at the top of
`content.js`, `club.js`, `custom.js` and `sbc.js`). The gap is randomised to
0.85x-1.45x, so request starts are 0.85-1.45 s apart and the average is about
**0.9 requests/s with no bursts**.

Every request in a tab goes through the same pacer (`core.createPacer`): listing
pages, and *both* requests of a club item (the spotlight fragment and the player
page). A worker that needs two requests calls `pace()` again between them, so it
cannot fire a pair back-to-back and slip past the rate.

Two constants:

* `WORKERS` - how many requests may be in flight. It is **1 on purpose**: extra
  workers do not raise the request rate, they only overlap responses, and the
  earlier 4-worker build is what triggered Cloudflare. Leave it at 1.
* `WAIT_MS` - the nominal gap between request starts. This is the rate knob:
  requests/s ≈ 1 / (`WAIT_MS` x 1.15), jittered to 0.85x-1.45x. The shipped
  1000 ms gives ~0.9 req/s; raise it to go slower.

Requests share one clock rather than each sleeping on its own. With a
per-request sleep they would wake at the same instant and fire a burst, which is
worse for a WAF than the average rate suggests. The older 2-worker, 700 ms build
ran at ~1.2 req/s; the current 1-worker, 1000 ms build is ~0.9 req/s.

4 workers at 0.5 s reached ~8 req/s and triggered a Cloudflare rate limit after
about 130 requests, so the shipped setting is about 9x gentler. If you do get
blocked with `Error - 403 ... does not have permission`, stop for 15-30 minutes -
the block is temporary and your account is fine.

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

**Accented player names on legacy consoles** - consoles whose default encoding
cannot represent accented characters may fail when printing player names. Use a
UTF-8-capable terminal.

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
data/               collector exports, synced clubs and optimizer results
edge-extension/
  manifest.json     MV3 manifest, four page-specific collectors
  core.js           DOM/URL contract shared by all four (and mapPool)
  content.js        filtered player listing -> futbin-ratings-*.json
  club.js           My Club listing -> futbin-club-*.json
  custom.js         explicit card IDs -> futbin-custom-*.json
  sbc.js            SBC Players listing -> futbin-sbc-*.json
  formations.js     squad builder -> futbin-formations.json
  background.js     toolbar click -> open the panel
optimize_squad.py   CLI, hybrid optimizer, reporting
custom_squad.py     chemistry-aware MILP optimizer for club/custom pools
sbc_pick.py         compare SBC reward picks and value against the current club
simulate_add.py     merge collected new cards into the synced club
diff_players.py     compare club List IDs with a club export -> new ids + synced club
seasonal_requirement.py  seasonal league-count variant (standalone)
futbin-formations.json   captured formation slot layouts (stays in the project root)
```
