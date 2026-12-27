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
prints no bound at all and its note names no declaration: the record's
declaration line shows both figures (fix round 17.10.2026).

Form line amounts are not printed on the record (wording review W10 and W13:
the record links to the company's own form instead of repeating it, and a form
line read beside a statement line invites questions the record cannot answer);
the export report lists them for review. The note functions change no ratio, bound, status or certainty,
only the note text of the varlık and borç screens. The publication audit
recomputes every other field and leaves ``numerator_note`` out of the comparison.

One function changes a status, never a figure: :func:`faaliyet_geliri_baglar`
(ruling of 24.12.2026) does not let a record keep a clean label when the
company's own form declares income from an activity outside the principles
(table B) that would take our upper end over the threshold.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import replace
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from .dipnot import format_pct_tr
from .screens import BOUND_SENTENCE, CERTAINTY_BEYAN, EXTENSION_BOUND_SENTENCE, OlcumResult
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
        # a read not proven complete prints no bound (engine/okuma.py) and no
        # sentence about the declaration either: the record's declaration line
        # already sets the declared ratio beside the measurement on the items
        # read, and a missed caption of the read can be the whole gap (BASGZ,
        # BUCIM, DOFER varlık; fix round 17.10.2026)
        if screen is None or claim is None or not screen.okuma_tam or not declared.is_finite() \
                or declared <= Decimal(str(screen.value_pct)):
            continue
        lines = gaps.get(kind) if isinstance(gaps, Mapping) else None
        unread = lines is None or any(statement == 0 for _code, _label, _declared, statement in lines)
        pct = format_pct_tr(declared)
        if unread:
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


def form_hasilati_sifir(form: dict[str, Any]) -> bool:
    """True when the form writes 0 on its own revenue row (table 4E, «1) Hasılat»)."""
    rows = ((form.get("tables") or {}).get("E") or {}).get("rows") or []
    return any(str(r.get("label") or "").strip().endswith(") Hasılat") and str(r.get("value")).strip() in ("0", "0,00") for r in rows)


_FORM_BIRIMI = {"TL": 1, "1 TL": 1, "1.000 TL": 1000, "bin TL": 1000, "1.000.000 TL": 1_000_000, "milyon TL": 1_000_000}


# the form says «TL» but its amounts are in thousands. Tested on 24.12.2026 for 321 of the 322 forms with a measurement (declared debt or
# asset sum ÷ declared ratio, or revenue, against the company's own statement): this is the only one
_BIRIM_DUZELTMESI = {("TKFEN", "2026/6A"): 1000}
_J_SATIRI = {2: r"\s*2\)\s*Katılım bankalarından", 3: r"\s*3\)\s*Kira sertifikası"}


def beyan_edilen_j_satiri(form: dict[str, Any], satir: int) -> int | None:
    """Table J of the form, row 2 («Katılım bankalarından alınmış krediler») or row 3 («Kira sertifikası, sukuk vb. … ihraçlar»), in
    full TL: the page names both beside the debt ratio (decisions of 23 and 24.12.2026). None when the row, its amount or the
    form's unit is not read, and for 0."""
    kat = _BIRIM_DUZELTMESI.get((str(form.get("ticker")), str(form.get("period"))), _FORM_BIRIMI.get(str(form.get("unit") or "").strip()))
    rows = ((form.get("tables") or {}).get("J") or {}).get("rows") or []
    ham = next((str(r.get("value")) for r in rows if re.match(_J_SATIRI[satir], str(r.get("label") or ""))), "")
    if kat is None or not re.fullmatch(r"\d{1,3}(?:\.\d{3})*|\d+", ham):
        return None
    tutar = int(ham.replace(".", ""))
    if satir == 2 and not tutar:
        # the company wrote its participation-bank loans into row 4 and says so in that row's explanation (SNGYO 2026/6A «Katılım Bankalarından
        # Alınmış Krediler = 3.613.312.695 TL»; MERCN): the row's number is not what counts
        m = _J4_KATILIM.search(str((((form.get("tables") or {}).get("J") or {}).get("aciklamalar") or {}).get("4") or ""))
        tutar = int(m.group(1).replace(".", "")) if m else 0
    return tutar * kat or None


_J4_KATILIM = re.compile(r"katılım bankaların?dan (?:alınmış|alınan|kullanılan) krediler\W{0,4}(\d{1,3}(?:\.\d{3})+)(?![\d.])", re.I)
_BIRIM = {"TL": 1, "bin TL": 1000, "milyon TL": 1_000_000}


# «2025 yılına ait» misleads where the company's year ends in June: the form's loans and other payables equal the report's column of that day divided
# by the same index factor (MERKO 30.09.2026 p. 4; blind reader, 24.12.2026)
_OZEL_YIL_SONU = {("MERKO", "2025/Yıllık"): "30.06.2026"}


def beyanli(stmt: ParsedStatement, form: Mapping[str, Any] | None) -> ParsedStatement:
    """``stmt`` with the participation-bank loans of the company's newest form (table J, row 2) in the statement's own unit: the debt
    screen takes them off the proven loans (screens.py ``_beyan_dusumu``). The same rule for every company, by the decision of
    24.12.2026; until then only where the amount moved a line of the answer."""
    if not isinstance(form, Mapping) or stmt.unit not in _BIRIM or not form.get("period"):
        return stmt
    for satir, alan in ((2, "beyan_j2"), (3, "beyan_j3")):          # row 3: the company's own lease certificates (EKGYO, BIENY, SMRTG)
        declared = beyan_edilen_j_satiri(dict(form), satir)
        value = int((Decimal(declared) / _BIRIM[stmt.unit]).quantize(Decimal(1), ROUND_HALF_UP)) if declared else 0
        if value:
            gun = _OZEL_YIL_SONU.get((str(form.get("ticker")), str(form["period"])))
            stmt = replace(stmt, **{alan: {"value": value, "form_donem": str(form["period"]), **({"form_gunu": gun} if gun else {})}})
    return stmt


def beyan_edilen_faaliyet_geliri(form: dict[str, Any]) -> list[dict[str, int]]:
    """Table B of the form (Rehber 3.2: tobacco retail, services to and rent from companies outside the principles, advertising), the rows
    above 0 in full TL. The measurement holds none of it (component 4B is 0 there), so the page names it beside the income ratio (GMTAS,
    HOROZ, SOKM; last readers, 24.12.2026)."""
    kat = _BIRIM_DUZELTMESI.get((str(form.get("ticker")), str(form.get("period"))), _FORM_BIRIMI.get(str(form.get("unit") or "").strip()))
    out = []
    for r in ((form.get("tables") or {}).get("B") or {}).get("rows") or []:
        no, ham = re.match(r"\s*([1-4])\)\s*Rehber madde 3\.2\.[2-5]", str(r.get("label") or "")), str(r.get("value"))
        if kat and no and re.fullmatch(r"\d{1,3}(?:\.\d{3})*|\d+", ham) and int(ham.replace(".", "")):
            out.append({"satir": int(no.group(1)), "tutar": int(ham.replace(".", "")) * kat})
    return out


def _tablo_toplami(form: Mapping[str, Any], tablo: str) -> int | None:
    """the sum of a form table's rows; None when a row is not a plain number (a form that was not read whole proves nothing)"""
    satirlar = ((form.get("tables") or {}).get(tablo) or {}).get("rows") or []
    toplam = 0
    for r in satirlar:
        ham = str(r.get("value") or "").strip()
        if not re.fullmatch(r"\d{1,3}(?:\.\d{3})*|\d+", ham):
            return None
        toplam += int(ham.replace(".", ""))
    return toplam if satirlar else None


def beyan_edilen_faaliyet_payi(form: Mapping[str, Any] | None) -> Decimal | None:
    """Table B of the company's own form (income from activities outside the principles) as a share of its table E (total income), in per
    cent with two decimals. Both tables are in the form's own unit, so the unit does not matter. None when either was not read whole."""
    if not isinstance(form, Mapping):
        return None
    b, e = _tablo_toplami(form, "B"), _tablo_toplami(form, "E")
    return None if b is None or not e else (Decimal(b) * 100 / Decimal(e)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def faaliyet_geliri_baglar(olcum: OlcumResult, form: Mapping[str, Any] | None) -> OlcumResult:
    """24.12.2026 (MOPAS, KIMMR, OZGYO): the statements do not print income from tobacco retail, from rent paid by companies outside the
    principles and the like (component 4B is 0 in the measurement); only the form does. When that declared share, added to our upper end,
    passes the income threshold, a clean label would be better than what the company itself has filed. The result is then «karar beyana
    bağlı»; the measured figures stay. A company that answers «Evet» in the form is held by the activity guard and keeps that label."""
    gelir = olcum.screens.get("gelir")
    if olcum.status not in ("uygun", "yakin") or gelir is None or not all(s.okuma_tam for s in olcum.screens.values()):
        return olcum
    if any(str(v).strip().upper() == "EVET" for v in ((form or {}).get("faaliyet") or {}).values()):
        return olcum
    pay = beyan_edilen_faaliyet_payi(form)
    if not pay:
        return olcum
    alt, ust = (Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) + pay for x in (gelir.lower_pct_effective, gelir.value_pct))
    if ust <= Decimal(str(gelir.threshold_pct)):
        return olcum
    return replace(olcum, status="beyana_bagli", certainty=CERTAINTY_BEYAN, beyana_bagli_screens=(gelir.screen_id,),
                   faaliyet_geliri={"pay_pct": float(pay), "alt_pct": float(alt), "ust_pct": float(ust), "period": str((form or {}).get("period") or "")})
