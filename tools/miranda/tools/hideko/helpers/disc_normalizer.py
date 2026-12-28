"""LLM が出した disc 配列を、仕様と configurations/rules の形にそろえる。"""

import re

from .html_sanitizer import sanitize_value


NUMERIC_KEYS = {"left", "top", "width", "height", "z", "duration", "rotateY"}
MISSPELLED_IDENTIFIER_KEYS = ("idenfitier", "identifieer", "identifer", "indentifier")

# 仕様: Foundation は1つ。その discs に Sail と Disc のペアを並べる。
# 1組目は left 0、2組目は left 116、以降も 116 ずつ。ペアの Sail と Disc は同じ left。top はすべて 0
PAIR_TYPES = {"Sail", "Disc"}
PAIR_LEFT_STEP = 116
# 仕様 (HIDEKO.md): Disc を縦列・横列に並べるよう指定されたときの位置。
# 縦列は top 0, 20, 40, 60, 80、横列は left 16, 132, 248, 364。
# このどれかが出ていたら(top 0 はペア配置と同じなので数えない)、ペア配置で上書きしない
GRID_TOPS = {20, 40, 60, 80}
GRID_LEFTS = {16, 132, 248, 364}
# 仕様: Magazine / PastOrFuture の discs は配列の配列 ([[disc, …], …])
NESTED_DISCS_TYPES = {"Magazine", "PastOrFuture"}
DEFAULT_FOUNDATION ={"type": "Foundation", "identifier": "id-lane-", "top": 0, "left": 0}

_NUMBER = re.compile(r"-?\d+(?:\.\d+)?")


def _to_number(value):
    if isinstance(value, str) and _NUMBER.fullmatch(value.strip()):
        number = float(value)
        return int(number) if number.is_integer() and "." not in value else number
    return value


class _IdentifierCounter:
    def __init__(self) -> None:
        self.lanes = 0
        self.discs = 0

    def next(self, disc_type) -> str:
        if disc_type == "Foundation":
            self.lanes += 1
            return f"id-lane-{self.lanes}"
        self.discs += 1
        return f"id-{self.discs}"


def _has_grid_positions(discs: list) -> bool:
    """Foundation 直下の Sail / Disc に、縦列・横列の位置 (GRID_TOPS / GRID_LEFTS) があるか。"""
    for disc in discs:
        if not isinstance(disc, dict) or disc.get("type") not in PAIR_TYPES:
            continue
        if disc.get("top") in GRID_TOPS or disc.get("left") in GRID_LEFTS:
            return True
    return False


def _align_pairs(discs: list) -> None:
    """Foundation 直下の Sail / Disc を仕様の位置にそろえる。

    i 組目(0 始まり)の Sail と Disc は、どちらも left = 116 × i、top = 0。
    Sail が来たら新しい組を始める。Sail のない Disc や、既に Disc がある組の Disc も新しい組にする。
    縦列・横列の位置が出ているとき(_has_grid_positions)は、何も書き換えない。
    """
    if _has_grid_positions(discs):
        return
    pair_index = -1
    pair_has_disc = True
    for disc in discs:
        if not isinstance(disc, dict) or disc.get("type") not in PAIR_TYPES:
            continue
        if disc["type"] == "Sail" or pair_has_disc:
            pair_index += 1
            pair_has_disc = False
        if disc["type"] == "Disc":
            pair_has_disc = True
        disc["left"] = PAIR_LEFT_STEP * pair_index
        disc["top"] = 0


def _to_nested(discs: list) -> list:
    """Magazine / PastOrFuture の discs を配列の配列にする。

    直接並んだ disc は、連続するものを1つの内側配列にまとめる(実データの形 `[[disc, …]]`)。
    既にある内側配列はそのまま残す。
    """
    nested = []
    run = []
    for item in discs:
        if isinstance(item, dict):
            run.append(item)
            continue
        if run:
            nested.append(run)
            run = []
        if isinstance(item, list):
            nested.append(item)
    if run:
        nested.append(run)
    return nested


def _process_disc(disc: dict, counter: _IdentifierCounter) -> dict:
    disc = sanitize_value(disc)

    for key in MISSPELLED_IDENTIFIER_KEYS:
        disc.pop(key, None)
    disc["identifier"] = counter.next(disc.get("type"))

    for key in NUMERIC_KEYS & disc.keys():
        disc[key] = _to_number(disc[key])

    if isinstance(disc.get("discs"), list):
        if disc.get("type") in NESTED_DISCS_TYPES:
            disc["discs"] = _to_nested(disc["discs"])
        disc["discs"] = _process_discs(disc["discs"], counter)
        if disc.get("type") == "Foundation":
            _align_pairs(disc["discs"])
    sailing_ship = disc.get("sailingShip")
    if isinstance(sailing_ship, dict) and isinstance(sailing_ship.get("discs"), list):
        sailing_ship["discs"] = _process_discs(sailing_ship["discs"], counter)
    return disc


def _process_discs(discs: list, counter: _IdentifierCounter) -> list:
    processed = []
    for item in discs:
        if isinstance(item, list):
            # Magazine / PastOrFuture の discs は配列の配列
            processed.append(_process_discs(item, counter))
        elif isinstance(item, dict):
            processed.append(_process_disc(item, counter))
    return processed


def _wrap_in_single_foundation(discs: list) -> list:
    """トップレベルを Foundation 1つにまとめる(仕様: Foundation は1つ)。

    既に Foundation 1つだけならそのまま。それ以外は、最初の Foundation の属性を引き継ぎ、
    各 Foundation の discs とトップレベルの他の disc を、元の順番でその discs に入れる。
    """
    items = [item for item in discs if isinstance(item, (dict, list))]
    foundations = [item for item in items if isinstance(item, dict) and item.get("type") == "Foundation"]
    if len(items) == 1 and len(foundations) == 1:
        return items

    source = foundations[0] if foundations else DEFAULT_FOUNDATION
    foundation = {key: value for key, value in source.items() if key != "discs"}
    children = []
    for item in items:
        if isinstance(item, list):
            children.extend(item)
        elif item.get("type") == "Foundation":
            inner = item.get("discs")
            if isinstance(inner, list):
                children.extend(inner)
        else:
            children.append(item)
    foundation["discs"] = children
    return [foundation]


def normalize_discs(discs: list) -> list:
    """Foundation 1つに包み、ペアの位置をそろえ、identifier を全体で一意に振り直し、
    数値を正規化し、危険な HTML を取り除く。"""
    return _process_discs(_wrap_in_single_foundation(discs), _IdentifierCounter())


def normalize_without_sb(discs: list | dict) -> dict | list:
    """without_sb 用。Foundation で包まず、[] を外して disc 1つで返す。

    identifier の振り直し・数値の正規化・危険な HTML の除去は normalize_discs と同じく行う。
    disc が0個か2個以上なら、内容を捨てないよう配列のまま返す。
    """
    items = [discs] if isinstance(discs, dict) else discs
    processed = _process_discs(items, _IdentifierCounter())
    return processed[0] if len(processed) == 1 else processed
