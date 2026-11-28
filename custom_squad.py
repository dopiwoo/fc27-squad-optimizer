"""Optimize custom FUTBIN card pools with chemistry-aware mixed-integer programming.

Card chemistry shape
--------------------
FUT cards only have three chemistry shapes. The rules below were confirmed
against EA FC 27 Ultimate Team; the design slugs were read from real FUTBIN
pages.

* ``standard``   - club + league + nation links, one each. Every promo card uses
                   this: gold/silver/bronze, TOTW, TOTS, evolutions, and
                   **Scream** cards. A Scream card's boosted stats only last for
                   its event week, so it is not a persistent chemistry rule and
                   must not be modelled as one.
* ``icon``       - always 3 chemistry in a preferred position; its club is
                   ignored (FUTBIN stores the shared club ``EA FC ICONS``, so two
                   icons must not club-link); it gives +1 to **every** league in
                   the squad and +1 to its own nation.
* ``hero``       - Heroes and Hall of FUT items. Always 3 chemistry in a
                   preferred position; club ignored (shared ``HERO`` club); gives
                   +1 to its own nation and +1 to its own league, i.e. normal
                   links - only the guaranteed chemistry and the fake club differ.

Chemistry thresholds (confirmed for FC 27): club 2/4/7, league 3/5/8, nation
2/5/8. A manager adds +1 league and +1 nation.

The signal available in a FUTBIN export is the card design slug, so the shape is
inferred from it. Anything else is standard, which is why an unknown or
brand-new promo design is safe by default instead of aborting the run.
``chemistry_type`` on a card overrides the inference when the slug is not
conclusive.

Cards whose design marks them as promotional filler (Ads and Sponsorships) are
never considered for a squad.
"""

import sys
from collections import Counter

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_array

from optimize_squad import POSITIONS, tenths


THRESHOLDS = {"club": (2, 4, 7), "league": (3, 5, 8), "nation": (2, 5, 8)}

# Base designs, kept for the summary output. They are all ``standard``; the
# table is only a label so a wrong classification is easy to spot.
STANDARD_DESIGNS = {"0_gold", "0_silver", "0_bronze", "87_squad_foundations"}

# Design slug token -> chemistry shape, checked in order. Verified slugs:
#   12_base_icon   -> icon   (club "EA FC ICONS")
#   72_base_hero   -> hero   (club "HERO")
#   151_ultimate_scream, 3_team_of_the_week -> standard
DESIGN_TOKENS = (
    ("icon", "icon"),
    ("legend", "icon"),
    ("hall_of_fut", "hero"),
    ("hero", "hero"),
)

# Card designs that must never be considered for a squad. "Ads and Sponsorships"
# cards (design ``69_ads_and_sponsorships``, league "Partners League", club
# "Spiritual Home") are promotional filler: they are not real players and would
# otherwise be picked purely on rating.
DISCARDED_DESIGN_TOKENS = ("ads_and_sponsorships",) + ("advertis", "sponsorship_filler")

IDENTITY_FIELDS = ("nation", "league", "portrait_id", "card_design")


def infer_chemistry_type(card):
    """Return the chemistry shape of a card: ``standard``, ``icon`` or ``hero``.

    An explicit ``chemistry_type`` always wins. Otherwise the design slug decides;
    anything not recognised as an icon/hero is standard, which covers Scream and
    every other promo card.
    """
    explicit = card.get("chemistry_type")
    if explicit is not None:
        if explicit not in {"standard", "icon", "hero"}:
            raise ValueError(f"Invalid chemistry_type for card {card['id']}")
        return explicit
    design = str(card.get("card_design") or "").lower()
    for token, kind in DESIGN_TOKENS:
        if token in design:
            return kind
    return "standard"


def extract_custom_scores(card, basic_only=False):
    ratings = card["ratings"]
    if not isinstance(ratings, dict):
        raise ValueError(f"Missing FUTBIN ratings for card {card['id']}")
    no_chem = ratings["ratingsForNoChemistry"]
    eligible = {entry["positionId"] for entry in no_chem}
    if not eligible or not eligible <= POSITIONS or len(eligible) != len(no_chem):
        raise ValueError(f"Invalid eligible positions for card {card['id']}")
    if basic_only and "GK" in eligible and eligible != {"GK"}:
        raise ValueError(f"Mixed goalkeeper and outfield positions for card {card['id']}")
    basic_style = "GK Basic" if eligible == {"GK"} else "Basic"
    scores = {}

    def add(entries, level, style):
        if {entry["positionId"] for entry in entries} != eligible or len(entries) != len(eligible):
            raise ValueError(f"Incomplete positions for card {card['id']}, chemistry {level}")
        for entry in entries:
            if not entry["topRatings"]:
                raise ValueError(f"Missing role ratings for card {card['id']}")
            key = entry["positionId"], level
            for role in entry["topRatings"]:
                detail = {"score": tenths(role["rating"]), "role": role["roleName"],
                          "role_level": role["roleLevel"], "chemistry_style": style}
                if key not in scores or detail["score"] > scores[key]["score"]:
                    scores[key] = detail

    add(no_chem, 0, basic_style if basic_only else "Any")
    seen = set()
    styles = {1: set(), 2: set(), 3: set()}
    for entry in ratings["ratingsPerChemistry"]:
        level, style = entry["chemistryLevel"], entry["chemistryStyleName"]
        if level not in styles or (level, style) in seen:
            raise ValueError(f"Invalid or duplicate chemistry style for card {card['id']}")
        seen.add((level, style))
        styles[level].add(style)
        if not basic_only or style == basic_style:
            add(entry["ratingsPerPosition"], level, style)
    if not styles[1] or styles[1] != styles[2] or styles[1] != styles[3]:
        raise ValueError(f"Incomplete chemistry styles for card {card['id']}")
    if basic_only and basic_style not in styles[1]:
        raise ValueError(f"Missing {basic_style} ratings for card {card['id']}")
    return scores


def has_card_identity(export):
    """True when every card carries the club/league/nation data chemistry needs."""
    cards = export.get("players")
    if not isinstance(cards, list) or not cards:
        return False
    return all(all(field in card for field in IDENTITY_FIELDS) for card in cards)


def discard_cards(export, tokens):
    """Remove cards whose design matches ``tokens``; return the rest and the dropped ones.

    Ads and Sponsorships cards are promotional filler rather than real players, so
    they must never end up in the optimized squad. ``requested_ids`` is narrowed to
    match, otherwise ``prepare_custom_pool`` would reject the export.
    """
    cards = export.get("players")
    if not isinstance(cards, list):
        return export, []
    dropped, kept = [], []
    for card in cards:
        design = str(card.get("card_design") or "").lower()
        (dropped if any(token in design for token in tokens) else kept).append(card)
    if not dropped:
        return export, []
    filtered = dict(export)
    filtered["players"] = kept
    requested = export.get("requested_ids")
    if isinstance(requested, list):
        keep_ids = {str(card["id"]) for card in kept}
        filtered["requested_ids"] = [value for value in requested if str(value) in keep_ids]
    return filtered, dropped


def describe_discarded(dropped):
    counts = Counter(card.get("card_design") or "?" for card in dropped)
    return ", ".join(f"{design} x{n}" for design, n in sorted(counts.items()))


def prepare_custom_pool(export, basic_only=False):
    if export.get("complete") is not True:
        raise ValueError("A complete collector export is required; finish collecting and save it again.")
    cards = export.get("players")
    if not isinstance(cards, list) or not cards:
        raise ValueError("Player pool is empty.")
    if not has_card_identity(export):
        raise ValueError(
            "This export carries no club/league/nation identity, so chemistry cannot "
            "be computed. Re-collect it with the updated extension (the listing "
            "collector now stores full card identity) or use the Custom IDs panel.")
    requested = export.get("requested_ids")
    if requested is not None:
        ids = [str(card["id"]) for card in cards]
        if (len(set(ids)) != len(ids) or len(ids) != len(requested)
                or set(ids) != {str(i) for i in requested}):
            raise ValueError("Collected card IDs must match the unique requested IDs.")
    pool = []
    for card in cards:
        chemistry_type = infer_chemistry_type(card)
        entry = dict(card)
        for category in THRESHOLDS:
            value = entry.get(category)
            if value is None and category == "club" and chemistry_type != "standard":
                # Icons and Heroes have no club on their card.
                entry[category] = {"id": None, "name": "No club"}
                continue
            if not isinstance(value, dict) or not value.get("id") or not value.get("name"):
                raise ValueError(f"Missing {category} for card {card['id']} "
                                 f"(design {card.get('card_design')!r})")
        if not entry.get("portrait_id"):
            raise ValueError(f"Missing player identity for card {card['id']}")
        entry["chemistry_type"] = chemistry_type
        entry["scores"] = extract_custom_scores(entry, basic_only=basic_only)
        pool.append(entry)
    if len({card["portrait_id"] for card in pool}) < 11:
        raise ValueError("At least 11 distinct player identities are required.")
    return pool


def describe_designs(pool):
    """One-line summary of every design in the pool and the shape it got."""
    counts = Counter((card.get("card_design") or "?", card["chemistry_type"])
                     for card in pool)
    return ", ".join(f"{design} x{n} -> {kind}"
                     for (design, kind), n in sorted(counts.items()))



class Model:
    def __init__(self):
        self.cost = []
        self.rows = []
        self.lower = []
        self.upper = []

    def variable(self, score=0):
        index = len(self.cost)
        self.cost.append(-score)
        return index

    def constraint(self, terms, lower=-np.inf, upper=np.inf):
        self.rows.append(terms)
        self.lower.append(lower)
        self.upper.append(upper)

    def solve(self):
        rows, columns, values = [], [], []
        for i, terms in enumerate(self.rows):
            for j, value in terms.items():
                if value:
                    rows.append(i)
                    columns.append(j)
                    values.append(value)
        matrix = coo_array((np.array(values, dtype=float),
                            (np.array(rows, dtype=np.int32), np.array(columns, dtype=np.int32))),
                           shape=(len(self.rows), len(self.cost))).tocsc()
        return milp(np.array(self.cost), integrality=np.ones(len(self.cost)),
                    bounds=Bounds(0, 1),
                    constraints=LinearConstraint(matrix, self.lower, self.upper),
                    options={"mip_rel_gap": 0.0})


def chemistry_counts(players, manager):
    counts = {category: Counter() for category in THRESHOLDS}
    for card in players:
        counts["nation"][card["nation"]["id"]] += 1
        if card["chemistry_type"] == "standard" and (card.get("club") or {}).get("id"):
            counts["club"][card["club"]["id"]] += 1
        if card["chemistry_type"] != "icon":
            counts["league"][card["league"]["id"]] += 1
    icons = sum(card["chemistry_type"] == "icon" for card in players)
    for league in {card["league"]["id"] for card in players}:
        counts["league"][league] += icons
    counts["league"][manager["league"]["id"]] += 1
    counts["nation"][manager["nation"]["id"]] += 1
    return counts


def player_chemistry(card, counts):
    if card["chemistry_type"] in {"icon", "hero"}:
        return 3
    return min(3, sum(counts[category][card[category]["id"]] >= threshold
                      for category, thresholds in THRESHOLDS.items() for threshold in thresholds))


BENCH_OUTFIELD = 6
BENCH_GOALKEEPERS = 1


def select_reserves(pool, starters):
    """Pick the bench: 6 outfield players plus 1 goalkeeper, all at zero chemistry.

    Each candidate is scored for its best listed position, and the goalkeeper is
    chosen together with the outfield six so the combination that maximises the
    bench total wins - not the best keeper in isolation.
    """
    starter_ids = {player["id"] for player in starters}
    starter_identities = {card["portrait_id"] for card in pool if card["id"] in starter_ids}
    candidates = {}
    for card in pool:
        identity = card["portrait_id"]
        if identity in starter_identities:
            continue
        for (position, level), detail in card["scores"].items():
            if level != 0:
                continue
            category = "GK" if position == "GK" else "outfield"
            reserve = {"position": position, "id": card["id"], "title": card["title"],
                       "url": card["url"], "chemistry": 0, "score": detail["score"] / 10,
                       "role": detail["role"], "role_level": detail["role_level"],
                       "chemistry_style": detail["chemistry_style"]}
            options = candidates.setdefault(identity, {})
            if category not in options or reserve["score"] > options[category]["score"]:
                options[category] = reserve

    def rank(players):
        return sorted(players, key=lambda player: (-player["score"], player["id"]))

    total_reserves = BENCH_GOALKEEPERS + BENCH_OUTFIELD
    best = None
    for identity, options in candidates.items():
        if "GK" not in options:
            continue
        outfield = rank([other["outfield"] for key, other in candidates.items()
                         if key != identity and "outfield" in other])[:BENCH_OUTFIELD]
        if len(outfield) != BENCH_OUTFIELD:
            continue
        selected = rank([options["GK"], *outfield])
        total = sum(round(player["score"] * 10) for player in selected)
        if best is None or total > best[0]:
            best = total, selected
    if best is None:
        raise ValueError(
            f"A bench of {BENCH_OUTFIELD} outfield players and {BENCH_GOALKEEPERS} "
            "goalkeeper needs at least that many spare players besides the XI.")
    return best[1]


def solve_custom_formation(name, slots, pool):
    if len(slots) != 11 or slots.count("GK") != 1 or not set(slots) <= POSITIONS:
        raise ValueError(f"Invalid formation slots: {name}")
    model = Model()
    choices = {}
    for i, card in enumerate(pool):
        for (position, level), detail in card["scores"].items():
            if position in slots and (card["chemistry_type"] == "standard" or level == 3):
                choices[i, position, level] = model.variable(detail["score"])

    # Bucket the choice variables once; the naive "scan every variable for every
    # card/position/key" version is O(items * variables) and dominates the run
    # time on a large pool.
    by_position = {}
    by_card = {}
    by_card_level = {}
    for (i, position, level), var in choices.items():
        by_position.setdefault(position, {})[var] = 1
        by_card.setdefault(i, {})[var] = 1
        by_card_level.setdefault((i, level), []).append(var)

    for position, number in Counter(slots).items():
        model.constraint(by_position.get(position, {}), number, number)
    groups = {}
    for i, card in enumerate(pool):
        groups.setdefault(card["portrait_id"], []).append(i)
    for indices in groups.values():
        combined = {}
        for index in indices:
            combined.update(by_card.get(index, {}))
        model.constraint(combined, upper=1)

    managers = {}
    thresholds = {}
    contributing_by_key = {category: {} for category in THRESHOLDS}
    for category, limits in THRESHOLDS.items():
        if category == "club":
            ids = {card["club"]["id"] for card in pool
                   if card["chemistry_type"] == "standard" and (card.get("club") or {}).get("id")}
        else:
            ids = {card[category]["id"] for card in pool}
        contributing_by_key[category] = {key: {} for key in ids}
        if category != "club":
            manager_ids = ids
            if category == "league":
                manager_ids = {card["league"]["id"] for card in pool
                               if card["chemistry_type"] != "icon"}
                if not manager_ids:
                    manager_ids = {None}
            managers[category] = {key: model.variable() for key in manager_ids}
            model.constraint({v: 1 for v in managers[category].values()}, 1, 1)

    league_keys = list(contributing_by_key["league"])
    for (i, position, level), var in choices.items():
        card = pool[i]
        bucket = contributing_by_key["nation"].get(card["nation"]["id"])
        if bucket is not None:
            bucket[var] = 1
        club = card.get("club") or {}
        if card["chemistry_type"] == "standard" and club.get("id") is not None:
            bucket = contributing_by_key["club"].get(club["id"])
            if bucket is not None:
                bucket[var] = 1
        if card["chemistry_type"] == "icon":
            # An icon counts towards every league present in the squad.
            for key in league_keys:
                contributing_by_key["league"][key][var] = 1
        else:
            bucket = contributing_by_key["league"].get(card["league"]["id"])
            if bucket is not None:
                bucket[var] = 1

    for category, limits in THRESHOLDS.items():
        for key, contributing in contributing_by_key[category].items():
            if category != "club" and key in managers[category]:
                contributing[managers[category][key]] = 1
            for threshold in limits:
                indicator = model.variable()
                thresholds[category, key, threshold] = indicator
                model.constraint({**contributing, indicator: -threshold}, lower=0)
                model.constraint({**contributing, indicator: -(12 - threshold + 1)}, upper=threshold - 1)

    for i, card in enumerate(pool):
        if card["chemistry_type"] != "standard":
            continue
        total = {thresholds[category, card[category]["id"], threshold]: 1
                 for category, limits in THRESHOLDS.items() for threshold in limits}
        for level in range(4):
            selected = by_card_level.get((i, level))
            if not selected:
                continue
            model.constraint({**total, **{v: -9 for v in selected}}, lower=level - 9)
            if level < 3:
                model.constraint({**total, **{v: 9 for v in selected}}, upper=level + 9)

    result = model.solve()
    if result.status == 2:
        return None
    if result.status != 0 or result.x is None:
        raise ValueError(f"Solver did not prove optimality for {name}: {result.message}")
    selected = [(i, p, k) for (i, p, k), var in choices.items() if result.x[var] > 0.5]
    selected_cards = [pool[i] for i, _, _ in selected]
    manager = {}
    for category in ("league", "nation"):
        key = next(key for key, var in managers[category].items() if result.x[var] > 0.5)
        manager[category] = (next(card[category] for card in pool if card[category]["id"] == key)
                             if key is not None else {"id": None, "name": "Any league"})
    counts = chemistry_counts(selected_cards, manager)
    if len(selected) != 11 or Counter(p for _, p, _ in selected) != Counter(slots):
        raise ValueError(f"Solver returned invalid lineup for {name}")
    players = []
    for i, position, level in selected:
        card = pool[i]
        if player_chemistry(card, counts) != level:
            raise ValueError(f"Chemistry verification failed for card {card['id']}")
        detail = card["scores"][position, level]
        if card["chemistry_type"] == "standard":
            links = {category: counts[category][card[category]["id"]]
                     for category in THRESHOLDS}
        else:
            links = {"note": f"{card['chemistry_type']}: always 3"}
        players.append({"position": position, "id": card["id"], "title": card["title"],
                        "url": card["url"], "chemistry": level, "score": detail["score"] / 10,
                        "role": detail["role"], "role_level": detail["role_level"],
                        "chemistry_style": detail["chemistry_style"], "links": links})
    order = {position: index for index, position in enumerate(dict.fromkeys(slots))}
    players.sort(key=lambda player: order[player["position"]])
    total = sum(pool[i]["scores"][p, k]["score"] for i, p, k in selected)
    if abs(total + result.fun) > 1e-5:
        raise ValueError(f"Objective verification failed for {name}")
    return {"formation": name, "total_tenths": total, "manager": manager, "players": players}


def optimize_custom(export, formation_data, basic_only=False, drop_designs=()):
    tokens = tuple(DISCARDED_DESIGN_TOKENS) + tuple(drop_designs or ())
    export, dropped = discard_cards(export, tokens)
    if dropped:
        print(f"discarded {len(dropped)} card(s) that are not real players: "
              f"{describe_discarded(dropped)}", file=sys.stderr)
        if not export.get("players"):
            raise ValueError("Every card in the pool was discarded as non-player; "
                             "collect a different pool.")
    pool = prepare_custom_pool(export, basic_only=basic_only)
    squad_size = 11 + BENCH_OUTFIELD + BENCH_GOALKEEPERS
    if len({card["portrait_id"] for card in pool}) < squad_size:
        raise ValueError(f"At least {squad_size} distinct players are required for a squad "
                         f"of 11 starters and a {BENCH_OUTFIELD}+{BENCH_GOALKEEPERS} bench.")
    print(f"card designs: {describe_designs(pool)}", file=sys.stderr)
    formations = formation_data.get("formations")
    if not isinstance(formations, dict) or not formations:
        raise ValueError("No formation definitions provided.")
    results, infeasible = [], []
    for name, slots in formations.items():
        result = solve_custom_formation(name, slots, pool)
        if result is None:
            infeasible.append(name)
        else:
            results.append(result)
    if not results:
        raise ValueError("No formation can be filled from this pool.")
    results.sort(key=lambda result: (-result["total_tenths"], result["formation"]))
    best = results[0]["total_tenths"]
    for result in results:
        if result["total_tenths"] != best:
            continue
        result["reserves"] = select_reserves(pool, result["players"])
    return {"objective": "Sum of 11 FUTBIN position/role ratings at actual chemistry",
            "chemistry_style_mode": "Basic only (GK Basic for goalkeepers)" if basic_only else "Best available",
            "chemistry_rules": {"standard": "club + league + nation (includes Scream and every promo)",
                                "icon": "no club, counts towards every league",
                                "hero": "no club, league + nation only"},
            "discarded_designs": sorted({card.get("card_design") or "?" for card in dropped}),
            "player_source": export["source"], "formation_source": formation_data.get("source"),
            "cards": len(pool), "cards_discarded": len(dropped),
            "player_identity": "FUTBIN portrait ID (identity approximation)",
            "manager_assumption": "Any manager nationality and any league consumable are available",
            "formations_evaluated": len(formations), "infeasible_formations": infeasible,
            "best_total": best / 10,
            "best_squads": [{**{k: v for k, v in result.items() if k != "total_tenths"},
                             "total": result["total_tenths"] / 10}
                            for result in results if result["total_tenths"] == best],
            "formation_totals": [{"formation": r["formation"], "total": r["total_tenths"] / 10}
                                 for r in results]}
