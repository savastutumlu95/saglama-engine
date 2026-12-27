"""How one printed debt line is placed, or refused.

A balance sheet prints its liabilities line by line, and every company words them a little
differently. The reader has a dictionary of wordings. The wrong 3.38 % of 2026 came from
lines that were not in it: they were skipped, and what is skipped counts as zero.

Two rules keep that from coming back. Since 5 September 2026 a debt wording the reader cannot place
stops the statement. Since version 1.2.0 the rule is turned round: a line passes as «other» only when
its name is on the list of captions that are not debt (``ir/bolumler.py``). Any name on neither list
stops the statement too. This module runs both on printed lines, with the reader's own definitions.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from .engine.errors import StatementError
from .ir import bolumler
from .ir import parse as reader

SECTIONS = {"short-term": "kv", "long-term": "uv"}
LEASE_CATEGORIES = ("kiralama_borclari", "finansal_kiralama_borclari")


class UnknownDebtLine(StatementError):
    """A liability line the reader cannot place. No ratio is computed."""


@dataclass(frozen=True)
class PrintedLine:
    label: str
    section: str          # "short-term" | "long-term"
    amount: Decimal       # the current-period amount


@dataclass(frozen=True)
class Placement:
    line: PrintedLine
    kind: str             # "debt" | "lease" | "other"
    code: str | None      # the reader's code of a debt line
    by_dictionary: bool   # found as a main caption: the only way there was before 5 September 2026


def place(line: PrintedLine) -> Placement:
    """Place one line. Raises :class:`UnknownDebtLine` for a debt wording the reader has no place
    for, and for a name that is on neither list."""
    section = SECTIONS[line.section]
    caption = reader.strip_not_ref(reader._unglue_words(reader.norm(line.label)))[0]
    entry = reader._match_caption(caption, "bilanco", section, set())
    if entry is not None:
        kind = "debt" if entry.code in reader._DEBT_ROW_CODES else "other"
        return Placement(line, kind, entry.code, by_dictionary=True)
    category = reader._extra_liability_category(caption)
    if category is not None:
        kind = "lease" if category in LEASE_CATEGORIES else "debt"
        return Placement(line, kind, f"ek_{category}_{section}", by_dictionary=False)
    component = reader._borrowing_component_code(caption, section)
    if component is not None:
        return Placement(line, "debt", component, by_dictionary=False)
    names_a_debt = reader._is_financial_liability(caption) or reader._unplaced_debt_caption(caption, section)
    if names_a_debt and line.amount != 0:
        raise UnknownDebtLine(
            f"{line.section}: {line.label!r} ({line.amount:,}) names a financial debt this reader cannot place; "
            "statement refused, absence is not zero")
    name = {"ad": line.label}
    if line.amount != 0 and (bolumler.borc_adi(name) or bolumler.borc_disi(name) is None):
        raise UnknownDebtLine(
            f"{line.section}: {line.label!r} ({line.amount:,}) is on no list of captions that are not debt; "
            "statement refused, absence is not zero")
    return Placement(line, "other", None, by_dictionary=False)


def debt_total(placements: Iterable[Placement], *, dictionary_only: bool = False) -> Decimal:
    """The debt in these lines. ``dictionary_only`` repeats the reading of July 2026: a line outside
    the dictionary was passed over in silence."""
    return sum((p.line.amount for p in placements
                if p.kind == "debt" and (p.by_dictionary or not dictionary_only)), Decimal(0))
