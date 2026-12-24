"""Merge extra cards into a club export and save a pool for optimize_squad.py.

Usage
-----
    python simulate_add.py --club data/club.json --add data/futbin-custom-2026-12-03.json

Collect the new card(s) first with the extension (*Custom IDs* -> *Collect* ->
*Save JSON*), then point --add at that export. The cards are merged into a copy
of the club pool and written as a normal collector export; data/club.json itself
is never modified. Then optimize the merged pool once:

    python optimize_squad.py --players data/club-plus-additions.json --output data/club-plus-additions-best-squad.json

Pass --output to choose a different destination. An existing output file is
overwritten. Already-owned cards are skipped, so the merge is safe to repeat
with the same add export.
"""

import argparse
import json
import os
import sys
from pathlib import Path

from optimize_squad import has_card_identity, load_json

DATA_DIR = Path("data")

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except (AttributeError, OSError):
    pass


def short_name(title):
    return str(title).split(" - Prices, Stats", 1)[0]


def merge_pool(base, extra_cards):
    """Append cards that are not already in the club; return merged export and lists."""
    players = [dict(card) for card in base["players"]]
    seen = {str(card["id"]) for card in players}
    added, skipped = [], []
    for card in extra_cards:
        key = str(card["id"])
        if key in seen:
            skipped.append(card)
            continue
        players.append(dict(card))
        seen.add(key)
        added.append(card)
    merged = dict(base)
    merged["players"] = players
    merged["requested_ids"] = [str(card["id"]) for card in players]
    merged["complete"] = True
    merged["pool_cards"] = len(players)
    merged["merged_additions"] = [str(card["id"]) for card in added]
    return merged, added, skipped


def require_export(path, parser):
    """Load and validate a collector export that carries card identity."""
    if not path.is_file():
        parser.error(f"{path} not found")
    export = load_json(path)
    if not isinstance(export.get("players"), list) or not export["players"]:
        parser.error(f"{path} is not a collector export with players")
    if export.get("complete") is not True:
        parser.error(f"{path} is not marked complete; finish collecting and save it again")
    if not has_card_identity(export):
        parser.error(f"{path} has no card identity (club/league/nation); "
                     "collect it with the current extension or the Custom IDs panel")
    return export


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--club", type=Path, required=True,
                        help="club export (e.g. data/club.json)")
    parser.add_argument("--add", type=Path, action="append", required=True, metavar="EXPORT",
                        help="collector export holding the new card(s); repeatable")
    parser.add_argument("--output", type=Path,
                        help="merged export to write (default: data/club-plus-additions.json)")
    args = parser.parse_args()

    club = require_export(args.club, parser)
    cards = []
    for path in args.add:
        cards.extend(require_export(path, parser)["players"])

    merged, added, skipped = merge_pool(club, cards)
    print(f"club cards: {len(club['players'])}")
    for card in added:
        print(f"  + {short_name(card['title'])}  ({card.get('position', '?')}, "
              f"OVR {card.get('overall', '?')}, {card.get('card_design', '?')})")
    for card in skipped:
        print(f"  = already in club: {short_name(card['title'])}")
    print(f"pool after merge: {len(merged['players'])} cards")

    if not added:
        print("Nothing new to add; no file written.")
        return

    output = args.output or DATA_DIR / "club-plus-additions.json"
    input_paths = {args.club.resolve()} | {path.resolve() for path in args.add}
    if output.resolve() in input_paths:
        parser.error(f"{output} is an input export; choose another --output path")

    output.parent.mkdir(parents=True, exist_ok=True)
    temp = output.with_suffix(output.suffix + ".tmp")
    with temp.open("w", encoding="utf-8") as target:
        # Collector exports are compact; keep the merged pool the same size.
        json.dump(merged, target, ensure_ascii=False, separators=(",", ":"))
        target.write("\n")
    os.replace(temp, output)
    best_output = output.with_name(f"{output.stem}-best-squad.json")
    print(f"\nSaved merged pool: {output}")
    print(f"Next: python optimize_squad.py --players {output} --output {best_output}")


if __name__ == "__main__":
    main()
