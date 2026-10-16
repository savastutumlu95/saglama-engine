"""A same-period KAFİF declaration above the measured upper bound.

The engine's 5F/6I numerators are upper bounds of the items the financial
statements print: the deductions (5G/6J) are unknown and taken as 0, so the
note says «gerçek oran bundan yüksek çıkmaz». The company's own KAFİF form can
still declare a higher ratio when it counts more on a line than the statement
shows (SASA 2026/6A: borç 39,29 % measured, 41,35 % declared; the form's I.6
«Diğer Borçlar» is 19.062.189 bin TL, the statement's Diğer Borçlar 41.179 +
8.226.653 = 8.267.832 bin TL). The record shows both figures, so the bound
sentence may not claim more than the statement supports. Here the claim is
replaced with a neutral sentence that names the declared ratio and, where the
form's own lines can be set against the statement's captions in one unit and
on one consolidation basis, each line on which the declaration counts more.

Nothing here changes a ratio, a bound, a status or a certainty: only the note
text of the varlık and borç screens. The publication audit recomputes every
other field and leaves ``numerator_note`` out of the comparison.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from typing import Any

from .dipnot import format_amount_tr, format_pct_tr
from .screens import OlcumResult
from .statements import EXTRA_LIABILITY_CAPTIONS, ParsedStatement

UPPER_BOUND_CLAIM = "Oran bu nedenle üst sınırdır; gerçek oran bundan yüksek çıkmaz."
STATEMENT_ONLY_BOUND = "Oran bu nedenle mali tablodaki kalemlere göre üst sınırdır."

# (screen, declared-ratio key, KAFİF table, lines): each line is the label the
# note prints, the form rows it sums (matched on the row text) and the engine
# captions the statement side sums. The borrowings are one line: issuers split
# I.1/I.2 differently from the statement's own captions (SASA prints the current
# portion inside «Kısa vadeli borçlanmalar»), and the parser's standalone
# additions (leases and other financial liabilities) count on the statement
# side, as most forms carry them in I.1/I.3.
_LINES: dict[str, tuple[str, str, tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...]]] = {
    "varlik": ("varlik_pct", "F", (
        ("Nakit ve Nakit Benzerleri", ("nakit ve nakit benzerleri",), ("nakit_ve_nakit_benzerleri",)),
        ("Finansal Yatırımlar (dönen+duran)", ("finansal yatirimlar",), ("finansal_yatirimlar",)),
        ("Türev Araçlar (varlık)", ("turev araclar",), ("turev_araclar_varlik",)),
        ("Finans Sektörü Faaliyetlerinden Alacaklar", ("finans sektoru faaliyetlerinden alacaklar",),
         ("finans_sektoru_alacaklar",)),
        ("Özkaynak Yöntemiyle Değerlenen Yatırımlar", ("ozkaynak yontemiyle degerlenen yatirimlar",),
         ("ozkaynak_yontemi_yatirimlar",)),
        ("İştirakler, İş Ortaklıkları ve Bağlı Ortaklıklardaki Yatırımlar",
         ("istirakler, is ortakliklari ve bagli ortakliklardaki yatirimlar",), ("istirak_yatirimlari",)),
    )),
    "borc": ("borc_pct", "I", (
        ("Borçlanmalar (kısa ve uzun vadeli)",
         ("kisa vadeli borclanmalar", "uzun vadeli borclanmalarin kisa vadeli kisimlari", "uzun vadeli borclanmalar"),
         ("kisa_vadeli_borclanmalar", "uv_borclanmalarin_kv_kisimlari", "uzun_vadeli_borclanmalar",
          *EXTRA_LIABILITY_CAPTIONS)),
        ("Türev Araçlar (yükümlülük)", ("turev araclar",), ("turev_araclar_yukumluluk",)),
        ("Finans Sektörü Faaliyetlerinden Borçlar", ("finans sektoru faaliyetlerinden borclar",),
         ("finans_sektoru_borclar",)),
        ("Diğer Borçlar", ("diger borclar",), ("diger_borclar",)),
    )),
}
_FORM_UNITS = {"tl": Decimal(1), "1.000 tl": Decimal(1_000), "bin tl": Decimal(1_000),
               "1.000.000 tl": Decimal(1_000_000), "milyon tl": Decimal(1_000_000)}
_ROW_NUMBER = re.compile(r"^\s*\d+\)\s*")
_FORM_AMOUNT = re.compile(r"^-?\d{1,3}(?:\.\d{3})*$")


def _row_key(label: str) -> str:
    from ..ir.parse import norm   # the parser's Turkish-safe folding

    text = norm(_ROW_NUMBER.sub("", str(label)))
    return re.sub(r"\s*\(.*$", "", text).strip()


def _form_rows(table: Any) -> dict[str, list[Decimal]]:
    """Amount rows of one KAFİF table by folded label (yes/no rows skipped)."""
    out: dict[str, list[Decimal]] = {}
    rows = table.get("rows") if isinstance(table, Mapping) else None
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, Mapping):
            continue
        value = str(row.get("value", "")).strip()
        if not _FORM_AMOUNT.fullmatch(value):
            continue
        try:
            amount = Decimal(value.replace(".", ""))
        except InvalidOperation:
            continue
        out.setdefault(_row_key(str(row.get("label", ""))), []).append(amount)
    return out


def _basis_matches(declared: Any, consolidated: bool | None) -> bool:
    text = " ".join(str(declared or "").split()).casefold()
    if consolidated is None or text not in ("konsolide", "konsolide olmayan"):
        return False
    return (text == "konsolide") is consolidated


def line_gaps(stmt: ParsedStatement, form: Mapping[str, Any] | None) -> dict[str, list[tuple[str, Decimal, Decimal, str]]]:
    """Per screen: (label, declared amount, statement amount, unit) for every
    form line that counts more than a nonzero statement amount. Empty when the
    form cannot be set against the statement exactly: another period, another
    consolidation basis, an unknown unit, or a line not found exactly once."""
    out: dict[str, list[tuple[str, Decimal, Decimal, str]]] = {}
    if not isinstance(form, Mapping) or str(form.get("period") or "") != stmt.label:
        return out
    if not _basis_matches(form.get("konsolide"), stmt.consolidated):
        return out
    form_scale = _FORM_UNITS.get(" ".join(str(form.get("unit") or "").split()).casefold())
    stmt_scale = stmt.tl_multiplier
    if form_scale is None or stmt_scale is None:
        return out
    tables = form.get("tables") if isinstance(form.get("tables"), Mapping) else {}
    for kind, (_key, table_name, lines) in _LINES.items():
        rows = _form_rows(tables.get(table_name))
        gaps: list[tuple[str, Decimal, Decimal, str]] = []
        for label, form_keys, captions in lines:
            found = [rows.get(key, []) for key in form_keys]
            if any(len(values) != 1 for values in found):
                gaps = []
                break                      # the form's lines are not read exactly once
            declared_tl = sum((values[0] for values in found), Decimal(0)) * form_scale
            statement_tl = sum((stmt.caption(c) for c in captions), Decimal(0)) * stmt_scale
            # a zero statement side is not named: it is either a nil line or a
            # caption the parser did not read (BUCIM 30.06.2026 p4 prints
            # «Özkaynak Yöntemi ile Değerlenen Yatırımlar 1.150.506.796»), and
            # «mali tabloda bu kalem 0 TL» would then be false
            if declared_tl > statement_tl > 0:
                if form_scale == stmt_scale:
                    gaps.append((label, declared_tl / stmt_scale, statement_tl / stmt_scale, stmt.unit))
                else:
                    gaps.append((label, declared_tl, statement_tl, "TL"))
        if gaps:
            out[kind] = gaps
    return out


def note_declaration_above_bound(olcum: OlcumResult, declaration: Mapping[str, Any] | None,
                                 gaps: Mapping[str, list[tuple[str, Decimal, Decimal, str]]] | None = None,
                                 ) -> OlcumResult:
    """Replace the «gerçek oran bundan yüksek çıkmaz» claim of the varlık and
    borç screens when the company's same-period declaration is above the
    measured upper bound; everything else of the measurement stays as computed."""
    if not isinstance(declaration, Mapping) or str(declaration.get("period") or "") != olcum.period_label:
        return olcum
    screens = dict(olcum.screens)
    changed = False
    for kind, (key, _table, _lines) in _LINES.items():
        screen = screens.get(kind)
        try:
            declared = Decimal(str(declaration.get(key)))
        except (InvalidOperation, TypeError, ValueError):
            continue
        if screen is None or not declared.is_finite() or declared <= Decimal(str(screen.value_pct)) \
                or UPPER_BOUND_CLAIM not in screen.numerator_note:
            continue
        parts = [STATEMENT_ONLY_BOUND,
                 f"Şirketin aynı döneme ait KAFİF beyanındaki oran (yüzde {format_pct_tr(declared)}) "
                 "bu sınırın üstündedir."]
        for label, declared_amount, statement_amount, unit in (gaps or {}).get(kind, []):
            parts.append(f"Beyandaki {label} satırı {format_amount_tr(declared_amount, unit)}; "
                         f"mali tabloda bu kalem {format_amount_tr(statement_amount, unit)}.")
        screens[kind] = replace(screen, numerator_note=screen.numerator_note.replace(
            UPPER_BOUND_CLAIM, " ".join(parts)))
        changed = True
    return replace(olcum, screens=screens) if changed else olcum
