"""Compare a lightweight club List IDs export with the current club export.

Workflow
--------
1. On FUTBIN's My Club / Club Players page, click **List IDs**.
2. Run ``diff_players.py`` to find cards that are new or missing.
3. Paste ``data/needed-club-ids.txt`` into the club collector's **Collect IDs** box.
4. Merge the downloaded cards with ``simulate_add.py``.

Inputs and outputs live in ``data/``. When there are no new or removed cards,
``data/club-synced.json`` is not written.

Club List IDs contain opaque club item ids (``c91072998``) and card metadata, not
real FUTBIN player ids. Matching therefore uses the display name plus
overall/position/card_design/portrait_id, so different versions such as
87 Thunderstruck Alaba and 82 Gold Alaba stay distinct.

List IDs may use the same club filters as the club export or a narrower OVR
selection, such as club ``ovr=80to84&ovr=85to89&ovr=90plus`` with list
``ovr=85to89&ovr=90plus``. The list is treated as the current club, so cards
missing from it are removed even when they fall outside the list's OVR bands.
"""

import argparse
import json
import os
import re
import unicodedata
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

CLUB_ID_PATTERN = re.compile(r"^c[1-9]\d*(?:_\d+)?$")
DATA_DIR = Path("data")


def load_json(path):
    with path.open(encoding="utf-8-sig") as source:
        return json.load(source)


def normalize_id(value):
    return str(value).strip()


def display_name(title):
    return str(title).split(" - Prices", 1)[0].strip()


def normalize_name(value):
    text = unicodedata.normalize("NFKD", str(value))
    text = text.encode("ascii", "ignore").decode("ascii").lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


def name_matches(list_name, card_title):
    left = normalize_name(list_name)
    right = normalize_name(card_title)
    if not left or not right:
        return False
    if left == right:
        return True
    left_tokens = left.split()
    right_tokens = right.split()
    meaningful = [token for token in left_tokens if len(token) > 1] or left_tokens
    if len(meaningful) == 1:
        return meaningful[0] in right_tokens
    return all(token in right_tokens for token in meaningful)


def version_matches(entry, card):
    """Every version field present on the list row must match the club card."""
    for key in ("overall", "position", "card_design", "portrait_id"):
        left = entry.get(key)
        if left is None:
            continue
        right = card.get(key)
        if right is None:
            return False
        if str(left).strip().lower() != str(right).strip().lower():
            return False
    return True


def source_filters(source):
    """Return the source URL parts and its query filters, sorted per key."""
    parts = urlsplit(str(source))
    filters = {}
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        filters.setdefault(key, []).append(value)
    for values in filters.values():
        values.sort()
    return parts, filters


def parse_ovr_ranges(values, label):
    """Parse repeated FUTBIN ``ovr`` values into merged inclusive intervals."""
    if not values:
        return None
    ranges = []
    for value in values:
        text = str(value).strip().lower()
        match = re.fullmatch(r"(\d+)(?:plus|\+)", text)
        if match:
            start, end = int(match.group(1)), float("inf")
        else:
            match = re.fullmatch(r"(\d+)to(\d+)", text)
            if not match:
                raise ValueError(f"Unsupported OVR filter in {label}: {value!r}")
            start, end = int(match.group(1)), int(match.group(2))
            if start > end:
                raise ValueError(f"Invalid OVR range in {label}: {value!r}")
        ranges.append((start, end))
    ranges.sort()
    merged = []
    for start, end in ranges:
        if merged and start <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def ovr_filter_is_subset(list_ranges, club_ranges):
    """True when every overall the list includes is also included by --club."""
    if list_ranges is None:
        return club_ranges is None
    if club_ranges is None:
        return True
    return all(
        any(club_start <= list_start and list_end <= club_end
            for club_start, club_end in club_ranges)
        for list_start, list_end in list_ranges
    )


def validate_filter_scope(club_source, list_source):
    """Validate that the List IDs filters are a subset of the club export filters."""
    club_parts, club_filters = source_filters(club_source)
    list_parts, list_filters = source_filters(list_source)
    if ((club_parts.scheme, club_parts.netloc, club_parts.path) !=
            (list_parts.scheme, list_parts.netloc, list_parts.path)):
        raise ValueError("--club and the club List IDs export are not the same club page")
    club_other = {key: values for key, values in club_filters.items() if key != "ovr"}
    list_other = {key: values for key, values in list_filters.items() if key != "ovr"}
    if club_other != list_other:
        raise ValueError(
            "The club List IDs export uses different non-OVR filters than --club; "
            "use the same filters for both")
    club_ovr = parse_ovr_ranges(club_filters.get("ovr"), "--club")
    list_ovr = parse_ovr_ranges(list_filters.get("ovr"), "club List IDs export")
    if not ovr_filter_is_subset(list_ovr, club_ovr):
        raise ValueError(
            "The club List IDs filter covers ratings that --club does not include; "
            "use the same filters or a narrower OVR selection for List IDs")


def read_club(path):
    if not path.is_file():
        raise ValueError(f"Club export not found: {path}")
    data = load_json(path)
    if not isinstance(data, dict) or data.get("complete") is not True:
        raise ValueError(f"Club export is not a complete collector export: {path}")
    players = data.get("players")
    if not isinstance(players, list) or not players:
        raise ValueError(f"Club export contains no players: {path}")
    seen = set()
    cards = []
    for card in players:
        if not isinstance(card, dict) or card.get("id") is None:
            raise ValueError(f"Club export contains a card without an id: {path}")
        card_id = normalize_id(card["id"])
        if card_id in seen:
            raise ValueError(f"Club export contains duplicate card id {card_id}: {path}")
        seen.add(card_id)
        cards.append(card)
    return data, cards


def read_list_entries(path):
    if not path.is_file():
        raise ValueError(f"Club List IDs export not found: {path}")
    data = load_json(path)
    if not isinstance(data, dict) or data.get("complete") is not True:
        raise ValueError(f"Club List IDs export is not complete: {path}")
    if data.get("kind") not in (None, "club-ids"):
        raise ValueError(
            f"{path} is not a club-page List IDs export; "
            "use the club panel's List IDs button")
    players = data.get("players")
    if not isinstance(players, list) or not players:
        raise ValueError(f"Club List IDs export contains no players: {path}")
    entries = []
    for entry in players:
        if not isinstance(entry, dict) or entry.get("clubId") is None:
            raise ValueError(
                f"{path} is not a club-page List IDs export; "
                "use the club panel's List IDs button")
        club_id = str(entry["clubId"]).strip()
        name = str(entry.get("name") or "").strip()
        if not CLUB_ID_PATTERN.fullmatch(club_id):
            raise ValueError(f"Invalid club item id: {club_id!r}")
        if not name:
            raise ValueError(f"Club list entry {club_id} has no display name")
        if not any(entry.get(key) is not None for key in
                   ("overall", "card_design", "portrait_id")):
            raise ValueError(
                f"Club list entry {club_id} ({name}) has no version metadata; "
                "reload the extension and click List IDs again")
        entries.append(entry)
    total = data.get("total")
    if total is not None and int(total) != len(entries):
        raise ValueError(f"Club List IDs export is incomplete: {path}")
    return data, entries


def write_lines(path, lines):
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def write_synced(output, club, cards, kept_ids, removed, club_items):
    kept = [card for card in cards if normalize_id(card["id"]) in kept_ids]
    merged = dict(club)
    merged["players"] = kept
    merged["requested_ids"] = [normalize_id(card["id"]) for card in kept]
    merged["pool_cards"] = len(kept)
    merged["club_items"] = club_items
    merged["removed_players"] = [
        {"id": normalize_id(card["id"]), "title": card.get("title", "")}
        for card in removed
    ]
    merged["complete"] = True
    temp = output.with_suffix(output.suffix + ".tmp")
    with temp.open("w", encoding="utf-8") as target:
        json.dump(merged, target, ensure_ascii=False, separators=(",", ":"))
        target.write("\n")
    os.replace(temp, output)


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--club", type=Path, required=True,
                        help="current club export (e.g. data/club.json)")
    parser.add_argument("--list", type=Path, required=True,
                        help="club-page List IDs export (e.g. data/futbin-club-ids-<time>.json)")
    args = parser.parse_args()

    try:
        club, club_cards = read_club(args.club)
        listed, entries = read_list_entries(args.list)

        list_source = listed.get("club_source")
        club_source = club.get("club_source")
        if listed.get("club_filtered") is True and not list_source:
            raise ValueError(
                "The club List IDs export is filtered but has no source URL; "
                "clear club filters and click List IDs again")
        if list_source and club_source:
            validate_filter_scope(club_source, list_source)
        elif list_source:
            _, list_filters = source_filters(list_source)
            parse_ovr_ranges(list_filters.get("ovr"), "club List IDs export")
    except (OSError, json.JSONDecodeError, ValueError) as error:
        parser.exit(1, f"Error: {error}\n")

    matched_cards = set()
    new_entries, ambiguous = [], []
    for entry in entries:
        name = str(entry["name"]).strip()
        matches = [card for card in club_cards
                   if name_matches(name, display_name(card.get("title", ""))) and
                   version_matches(entry, card)]
        if matches:
            matched_cards.update(normalize_id(card["id"]) for card in matches)
            if len(matches) > 1:
                ambiguous.append((name, matches))
        else:
            new_entries.append(entry)

    removed = [card for card in club_cards
               if normalize_id(card["id"]) not in matched_cards]
    owned = len(entries) - len(new_entries)
    club_ids = [str(entry["clubId"]) for entry in new_entries]
    names = [str(entry["name"]) for entry in new_entries]
    kept_ids = {normalize_id(card["id"]) for card in club_cards} - {
        normalize_id(card["id"]) for card in removed
    }

    needed_path = DATA_DIR / "needed-club-ids.txt"
    output = DATA_DIR / "club-synced.json"
    needed_path.parent.mkdir(parents=True, exist_ok=True)
    write_lines(needed_path, club_ids)
    has_diff = bool(new_entries or removed)
    if has_diff:
        if output.resolve() in {args.club.resolve(), args.list.resolve()}:
            parser.exit(1, "Error: data/club-synced.json would overwrite an input file.\n")
        write_synced(output, club, club_cards, kept_ids, removed, len(entries))

    print(f"club cards: {len(club_cards)}")
    print(f"club list players: {len(entries)}")
    print(f"already owned: {owned}")
    print(f"new club items: {len(new_entries)} -> {needed_path}")
    if names:
        print("new names (preview):")
        for name in names[:10]:
            print(f"  {name}")
        if len(names) > 10:
            print(f"  ... and {len(names) - 10} more")
    print(f"club cards not in list: {len(removed)}")
    if ambiguous:
        print(f"ambiguous name+version matches: {len(ambiguous)} (treated as owned)")
        for name, matches in ambiguous[:5]:
            ids = ", ".join(normalize_id(card["id"]) for card in matches)
            print(f"  {name}: {ids}")
    print(f"removed: {len(removed)}")
    for card in removed[:10]:
        print(f"  - {normalize_id(card['id'])} {display_name(card.get('title', ''))}")
    if len(removed) > 10:
        print(f"  ... and {len(removed) - 10} more")
    if has_diff:
        print(f"synced club: {output}")
    else:
        print(f"no changes: {output} not written")

    if new_entries:
        print(f"\nNext: paste the club ids from {needed_path} into the club collector's")
        print("      Collect IDs box, collect the new cards, save them, then merge:")
        print(f"      python simulate_add.py --club {output} --add data/futbin-club-<time>.json --output data/club-updated.json")
    elif removed:
        print(f"\n{output} is ready for simulate_add.py and optimize_squad.py.")


if __name__ == "__main__":
    main()
