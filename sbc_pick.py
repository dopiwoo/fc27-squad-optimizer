"""Pick the best SBC reward players to add to the current club.

The club export is the baseline pool. SBC reward cards that are already in the
club are treated as owned and skipped. For each count N the script reports:

* the best formation-rating pick using exactly N SBC cards, and
* the best value pick, where value is formation-rating gain per 100k cost
  (cost defaults to the SBC's required ``sbc_item_score``).

Every formation is evaluated for every pick count and every value iteration.
Each N-SBC lineup must use exactly N SBC starters and strictly improve the
formation rating of the previous accepted result for the same ranking. If it
does not, that previous result is kept and the extra pick slots are unused.
This prevents N=3 from recommending a squad weaker than N=2.
"""

import argparse
import json
import math
import os
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from optimize_squad import load_json
from custom_squad import (
    DISCARDED_DESIGN_TOKENS,
    Model,
    POSITIONS,
    THRESHOLDS,
    chemistry_counts,
    discard_cards,
    player_chemistry,
    prepare_custom_pool,
    select_reserves,
)


DATA_DIR = Path("data")
COST_SCALE = 100000.0
WORKERS = min(8, os.cpu_count() or 1)


def display_name(title):
    return str(title).split(" - Prices", 1)[0]


def cost_value(card, field):
    value = card.get(field)
    if (isinstance(value, bool) or not isinstance(value, (int, float)) or
            not math.isfinite(value) or value <= 0):
        raise ValueError(
            f"SBC card {card.get('id')} has no positive {field}; "
            "re-collect sbc.json with the updated collector")
    return int(value) if float(value).is_integer() else float(value)


def merge_export(base, extra_cards):
    if base.get("complete") is not True:
        raise ValueError("A complete club export is required.")
    merged = dict(base)
    merged["players"] = list(base["players"]) + [dict(card) for card in extra_cards]
    merged["requested_ids"] = [str(card["id"]) for card in merged["players"]]
    merged["pool_cards"] = len(merged["players"])
    merged["complete"] = True
    return merged


def solve_formation(name, slots, pool, candidate_indices, min_picks=None,
                    max_picks=None, cost_units=None, penalty=0.0,
                    min_total_tenths=None):
    if len(slots) != 11 or slots.count("GK") != 1 or not set(slots) <= POSITIONS:
        raise ValueError(f"Invalid formation slots: {name}")
    candidate_set = set(candidate_indices)
    cost_units = cost_units or {}
    model = Model()
    choices = {}
    for i, card in enumerate(pool):
        card_penalty = (penalty * cost_units.get(i, 0.0)
                        if i in candidate_set else 0.0)
        for (position, level), detail in card["scores"].items():
            if position in slots and (card["chemistry_type"] == "standard" or level == 3):
                choices[i, position, level] = model.variable(
                    detail["score"] - card_penalty)

    by_position, by_card, by_card_level = {}, {}, {}
    for (i, position, level), var in choices.items():
        by_position.setdefault(position, {})[var] = 1
        by_card.setdefault(i, {})[var] = 1
        by_card_level.setdefault((i, level), []).append(var)
    for position, number in Counter(slots).items():
        model.constraint(by_position.get(position, {}), number, number)

    if min_total_tenths is not None:
        model.constraint(
            {var: pool[i]["scores"][position, level]["score"]
             for (i, position, level), var in choices.items()},
            lower=min_total_tenths)

    if min_picks is not None or max_picks is not None:
        picked = {}
        for i in candidate_set:
            picked.update(by_card.get(i, {}))
        model.constraint(
            picked,
            lower=min_picks if min_picks is not None else -float("inf"),
            upper=max_picks if max_picks is not None else float("inf"))

    groups = {}
    for i, card in enumerate(pool):
        groups.setdefault(card["portrait_id"], []).append(i)
    for indices in groups.values():
        combined = {}
        for index in indices:
            combined.update(by_card.get(index, {}))
        model.constraint(combined, upper=1)

    managers, thresholds = {}, {}
    contributing_by_key = {category: {} for category in THRESHOLDS}
    for category, limits in THRESHOLDS.items():
        if category == "club":
            ids = {card["club"]["id"] for card in pool
                   if card["chemistry_type"] == "standard" and
                   (card.get("club") or {}).get("id")}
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
                model.constraint(
                    {**contributing, indicator: -(12 - threshold + 1)},
                    upper=threshold - 1)

    for i, card in enumerate(pool):
        if card["chemistry_type"] != "standard":
            continue
        total = {thresholds[category, card[category]["id"], threshold]: 1
                 for category, limits in THRESHOLDS.items()
                 for threshold in limits}
        for level in range(4):
            selected = by_card_level.get((i, level))
            if not selected:
                continue
            model.constraint({**total, **{v: -9 for v in selected}}, lower=level - 9)
            if level < 3:
                model.constraint({**total, **{v: 9 for v in selected}},
                                 upper=level + 9)

    result = model.solve()
    if result.status == 2:
        return None
    if result.status != 0 or result.x is None:
        raise ValueError(f"Solver did not prove optimality for {name}: {result.message}")
    selected = [(i, p, k) for (i, p, k), var in choices.items()
                if result.x[var] > 0.5]
    selected_cards = [pool[i] for i, _, _ in selected]
    manager = {}
    for category in ("league", "nation"):
        key = next(key for key, var in managers[category].items()
                   if result.x[var] > 0.5)
        manager[category] = (
            next(card[category] for card in pool if card[category]["id"] == key)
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
        players.append({
            "position": position, "id": card["id"], "title": card["title"],
            "url": card["url"], "chemistry": level,
            "score": detail["score"] / 10, "role": detail["role"],
            "role_level": detail["role_level"],
            "chemistry_style": detail["chemistry_style"], "links": links,
        })
    order = {position: index for index, position in enumerate(dict.fromkeys(slots))}
    players.sort(key=lambda player: order[player["position"]])
    total = sum(pool[i]["scores"][p, k]["score"] for i, p, k in selected)
    modified_total = sum(
        pool[i]["scores"][p, k]["score"] -
        (penalty * cost_units.get(i, 0.0) if i in candidate_set else 0.0)
        for i, p, k in selected)
    if abs(modified_total + result.fun) > 1e-4:
        raise ValueError(f"Objective verification failed for {name}")
    selected_candidates = [str(pool[i]["id"]) for i, _, _ in selected
                           if i in candidate_set]
    cost_total = sum(cost_units.get(i, 0.0) for i, _, _ in selected
                     if i in candidate_set)
    return {
        "formation": name,
        "total_tenths": total,
        "modified_tenths": modified_total,
        "manager": manager,
        "players": players,
        "selected_candidates": selected_candidates,
        "cost_units": cost_total,
    }


def solve_all(formations, pool, candidate_indices, min_picks, max_picks,
              cost_units, penalty, min_total_tenths=None):
    def solve_one(name):
        return solve_formation(name, formations[name], pool, candidate_indices,
                               min_picks=min_picks, max_picks=max_picks,
                               cost_units=cost_units, penalty=penalty,
                               min_total_tenths=min_total_tenths)

    with ThreadPoolExecutor(max_workers=WORKERS) as executor:
        return [result for result in executor.map(solve_one, formations)
                if result is not None]


def best_rating_lineup(results):
    if not results:
        return None
    return min(results, key=lambda result: (
        -result["total_tenths"], result["cost_units"], result["formation"]))


def best_modified_lineup(results):
    if not results:
        return None
    return min(results, key=lambda result: (
        -result["modified_tenths"], result["cost_units"],
        -result["total_tenths"], result["formation"]))


def pick_payload(card, cost):
    return {
        "id": str(card["id"]),
        "name": display_name(card.get("title", "")),
        "title": card.get("title", ""),
        "position": card.get("position"),
        "overall": card.get("overall"),
        "sbc_set_id": card.get("sbc_set_id"),
        "sbc_item_score": card.get("sbc_item_score"),
        "cost": cost,
    }


def reserve_for(result, pool, candidate_ids, selected_ids):
    allowed = [card for card in pool
               if str(card["id"]) not in candidate_ids or
               str(card["id"]) in selected_ids]
    return select_reserves(allowed, result["players"])


def result_payload(n, baseline_tenths, previous_total_tenths, result, raw_result,
                   fallback, pool, candidate_ids, candidate_info, candidate_cost):
    used_ids = result["selected_candidates"]
    raw_ids = raw_result["selected_candidates"] if raw_result is not None else []
    picks = [pick_payload(candidate_info[card_id], candidate_cost[card_id])
             for card_id in used_ids]
    raw_picks = [pick_payload(candidate_info[card_id], candidate_cost[card_id])
                 for card_id in raw_ids]
    cost = sum(candidate_cost[card_id] for card_id in used_ids)
    gain = (result["total_tenths"] - baseline_tenths) / 10.0
    return {
        "requested_picks": n,
        "original_rating": baseline_tenths / 10.0,
        "previous_total": previous_total_tenths / 10.0,
        "raw_total": (raw_result["total_tenths"] / 10.0
                      if raw_result is not None else None),
        "raw_formation": raw_result["formation"] if raw_result is not None else None,
        "raw_picks": raw_picks,
        "raw_cost": sum(candidate_cost[card_id] for card_id in raw_ids),
        "total": result["total_tenths"] / 10.0,
        "gain": gain,
        "worthless": fallback,
        "fallback": fallback,
        "formation": result["formation"],
        "manager": result["manager"],
        "picks": picks,
        "cost": cost,
        "value_per_100k": 0.0 if cost == 0 else gain / (cost / COST_SCALE),
        "unused_pick_slots": n - len(used_ids),
        "players": result["players"],
        "reserves": reserve_for(result, pool, candidate_ids, set(used_ids)),
    }


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--club", type=Path, default=DATA_DIR / "club.json",
                        help="club export used as the baseline (default: data/club.json)")
    parser.add_argument("--sbc", type=Path, default=DATA_DIR / "sbc.json",
                        help="SBC reward player export (default: data/sbc.json)")
    parser.add_argument("--formations", type=Path, default=Path("futbin-formations.json"),
                        help="formation definitions (default: futbin-formations.json)")
    parser.add_argument("--max-picks", type=int, default=3,
                        help="evaluate every N from 1 through this value (default: 3)")
    parser.add_argument("--cost-field", default="sbc_item_score",
                        help="numeric SBC field used as cost for value (default: sbc_item_score)")
    parser.add_argument("--output", type=Path, default=DATA_DIR / "sbc-picks.json",
                        help="write the full result JSON here (default: data/sbc-picks.json)")
    args = parser.parse_args()
    if not 1 <= args.max_picks <= 11:
        parser.error("--max-picks must be between 1 and 11")
    try:
        club = load_json(args.club)
        sbc = load_json(args.sbc)
        formations_data = load_json(args.formations)
    except (OSError, json.JSONDecodeError) as error:
        parser.exit(1, f"Error: {error}\n")
    if not isinstance(club.get("players"), list) or not club["players"]:
        parser.exit(1, "Error: club export contains no players.\n")
    if not isinstance(sbc.get("players"), list) or not sbc["players"]:
        parser.exit(1, "Error: SBC export contains no players.\n")
    if sbc.get("complete") is not True:
        parser.exit(1, "Error: SBC export is not marked complete; finish collecting and save it again.\n")

    try:
        owned = {str(card["id"]) for card in club["players"]}
        candidate_cards, candidate_cost, candidate_info = [], {}, {}
        for card in sbc["players"]:
            card_id = str(card.get("id"))
            if card_id in owned or card_id in candidate_cost:
                continue
            cost = cost_value(card, args.cost_field)
            candidate_cost[card_id] = cost
            candidate_info[card_id] = card
            candidate_cards.append(card)
        if not candidate_cards:
            raise ValueError(
                "no SBC candidates left: every --sbc card is already in --club; "
                "use the club export without SBC rewards as --club")
        export = merge_export(club, candidate_cards)
        export, dropped = discard_cards(export, DISCARDED_DESIGN_TOKENS)
        if dropped:
            print(f"discarded {len(dropped)} card(s) that are not real players",
                  file=sys.stderr)
        pool = prepare_custom_pool(export)
        formation_names = list(formations_data["formations"])
        if not formation_names:
            raise ValueError("No formation definitions provided.")
        candidate_ids = {str(card["id"]) for card in pool
                         if str(card["id"]) in candidate_cost}
        candidate_indices = [i for i, card in enumerate(pool)
                             if str(card["id"]) in candidate_ids]
        cost_units = {i: candidate_cost[str(pool[i]["id"])] / COST_SCALE
                      for i in candidate_indices}
    except (KeyError, TypeError, ValueError) as error:
        parser.exit(1, f"Error: {error}\n")

    print("Solving baseline club squad...", file=sys.stderr, flush=True)
    baseline_results = solve_all(formations_data["formations"], pool, candidate_indices,
                                 min_picks=0, max_picks=0,
                                 cost_units=cost_units, penalty=0.0)
    baseline = best_rating_lineup(baseline_results)
    if baseline is None:
        parser.exit(1, "Error: no formation can be filled from the club.\n")
    baseline_total = baseline["total_tenths"] / 10.0
    baseline_ids = set()
    baseline_payload = {
        "total": baseline_total,
        "formation": baseline["formation"],
        "manager": baseline["manager"],
        "players": baseline["players"],
        "reserves": reserve_for(baseline, pool, candidate_ids, baseline_ids),
    }
    output = {
        "baseline": baseline_payload,
        "candidates": len(candidate_cards),
        "cost_field": args.cost_field,
        "results": [],
    }
    print(f"Baseline: {baseline_total:.1f} ({baseline['formation']})",
          file=sys.stderr, flush=True)

    baseline_tenths = baseline["total_tenths"]
    previous_rating = baseline
    previous_value = baseline

    for n in range(1, args.max_picks + 1):
        print(f"Solving N={n}...", file=sys.stderr, flush=True)

        rating_floor = previous_rating["total_tenths"]
        rating_results = solve_all(formations_data["formations"], pool, candidate_indices,
                                   min_picks=n, max_picks=n,
                                   cost_units=cost_units, penalty=0.0)
        rating_result = best_rating_lineup(rating_results)
        if rating_result is not None and rating_result["total_tenths"] > rating_floor:
            rating_returned = rating_result
            rating_fallback = False
            previous_rating = rating_result
        else:
            rating_returned = previous_rating
            rating_fallback = True
        rating_payload = result_payload(
            n, baseline_tenths, rating_floor, rating_returned, rating_result,
            rating_fallback, pool, candidate_ids, candidate_info, candidate_cost)

        value_floor = previous_value["total_tenths"]
        if rating_result is None or rating_result["total_tenths"] <= value_floor:
            value_returned = previous_value
            value_raw = None
            value_fallback = True
        else:
            value_result = rating_result
            value_ratio = ((rating_result["total_tenths"] - baseline_tenths) /
                           rating_result["cost_units"])
            best_result_ratio = value_ratio
            lam = value_ratio
            required_tenths = value_floor + 1
            for _ in range(25):
                value_results = solve_all(
                    formations_data["formations"], pool, candidate_indices,
                    min_picks=n, max_picks=n, cost_units=cost_units,
                    penalty=lam, min_total_tenths=required_tenths)
                candidate = best_modified_lineup(value_results)
                if candidate is None or candidate["cost_units"] <= 0:
                    break
                ratio = ((candidate["total_tenths"] - baseline_tenths) /
                         candidate["cost_units"])
                if ratio > best_result_ratio + 1e-12:
                    best_result_ratio = ratio
                    value_result = candidate
                if ratio <= lam + 1e-9:
                    break
                lam = ratio
            value_returned = value_result
            value_raw = value_result
            value_fallback = False
            previous_value = value_result
        value_payload = result_payload(
            n, baseline_tenths, value_floor, value_returned, value_raw,
            value_fallback, pool, candidate_ids, candidate_info, candidate_cost)

        output["results"].append({
            "n": n,
            "best_rating": rating_payload,
            "best_value": value_payload,
        })

        print(f"\nN={n}")
        for label, payload in (("best pick (rating)", rating_payload),
                               ("best value", value_payload)):
            if payload["fallback"]:
                raw_note = (f"; best exact-{n} rating {payload['raw_total']:.1f}"
                            if payload["raw_total"] is not None else "")
                print(f"  {label}: no exact {n}-SBC lineup beats "
                      f"{payload['previous_total']:.1f}; keeping "
                      f"{payload['total']:.1f} {payload['formation']}{raw_note}")
                if payload["unused_pick_slots"]:
                    print(f"    {payload['unused_pick_slots']} SBC pick slot(s) unused")
            else:
                print(f"  {label}: {payload['total']:.1f} "
                      f"(+{payload['gain']:.1f}) {payload['formation']} "
                      f"{payload['manager']['nation']['name']} / "
                      f"{payload['manager']['league']['name']} "
                      f"cost {payload['cost']:g} {args.cost_field} "
                      f"value {payload['value_per_100k']:.3f} pts/100k")
                if label == "best value":
                    print(f"    best value among exact-{n} lineups above "
                          f"{payload['previous_total']:.1f}")
            for pick in payload["picks"]:
                print(f"    - {pick['name']} "
                      f"({pick['position']} {pick['overall']}, "
                      f"{args.cost_field} {pick['cost']:g})")
            if payload["fallback"]:
                used_ids = {pick["id"] for pick in payload["picks"]}
                for pick in payload["raw_picks"]:
                    if pick["id"] not in used_ids:
                        print(f"    rejected: {pick['name']} "
                              f"({pick['position']} {pick['overall']}, "
                              f"{args.cost_field} {pick['cost']:g})")

    try:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(output, indent=2, ensure_ascii=False) + "\n",
                               encoding="utf-8")
    except OSError as error:
        parser.exit(1, f"Error: {error}\n")
    print(f"\nSaved: {args.output}")


if __name__ == "__main__":
    main()
