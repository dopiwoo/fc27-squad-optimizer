"""Optimize a complete FUTBIN collector export."""

import argparse
import json
import math
import os
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import numpy as np
from scipy.optimize import linear_sum_assignment


POSITIONS = {"GK", "LB", "CB", "RB", "LM", "CM", "CDM", "CAM", "RM", "LW", "RW", "ST"}
IMPOSSIBLE = -1000000
IDENTITY_FIELDS = ("nation", "league", "portrait_id", "card_design")


def has_card_identity(export):
    """True when every card carries the club/league/nation data chemistry needs."""
    cards = export.get("players")
    if not isinstance(cards, list) or not cards:
        return False
    return all(all(field in card for field in IDENTITY_FIELDS) for card in cards)


def is_chemistry_export(export):
    """Chemistry-aware optimization needs card identity, not a particular source string.

    Custom-ID and club exports always have it; a listing export has it once it was
    collected with the current extension (which stores the full card).
    """
    return export.get("source") == "custom-card-ids" or has_card_identity(export)


def load_json(path):
    with path.open(encoding="utf-8-sig") as source:
        return json.load(source)


def tenths(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"Invalid rating: {value!r}")
    scaled = round(value * 10)
    if value < 0 or value > 100 or not math.isclose(value * 10, scaled, abs_tol=1e-6):
        raise ValueError(f"Unexpected rating precision or range: {value!r}")
    return scaled


def extract_scores(card):
    ratings = card["ratings"]
    if ratings is None:
        if card.get("position") != "GK" or not isinstance(card.get("overall"), int):
            raise ValueError(f"Missing FUTBIN ratings for non-goalkeeper or GK overall: {card['id']}")
        return {"GK": {"score": tenths(card["overall"]), "metric": "card_overall"}}
    eligible = {entry["positionId"] for entry in ratings["ratingsForNoChemistry"]}
    if not eligible or not eligible <= POSITIONS - {"GK"}:
        raise ValueError(f"Unexpected eligible positions: {card['id']}")
    scores = {}
    styles = set()
    for chemistry in ratings["ratingsPerChemistry"]:
        if chemistry["chemistryLevel"] != 3:
            continue
        style = chemistry["chemistryStyleName"]
        if style in styles:
            raise ValueError(f"Duplicate chemistry style for card {card['id']}: {style}")
        styles.add(style)
        positions = chemistry["ratingsPerPosition"]
        if {entry["positionId"] for entry in positions} != eligible:
            raise ValueError(f"Incomplete position ratings for card {card['id']}, style {style}")
        for position in positions:
            if not position["topRatings"]:
                raise ValueError(f"Missing role ratings for card {card['id']}, style {style}")
            for role in position["topRatings"]:
                score = tenths(role["rating"])
                current = scores.get(position["positionId"])
                if current is None or score > current["score"]:
                    scores[position["positionId"]] = {
                        "score": score,
                        "metric": "futbin_rating",
                        "chemistry_style": style,
                        "role": role["roleName"],
                        "role_level": role["roleLevel"],
                    }
    if not styles or set(scores) != eligible:
        raise ValueError(f"Incomplete chemistry ratings for card {card['id']}")
    return scores


def league_from_source(source):
    if not isinstance(source, str):
        raise ValueError("The export must include its FUTBIN listing source URL.")
    url = urlsplit(source)
    if (url.scheme != "https" or url.netloc != "www.futbin.com" or
            url.path != "/27/players" or url.fragment):
        raise ValueError("The export source must be an FC 27 FUTBIN player listing.")
    leagues = parse_qs(url.query, keep_blank_values=True).get("league", [])
    if len(leagues) != 1 or not leagues[0].isascii() or not leagues[0].isdigit() or int(leagues[0]) < 1:
        raise ValueError("The export must be filtered to exactly one FUTBIN league.")
    return leagues[0]


def prepare_pool(export):
    league_from_source(export.get("source"))
    if export.get("complete") is not True:
        raise ValueError("A complete collector export is required; finish collecting and save it again.")
    cards = export.get("players")
    if not isinstance(cards, list) or not cards:
        raise ValueError("Player pool is empty.")
    ids = set()
    pool = []
    for card in cards:
        identifier, title = card["id"], card["title"]
        if identifier in ids:
            raise ValueError(f"Duplicate card ID: {identifier}")
        ids.add(identifier)
        pool.append({"id": identifier, "title": title, "url": card["url"], "scores": extract_scores(card)})
    return pool


def solve_formation(name, positions, pool):
    if len(positions) != 11 or positions.count("GK") != 1 or not set(positions) <= POSITIONS:
        raise ValueError(f"Invalid formation slots: {name}")
    groups = {}
    for card in pool:
        groups.setdefault(card["title"], []).append(card)
    players = list(groups.values())
    matrix = np.full((11, len(players)), IMPOSSIBLE, dtype=np.int64)
    selected_cards = {}
    for row, position in enumerate(positions):
        for column, versions in enumerate(players):
            for card in versions:
                if position in card["scores"] and card["scores"][position]["score"] > matrix[row, column]:
                    matrix[row, column] = card["scores"][position]["score"]
                    selected_cards[row, column] = card
    rows, columns = linear_sum_assignment(matrix, maximize=True)
    if len(rows) != 11 or any(matrix[row, col] == IMPOSSIBLE for row, col in zip(rows, columns)):
        return None
    squad = []
    for row, col in zip(rows, columns):
        card = selected_cards[row, col]
        detail = card["scores"][positions[row]]
        squad.append({
            "position": positions[row],
            "id": card["id"],
            "title": card["title"],
            "url": card["url"],
            **{key: value for key, value in detail.items() if key != "score"},
            "score": detail["score"] / 10,
            "chemistry": 3,
        })
    return {"formation": name, "total_tenths": int(matrix[rows, columns].sum()), "players": squad}


def optimize(export, formation_data):
    pool = prepare_pool(export)
    if len(pool) < 11:
        raise ValueError(f"At least 11 distinct players are required; the export contains {len(pool)}.")
    formations = formation_data.get("formations")
    if not isinstance(formations, dict) or not formations:
        raise ValueError("No formation definitions provided.")
    results = []
    infeasible = []
    for name, slots in formations.items():
        result = solve_formation(name, slots, pool)
        if result is None:
            infeasible.append(name)
        else:
            results.append(result)
    if not results:
        raise ValueError("No formation can be filled from this pool.")
    results.sort(key=lambda result: (-result["total_tenths"], result["formation"]))
    best = results[0]["total_tenths"]
    return {
        "objective": "10 FUTBIN role ratings at 3 chemistry plus goalkeeper printed overall",
        "player_source": export["source"],
        "league_id": league_from_source(export["source"]),
        "formation_source": formation_data.get("source"),
        "cards": len(pool),
        "player_identity": "FUTBIN page title (multiple card IDs with the same title are treated as one player)",
        "distinct_player_titles": len({card["title"] for card in pool}),
        "formations_evaluated": len(formations),
        "infeasible_formations": infeasible,
        "best_total": best / 10,
        "best_squads": [
            {"formation": result["formation"], "total": result["total_tenths"] / 10,
             "players": result["players"]}
            for result in results if result["total_tenths"] == best
        ],
        "formation_totals": [
            {"formation": result["formation"], "total": result["total_tenths"] / 10}
            for result in results
        ],
    }


def links_suffix(player, explain):
    """Show why a player reaches their chemistry, for checking against the game."""
    if not explain or "links" not in player:
        return ""
    links = player["links"]
    if "note" in links:
        return f"  [{links['note']}]"
    return (f"  [club {links['club']} league {links['league']} "
            f"nation {links['nation']}]")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--players", type=Path, required=True,
                        help="Collector export to optimize (a club, custom-ID or listing export)")
    parser.add_argument("--formations", type=Path, default=Path("futbin-formations.json"))
    parser.add_argument("--output", type=Path, help="Output JSON path")
    parser.add_argument("--basic-only", action="store_true",
                        help="Use Basic for outfield players and GK Basic for goalkeepers (custom pools)")
    parser.add_argument("--drop-design", action="append", metavar="TOKEN", default=[],
                        help="Also discard cards whose design slug contains TOKEN "
                             "(repeatable). Ads and Sponsorships cards are always dropped.")
    parser.add_argument("--explain", action="store_true",
                        help="Show each starter's club/league/nation link counts")
    args = parser.parse_args()
    try:
        export = load_json(args.players)
        custom = is_chemistry_export(export)
        if custom:
            from custom_squad import optimize_custom
            result = optimize_custom(export, load_json(args.formations),
                                     basic_only=args.basic_only,
                                     drop_designs=args.drop_design)
        else:
            if args.basic_only:
                raise ValueError("Chemistry style options require a pool "
                                 "with card identity (club, custom-ID or the current listing export).")
            if not has_card_identity(export):
                try:
                    league_from_source(export.get("source"))
                except ValueError as error:
                    raise ValueError(
                        f"{error} This export also carries no card identity "
                        "(club/league/nation), so chemistry cannot be applied. "
                        "Re-collect it with the current extension - the listing "
                        "collector stores the full card - or use the Custom IDs panel. "
                        f"(Found card fields: {', '.join(sorted(export['players'][0]))}.)"
                    ) from error
            result = optimize(export, load_json(args.formations))
        output = args.output or Path(
            "custom-basic-best-squad.json" if custom and args.basic_only else
            "custom-best-squad.json" if custom else "best-squad.json")
        if custom and args.output is None and output.exists():
            raise ValueError(f"{output} already exists; choose an explicit --output path.")
        temp = output.with_suffix(output.suffix + ".tmp")
        with temp.open("w", encoding="utf-8") as target:
            json.dump(result, target, indent=2, ensure_ascii=False)
            target.write("\n")
        os.replace(temp, output)
        print(f"Best {'FUTBIN' if custom else 'hybrid'} total: {result['best_total']:.1f}")
        for squad in result["best_squads"]:
            print(f"\n{squad['formation']}")
            if custom:
                print(f"  Manager: {squad['manager']['nation']['name']} / "
                      f"{squad['manager']['league']['name']}")
            for player in squad["players"]:
                name = player["title"].split(" - Prices, Stats", 1)[0]
                role = player.get("role", "printed overall") + player.get("role_level", "")
                style = player.get("chemistry_style", "-")
                print(f"  {player['position']:3} {name:28} {player['score']:5.1f} "
                      f"chem {player['chemistry']}  {role} / {style}"
                      f"{links_suffix(player, args.explain)}")
            if squad.get("reserves"):
                print("  Reserves (zero chemistry; best listed position):")
                for player in squad["reserves"]:
                    name = player["title"].split(" - Prices, Stats", 1)[0]
                    role = player["role"] + player["role_level"]
                    print(f"  {player['position']:3} {name:28} {player['score']:5.1f}  {role}")
        print(f"\nSaved: {output}")
    except (ValueError, KeyError, TypeError, OSError, json.JSONDecodeError) as error:
        parser.exit(1, f"Error: {error}\n")


if __name__ == "__main__":
    main()
