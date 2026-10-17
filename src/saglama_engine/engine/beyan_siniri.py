"""A same-period KAFİF declaration above the measured upper bound.

The engine's 5F/6I numerators are upper bounds of the items the financial
statements print, minus what the notes prove permissible. The varlık and borç
notes say so in a neutral sentence (screens.BOUND_SENTENCE, «Oran bu nedenle
mali tablodaki kalemlere göre üst sınırdır»; the lease extension's
EXTENSION_BOUND_SENTENCE). The company's own KAFİF form can still declare a
higher ratio when it counts more on a line than the statement shows (SASA
2026/6A: borç 39,29 % measured, 41,35 % declared; the form's I.6 «Diğer
Borçlar» is 19.062.189 bin TL, the statement's Diğer Borçlar 41.179 +
8.226.653 = 8.267.832 bin TL). The record shows both figures, so the note adds
that the declared ratio is above the bound.

The bound sentence stays only when the form's lines can be set against the
statement (one period, one consolidation basis, a known unit, each line read
once) and no form line counts an amount on a line the statement reading shows
as 0. Such a zero is either a nil line or a caption the reading did not take
(BUCIM 30.06.2026 p4 «Özkaynak Yöntemi ile Değerlenen Yatırımlar»; BASGZ and
DOFER print their missed captions too, and their forms cannot be set against
the statement because the statement's consolidation basis is not read), so
«mali tablodaki kalemlere göre üst sınırdır» could be false. Otherwise the note
says only that the declaration is above this measurement (wording review
17.10.2026, W1). A screen whose read is not proven complete (engine/okuma.py)
prints no bound at all; the declaration is then named after its neutral
sentence, again as above this measurement.

Form line amounts are not printed on the record (wording review W10 and W13:
the record links to the company's own form instead of repeating it, and a form
line read beside a statement line invites questions the record cannot answer);
the export report lists them for review. Nothing here changes a ratio, a bound, a status or a certainty:
only the note text of the varlık and borç screens. The publication audit
recomputes every other field and leaves ``numerator_note`` out of the comparison.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from typing import Any

from .dipnot import format_pct_tr
from .screens import BOUND_SENTENCE, EXTENSION_BOUND_SENTENCE, READ_PENDING_SENTENCE, OlcumResult
from .statements import EXTRA_LIABILITY_CAPTIONS, ParsedStatement

# the sentences that claim the bound (screens.py); kept for the old exports' tests
UPPER_BOUND_CLAIM = "Oran bu nedenle üst sınırdır; gerçek oran bundan yüksek çıkmaz."
STATEMENT_ONLY_BOUND = BOUND_SENTENCE
BOUND_CLAIMS = (BOUND_SENTENCE, EXTENSION_BOUND_SENTENCE)

# (screen, declared-ratio key, KAFİF table, lines): each line is its form code,
# the label the export report prints, the form rows it sums (matched on the row
# text) and the engine captions the statement side sums. The borrowings are one
# line (I.1 to I.3): issuers split I.1/I.2 differently from the statement's own
# captions (SASA prints the current portion inside «Kısa vadeli borçlanmalar»),
# and the parser's standalone additions (leases and other financial
# liabilities) count on the statement side, as most forms carry them in I.1/I.3.
_LINES: dict[str, tuple[str, str, tuple[tuple[str, str, tuple[str, ...], tuple[str, ...]], ...]]] = {
    "varlik": ("varlik_pct", "F", (
        ("F.1", "Nakit ve Nakit Benzerleri", ("nakit ve nakit benzerleri",), ("nakit_ve_nakit_benzerleri",)),
        ("F.2", "Finansal Yatırımlar (dönen+duran)", ("finansal yatirimlar",), ("finansal_yatirimlar",)),
        ("F.3", "Türev Araçlar (varlık)", ("turev araclar",), ("turev_araclar_varlik",)),
        ("F.4", "Finans Sektörü Faaliyetlerinden Alacaklar", ("finans sektoru faaliyetlerinden alacaklar",),
         ("finans_sektoru_alacaklar",)),
        ("F.5", "Özkaynak Yöntemiyle Değerlenen Yatırımlar", ("ozkaynak yontemiyle degerlenen yatirimlar",),
         ("ozkaynak_yontemi_yatirimlar",)),
        ("F.6", "İştirakler, İş Ortaklıkları ve Bağlı Ortaklıklardaki Yatırımlar",
         ("istirakler, is ortakliklari ve bagli ortakliklardaki yatirimlar",), ("istirak_yatirimlari",)),
    )),
    "borc": ("borc_pct", "I", (
        ("I.1-I.3", "Borçlanmalar (kısa ve uzun vadeli)",
         ("kisa vadeli borclanmalar", "uzun vadeli borclanmalarin kisa vadeli kisimlari", "uzun vadeli borclanmalar"),
         ("kisa_vadeli_borclanmalar", "uv_borclanmalarin_kv_kisimlari", "uzun_vadeli_borclanmalar",
          *EXTRA_LIABILITY_CAPTIONS)),
        ("I.4", "Türev Araçlar (yükümlülük)", ("turev araclar",), ("turev_araclar_yukumluluk",)),
        ("I.5", "Finans Sektörü Faaliyetlerinden Borçlar", ("finans sektoru faaliyetlerinden borclar",),
         ("finans_sektoru_borclar",)),
        ("I.6", "Diğer Borçlar", ("diger borclar",), ("diger_borclar",)),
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


def line_gaps(stmt: ParsedStatement, form: Mapping[str, Any] | None
              ) -> dict[str, list[tuple[str, str, Decimal, Decimal]] | None] | None:
    """Per screen: (form line, label, declared TL, statement TL) for every form
    line that counts more than the statement reading, a statement side of 0
    included; a screen whose lines are not each read exactly once maps to None.
    None when the form cannot be set against the statement at all: another
    period, another or an unknown consolidation basis, or an unknown unit."""
    if not isinstance(form, Mapping) or str(form.get("period") or "") != stmt.label:
        return None
    if not _basis_matches(form.get("konsolide"), stmt.consolidated):
        return None
    form_scale = _FORM_UNITS.get(" ".join(str(form.get("unit") or "").split()).casefold())
    stmt_scale = stmt.tl_multiplier
    if form_scale is None or stmt_scale is None:
        return None
    out: dict[str, list[tuple[str, str, Decimal, Decimal]] | None] = {}
    tables = form.get("tables") if isinstance(form.get("tables"), Mapping) else {}
    for kind, (_key, table_name, lines) in _LINES.items():
        rows = _form_rows(tables.get(table_name))
        gaps: list[tuple[str, str, Decimal, Decimal]] | None = []
        for code, label, form_keys, captions in lines:
            found = [rows.get(key, []) for key in form_keys]
            if any(len(values) != 1 for values in found):
                gaps = None
                break                      # the form's lines are not read exactly once
            declared_tl = sum((values[0] for values in found), Decimal(0)) * form_scale
            statement_tl = sum((stmt.caption(c) for c in captions), Decimal(0)) * stmt_scale
            if declared_tl > statement_tl:
                gaps.append((code, label, declared_tl, statement_tl))
        out[kind] = gaps
    return out


def note_declaration_above_bound(olcum: OlcumResult, declaration: Mapping[str, Any] | None,
                                 gaps: Mapping[str, list[tuple[str, str, Decimal, Decimal]] | None] | None = None,
                                 ) -> OlcumResult:
    """Name the company's same-period declared ratio on the varlık and borç
    screens when it is above the measured upper bound. The bound sentence stays
    only when the screen's form lines were set against the statement and none
    counts an amount the statement reading shows as 0 (``gaps`` from
    :func:`line_gaps`; None = not comparable). Everything else of the
    measurement stays as computed."""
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
        claim = next((c for c in BOUND_CLAIMS if screen is not None and c in screen.numerator_note), None)
        # a read not proven complete prints no bound (engine/okuma.py); the
        # declaration is then named after its neutral sentence
        pending = screen is not None and claim is None and READ_PENDING_SENTENCE in screen.numerator_note
        if screen is None or (claim is None and not pending) or not declared.is_finite() \
                or declared <= Decimal(str(screen.value_pct)):
            continue
        lines = gaps.get(kind) if isinstance(gaps, Mapping) else None
        unread = lines is None or any(statement == 0 for _code, _label, _declared, statement in lines)
        pct = format_pct_tr(declared)
        if pending:
            claim = READ_PENDING_SENTENCE
            text = f"{claim} Şirketin aynı döneme ait KAFİF beyanındaki oran (yüzde {pct}) bu ölçümün üstündedir."
        elif unread:
            text = f"Şirketin aynı döneme ait KAFİF beyanındaki oran (yüzde {pct}) bu ölçümün üstündedir."
        else:
            text = f"{claim} Şirketin aynı döneme ait KAFİF beyanındaki oran (yüzde {pct}) bu sınırın üstündedir."
        screens[kind] = replace(screen, numerator_note=screen.numerator_note.replace(claim, text))
        changed = True
    return replace(olcum, screens=screens) if changed else olcum


def gaps_for_report(gaps: Mapping[str, list[tuple[str, str, Decimal, Decimal]] | None] | None
                    ) -> dict[str, list[dict[str, Any]]]:
    """The form lines above the statement reading, for the export report (not the site)."""
    return {kind: [{"line": code, "label": label, "declared_tl": float(declared),
                    "statement_tl": float(statement)} for code, label, declared, statement in rows]
            for kind, rows in (gaps or {}).items() if rows}
