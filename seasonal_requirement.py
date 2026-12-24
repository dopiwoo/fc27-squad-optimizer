"""Optimize a club pool with a seasonal league-count requirement.

Example
-------
    python seasonal_requirement.py --players data/club.json
    python seasonal_requirement.py --players data/club.json --league "Premier League" --min-players 7

The requirement counts the 11 starting players only; the manager and bench are
not counted. The permanent optimizer (optimize_squad.py) is unchanged: this
standalone script duplicates its chemistry model with one extra constraint, so
a seasonal rule never affects normal runs.

--league accepts a FUTBIN league name (case-insensitive) or numeric league ID.
--output writes the full result JSON; without it, the script only prints.
"""

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path

from custom_squad import (DISCARDED_DESIGN_TOKENS, Model, THRESHOLDS,
                          chemistry_counts, describe_discarded, discard_cards,
                          player_chemistry, prepare_custom_pool, select_reserves)
from optimize_squad import POSITIONS, load_json

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass


def short_name(title):
    return str(title).split(" - Prices, Stats", 1)[0]


def resolve_league(pool, value):
    """Return (league_id, name) for a FUTBIN league name or numeric ID."""
    value = str(value).strip()
    leagues = {}
    for card in pool:
        league = card["league"]
        leagues[str(league["id"])] = league["name"]
    if value.isdigit():
        if value not in leagues:
            raise ValueError(f"League ID {value} is not in this pool.")
        return value, leagues[value]
    matches = [(league_id, name) for league_id, name in leagues.items()
               if name.casefold() == value.casefold()]
    if not matches:
        raise ValueError(f"League {value!r} is not in this pool.")
    if len(matches) > 1:
        raise ValueError(f"League name {value!r} matches multiple IDs: {matches}")
    return matches[0]


def solve_with_requirement(name, slots, pool, league_id, min_starters):
    """custom_squad.solve_custom_formation plus a minimum league-count constraint.

    Keep this in sync with custom_squad.py if the chemistry model changes. It is
    intentionally duplicated so the seasonal requirement never changes a normal
    optimize_squad.py run.
    """
    if len(slots) != 11 or slots.count("GK") != 1 or not set(slots) <= POSITIONS:
        raise ValueError(f"Invalid formation slots: {name}")
    model = Model()
    choices = {}
    for i, card in enumerate(pool):
        for (position, level), detail in card["scores"].items():
            if position in slots and (card["chemistry_type"] == "standard" or level == 3):
                choices[i, position, level] = model.variable(detail["score"])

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

    # Seasonal requirement: at least N selected starters from this league. Each
    # selected card contributes exactly one choice variable, so the sum is the
    # number of starters from the league.
    required = {var: 1 for (i, _, _), var in choices.items()
                if str(pool[i]["league"]["id"]) == league_id}
    model.constraint(required, lower=min_starters)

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
    required_count = sum(1 for i, _, _ in selected
                         if str(pool[i]["league"]["id"]) == league_id)
    if required_count < min_starters:
        raise ValueError(f"Solver returned only {required_count} required-league "
                         f"starters, expected at least {min_starters}")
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
    return {"formation": name, "total_tenths": total, "manager": manager,
            "players": players, "required_count": required_count}


def links_text(player):
    links = player.get("links") or {}
    if "note" in links:
        return f"  [{links['note']}]"
    return (f"  [club {links['club']} league {links['league']} "
            f"nation {links['nation']}]")


def result_document(export, formations_data, pool, dropped, results, infeasible,
                    league_id, league_name, min_starters):
    best = results[0]["total_tenths"]
    return {
        "objective": "Sum of 11 FUTBIN position/role ratings at actual chemistry, "
                     "with a league-count requirement",
        "requirement": {
            "league_id": league_id,
            "league": league_name,
            "min_starters": min_starters,
            "applies_to": "starting XI",
            "best_starters": results[0]["required_count"],
        },
        "player_source": export.get("source"),
        "formation_source": formations_data.get("source"),
        "cards": len(pool),
        "cards_discarded": len(dropped),
        "formations_evaluated": len(formations_data["formations"]),
        "infeasible_formations": infeasible,
        "best_total": best / 10,
        "best_squads": [
            {**{key: value for key, value in result.items() if key != "total_tenths"},
             "total": result["total_tenths"] / 10}
            for result in results if result["total_tenths"] == best
        ],
        "formation_totals": [
            {"formation": result["formation"], "total": result["total_tenths"] / 10}
            for result in results
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--players", type=Path, required=True,
                        help="collector export to optimize (e.g. data/club.json)")
    parser.add_argument("--formations", type=Path, default=Path("futbin-formations.json"),
                        help="formation definitions (default: futbin-formations.json)")
    parser.add_argument("--league", default="Premier League",
                        help="FUTBIN league name or numeric league ID (default: Premier League)")
    parser.add_argument("--min-players", type=int, default=7,
                        help="minimum starters from that league, 1-11 (default: 7)")
    parser.add_argument("--output", type=Path,
                        help="write the full result JSON here")
    args = parser.parse_args()
    if not 1 <= args.min_players <= 11:
        parser.error("--min-players must be between 1 and 11")
    if args.output is not None and args.output.resolve() == args.players.resolve():
        parser.error("--output must not overwrite --players")

    try:
        export = load_json(args.players)
        formations_data = load_json(args.formations)
    except (OSError, json.JSONDecodeError) as error:
        parser.exit(1, f"Error: {error}\n")

    export, dropped = discard_cards(export, DISCARDED_DESIGN_TOKENS)
    if dropped:
        print(f"discarded {len(dropped)} card(s) that are not real players: "
              f"{describe_discarded(dropped)}", file=sys.stderr)
        if not export.get("players"):
            parser.exit(1, "Error: Every card in the pool was discarded as non-player.\n")

    try:
        pool = prepare_custom_pool(export)
        league_id, league_name = resolve_league(pool, args.league)
    except (KeyError, TypeError, ValueError) as error:
        parser.exit(1, f"Error: {error}\n")

    eligible = sum(1 for card in pool if str(card["league"]["id"]) == league_id)
    if eligible < args.min_players:
        parser.exit(1, f"Error: pool has only {eligible} {league_name} card(s); "
                       f"at least {args.min_players} are required.\n")

    formations = formations_data.get("formations")
    if not isinstance(formations, dict) or not formations:
        parser.exit(1, "Error: No formation definitions provided.\n")

    results, infeasible = [], []
    for name, slots in formations.items():
        result = solve_with_requirement(name, slots, pool, league_id, args.min_players)
        if result is None:
            infeasible.append(name)
        else:
            results.append(result)
    if not results:
        parser.exit(1, "Error: No formation can satisfy this requirement.\n")

    results.sort(key=lambda result: (-result["total_tenths"], result["formation"]))
    best = results[0]["total_tenths"]
    for result in results:
        if result["total_tenths"] == best:
            result["reserves"] = select_reserves(pool, result["players"])

    print(f"Requirement: at least {args.min_players} {league_name} starters (starting XI only)")
    print(f"Pool: {len(pool)} cards; discarded: {len(dropped)}; "
          f"formations: {len(formations)}")
    if infeasible:
        print(f"Infeasible: {', '.join(infeasible)}")
    print(f"\nBest FUTBIN total: {best / 10:.1f}")
    for result in results:
        if result["total_tenths"] != best:
            continue
        print(f"\n{result['formation']}  ({result['required_count']} {league_name} starters)")
        print(f"  Manager: {result['manager']['nation']['name']} / "
              f"{result['manager']['league']['name']}")
        for player in result["players"]:
            name = short_name(player["title"])
            role = player["role"] + player["role_level"]
            print(f"  {player['position']:3} {name:30} {player['score']:5.1f} "
                  f"chem {player['chemistry']}  {role} / {player['chemistry_style']}"
                  f"{links_text(player)}")
        if result.get("reserves"):
            print("  Reserves (zero chemistry; best listed position):")
            for player in result["reserves"]:
                name = short_name(player["title"])
                role = player["role"] + player["role_level"]
                print(f"  {player['position']:3} {name:30} {player['score']:5.1f}  {role}")

    print(f"\nFormation totals:")
    for result in results:
        print(f"  {result['formation']:12} {result['total_tenths'] / 10:7.1f}  "
              f"({result['required_count']} {league_name})")

    if args.output is not None:
        document = result_document(export, formations_data, pool, dropped, results,
                                   infeasible, league_id, league_name, args.min_players)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        temp = args.output.with_suffix(args.output.suffix + ".tmp")
        with temp.open("w", encoding="utf-8") as target:
            json.dump(document, target, indent=2, ensure_ascii=False)
            target.write("\n")
        os.replace(temp, args.output)
        print(f"\nSaved: {args.output}")


if __name__ == "__main__":
    main()
