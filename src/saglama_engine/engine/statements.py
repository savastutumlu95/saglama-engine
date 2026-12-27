"""Parsed financial-statement schema — the engine's input contract.

THE INTERCHANGE (the PDF reader writes, the engine reads): one JSON file per company
period under ``data/parsed/ir/`` (suggested name ``<TICKER>_<period_end>.json``),
captions per the KAFİF dictionary in the KAFİF form. The engine never
fabricates: a caption the parser could not determine must be ABSENT or null —
then the statement is rejected with the exact list of missing captions (an
unknown treated as 0 would silently understate a numerator). A caption the
statement genuinely lacks is an explicit ``0``.

Shape (values may be bare numbers or ``{"value": n, "page": p, "note": s}``
objects — the fixture/parser style):

    {
      "ticker": "OTKAR",
      "name": "Otokar Otomotiv ve Savunma Sanayi A.Ş.",
      "period_end": "2024-06-30",
      "period_label": "2024/6A",            # optional; derived from month if absent
      "unit": "bin TL",
      "consolidated": true,                  # optional
      "audit": "sınırlı denetim",           # optional free text
      "sources": [{"label": "...", "url": "...", "sha256": "...", "date": "...",
                   "fetched_at": "...", "published_at": "...", "file": "..."}],
      "captions": { <all REQUIRED_CAPTIONS, numbers> },
      "adjustments": {                       # optional blocks B/D/G/J
        "D": {"total": 1683155, "basis": "dipnot",
               "items": [{"label": "ticari kur farkı", "value": 1184065, "note": "dipnot 17"}],
               "exhaustive": false},
        ...
      },
      "breakdowns": {                        # optional dipnot detail (BMD/AAOIFI exactness)
        "nakit": {"vadeli_mevduat": n, "vadesiz_mevduat": n, "diger_nakit": n,
                   "faiz_gelir_tahakkuku": n},
        "borclanmalar": {"banka_kredileri": n, "tahvil_ihraclari": n,
                          "kiralama_borclari": n},
        "faizli_menkul_kiymetler": n
      }
    }

Adjustment blocks (KAFİF 4B / 4D / 5G / 6J) are the company-declaration side of
the recomputability split: when a block is ABSENT the engine
defaults it to 0 and marks the ratio ``bounded`` (an upper bound). When present,
``exhaustive: true`` states the decomposition is complete (rare); anything else
keeps ``bounded`` true — the ihtiyat rule (Rehber 4.1 son cümle) leaves
unprovable residue in the numerator, so the ratio remains an upper bound.
"""

from __future__ import annotations

import json
import re
from copy import deepcopy
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal, DecimalException, Inexact, InvalidOperation, Overflow, localcontext
from pathlib import Path
from typing import Any

from ..ir import kaynak
from . import bekletme as _bekletme
from .errors import MarketCapError, StatementError

# --------------------------------------------------------------------------- #
# caption dictionary (KAFİF public statement captions)
# --------------------------------------------------------------------------- #
# key -> official Turkish caption (KAFİF 4C/4E/5F/5H/6I sides)
TR_CAPTIONS: dict[str, str] = {
    # gelir tablosu (4E = hasılat + 4C kalemleri)
    "hasilat": "Hasılat",
    "esas_faaliyet_diger_gelirler": "Esas Faaliyetlerden Diğer Gelirler",
    "finansman_gelirleri": "Finansman Gelirleri",
    "yatirim_faaliyet_gelirleri": "Yatırım Faaliyetlerinden Gelirler",
    "finans_sektoru_hasilati": "Finans Sektörü Faaliyetleri Hasılatı",
    "ozkaynak_yontemi_kar_zarar":
        "Özkaynak Yöntemiyle Değerlenen Yatırımların Karlarından (Zararlarından) Paylar",
    # bilanço varlık tarafı (5F + 5H)
    "nakit_ve_nakit_benzerleri": "Nakit ve Nakit Benzerleri",
    "finansal_yatirimlar": "Finansal Yatırımlar",
    "turev_araclar_varlik": "Türev Araçlar (varlık)",
    "finans_sektoru_alacaklar": "Finans Sektörü Faaliyetlerinden Alacaklar",
    "ozkaynak_yontemi_yatirimlar": "Özkaynak Yöntemiyle Değerlenen Yatırımlar",
    "istirak_yatirimlari": "İştirakler, İş Ortaklıkları ve Bağlı Ortaklıklardaki Yatırımlar",
    "toplam_varliklar": "Toplam Varlıklar",
    # bilanço borç tarafı (6I)
    "kisa_vadeli_borclanmalar": "Kısa Vadeli Borçlanmalar",
    "uv_borclanmalarin_kv_kisimlari": "Uzun Vadeli Borçlanmaların Kısa Vadeli Kısımları",
    "uzun_vadeli_borclanmalar": "Uzun Vadeli Borçlanmalar",
    "turev_araclar_yukumluluk": "Türev Araçlar (yükümlülük)",
    "finans_sektoru_borclar": "Finans Sektörü Faaliyetlerinden Borçlar",
    "diger_borclar": "Diğer Borçlar",
}

REQUIRED_CAPTIONS: tuple[str, ...] = tuple(TR_CAPTIONS)

# KAFİF-form side membership (which captions feed which sum)
GELIR_SUSPECTS = (  # 4C — özkaynak handled separately (zarar -> 0, Rehber 4.3)
    "esas_faaliyet_diger_gelirler",
    "finansman_gelirleri",
    "yatirim_faaliyet_gelirleri",
    "finans_sektoru_hasilati",
)
VARLIK_SUSPECTS = (  # 5F
    "nakit_ve_nakit_benzerleri",
    "finansal_yatirimlar",
    "turev_araclar_varlik",
    "finans_sektoru_alacaklar",
    "ozkaynak_yontemi_yatirimlar",
    "istirak_yatirimlari",
)
BASE_BORC_SUSPECTS = (  # existing six 6I captions; meanings never widened
    "kisa_vadeli_borclanmalar",
    "uv_borclanmalarin_kv_kisimlari",
    "uzun_vadeli_borclanmalar",
    "turev_araclar_yukumluluk",
    "finans_sektoru_borclar",
    "diger_borclar",
)
EXTRA_LIABILITY_CAPTIONS = (
    "ek_finansal_borclanmalar", "ek_kiralama_borclari", "ek_diger_finansal_yukumlulukler",
    # finance leases printed next to TFRS 16 leases on one face (parser 0.4.17)
    "ek_finansal_kiralama_borclari",
)
BORC_SUSPECTS = BASE_BORC_SUSPECTS + EXTRA_LIABILITY_CAPTIONS
# Lease liabilities the reader takes from the balance sheet (method version 3,
# 17.10.2026, owner's decision): TKBB Rehber 6.2 counts «kiralama işlemlerinden
# borçlar, finansal kiralama işlemlerinden borçlar» among the permissible debts,
# so the engine deducts them under 6J like a lease the notes prove. Two kinds:
# the standalone lease rows (these ek_ captions, each proven a section sibling)
# and the lease sub-rows inside a retained borrowing caption
# (``ParsedStatement.covered_leases``). The other standalone rows stay inside 6I
# as a precaution.
LEASE_EXTRA_CAPTIONS = ("ek_kiralama_borclari", "ek_finansal_kiralama_borclari")
OTHER_EXTRA_LIABILITY_CAPTIONS = tuple(k for k in EXTRA_LIABILITY_CAPTIONS if k not in LEASE_EXTRA_CAPTIONS)
# the borrowing captions a lease sub-row may sit inside (KAP's statement format
# prints «Kiralama işlemlerinden borçlar» as a component of these)
BORROWING_CAPTIONS = ("kisa_vadeli_borclanmalar", "uv_borclanmalarin_kv_kisimlari", "uzun_vadeli_borclanmalar")
# and the separate lines that are not lease captions: VBTYZ 30.06.2026 p5
# prints «Kullanım Hakkı Varlıklarına İlişkin Yükümlülükler 5.694.816» under
# «Diğer Finansal Yükümlülükler 7.314.282» (AMB-14: a lease the balance sheet
# shows on a line of its own is deducted under 6J; review wave 3, part 5, 04.11.2026)
LEASE_PARENT_CAPTIONS = BORROWING_CAPTIONS + OTHER_EXTRA_LIABILITY_CAPTIONS

# VERIFIED primary wording; the extension is [VARSAYIM] conservative presentation
# normalization, NOT a determination that every lease/financial liability bears
# interest. KAFIF J can only deduct amounts already inside I.
LIABILITY_PRIMARY_BASIS = (
    {
        "file": "data/raw/rules/kafif_bilgi_formu.pdf",
        "sha256": "d23452637870af2d80aa7f1aaac90e309682c0534a32f93c5398fcd881cccdc2",
        "pdf_page": 6,
        "quote": "Kısa Vadeli Borçlanmalar",
    },
    {
        "file": "data/raw/rules/kafif_bilgi_formu.pdf",
        "sha256": "d23452637870af2d80aa7f1aaac90e309682c0534a32f93c5398fcd881cccdc2",
        "pdf_page": 6,
        "quote": "I Tablosunda sayılan mali tablo kalemlerinde muhasebeleştirilmiş kısmı",
    },
    {
        "file": "data/raw/rules/tkbb_rehber.pdf",
        "sha256": "fcf391d329f5bcee5730ff03e3ab5008ff47eec61b7474942f62c3ee96e6bc6e",
        "pdf_page": 11,
        "quote": "kiralama işlemlerinden borçlar, finansal kiralama işlemlerinden borçlar",
    },
    {
        "file": "data/raw/rules/tkbb_rehber.pdf",
        "sha256": "fcf391d329f5bcee5730ff03e3ab5008ff47eec61b7474942f62c3ee96e6bc6e",
        "pdf_page": 11,
        "quote": "katılım bankaları hariç kullandıkları krediler",
    },
)

ADJUSTMENT_CODES = ("B", "D", "G", "J")

# --------------------------------------------------------------------------- #
# statement unit -> Turkish-lira scale
# --------------------------------------------------------------------------- #
# The ``unit`` field is the scale the issuer printed in the statement header.
# The IR parser (``saglama_engine.ir.parse``) emits EXACTLY this vocabulary:
#   "TL"        — "Türk Lirası" with no scale word          -> amounts × 1
#   "bin TL"    — "Bin Türk Lirası" / "bin TL"              -> amounts × 1 000
#   "milyon TL" — "Milyon Türk Lirası"                      -> amounts × 1 000 000
#   None        — no unit phrase found; the adapter writes "belirtilmemiş"
# Hand-built canonical statements use the same strings. Anything outside this
# vocabulary (including "belirtilmemiş") has NO multiplier: the ratios are still
# valid (numerator and denominator share the unknown scale) but TL amounts must
# be exported as null — never guessed (honesty rule).
UNIT_TL_MULTIPLIER: dict[str, Decimal] = {
    "tl": Decimal(1),
    "bin tl": Decimal(1_000),
    "milyon tl": Decimal(1_000_000),
}


def unit_tl_multiplier(unit: str | None) -> Decimal | None:
    """TL multiplier for a statement ``unit`` string; ``None`` when unknown.

    Matching is whitespace/case-insensitive over the closed vocabulary above
    ("bin TL" == "Bin TL"); it never falls back to a default scale.
    """
    if not unit:
        return None
    key = " ".join(str(unit).split()).casefold()
    return UNIT_TL_MULTIPLIER.get(key)


# tolerated alias keys (defensive: the reader may pick slightly different names)
_CAPTION_ALIASES: dict[str, str] = {
    "finansal_yatirimlar_toplam": "finansal_yatirimlar",
    "yatirim_faaliyetlerinden_gelirler": "yatirim_faaliyet_gelirleri",
    "esas_faaliyetlerden_diger_gelirler": "esas_faaliyet_diger_gelirler",
    "ozkaynak_yontemi_kar_zarar_payi": "ozkaynak_yontemi_kar_zarar",
    "ozkaynak_yontemiyle_degerlenen_yatirimlarin_kar_zarar_paylari":
        "ozkaynak_yontemi_kar_zarar",
    "uzun_vadeli_borclanmalarin_kisa_vadeli_kisimlari": "uv_borclanmalarin_kv_kisimlari",
    "finans_sektoru_faaliyetleri_hasilati": "finans_sektoru_hasilati",
    "finans_sektoru_faaliyetlerinden_alacaklar": "finans_sektoru_alacaklar",
    "finans_sektoru_faaliyetlerinden_borclar": "finans_sektoru_borclar",
    "istirakler_is_ortakliklari_bagli_ortakliklar": "istirak_yatirimlari",
}


def _num(x: Any, ctx: str, *, allow_negative: bool = False) -> Decimal:
    """Read a finite amount; signed profit/loss captions opt in explicitly."""
    if isinstance(x, dict):
        if "value" not in x:
            raise StatementError(f"{ctx}: object form must carry 'value'")
        x = x["value"]
    if isinstance(x, bool) or not isinstance(x, (int, float, str, Decimal)):
        raise StatementError(f"{ctx}: not numeric: {x!r}")
    try:
        value = Decimal(str(x))
    except Exception as exc:  # noqa: BLE001
        raise StatementError(f"{ctx}: not numeric: {x!r}") from exc
    if not value.is_finite():
        raise StatementError(f"{ctx}: amount must be finite, got {x!r}")
    if value < 0 and not allow_negative:
        raise StatementError(f"{ctx}: negative amount {value} — ölçüm REFUSED")
    # Decimal construction is exact even when subsequent engine arithmetic
    # would round or underflow. Refuse values the active arithmetic context
    # cannot retain exactly; do not silently lower a positive amount to zero.
    _exact_sum((value,), ctx)
    return value


def _exact_sum(values: Iterable[Decimal], ctx: str) -> Decimal:
    """Keep the engine's Decimal context, but fail closed on loss or overflow."""
    try:
        with localcontext() as arithmetic:
            for signal in (Inexact, InvalidOperation, Overflow):
                arithmetic.traps[signal] = True
            return sum(values, Decimal(0))
    except DecimalException as exc:
        raise StatementError(f"{ctx}: amount arithmetic cannot be represented exactly") from exc


def _period_date(value: Any, ctx: str) -> date:
    """Validate the actual calendar date, including when a label is supplied."""
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise StatementError(f"{ctx}: period_end {value!r} is not ISO YYYY-MM-DD")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise StatementError(f"{ctx}: period_end {value!r} is not a valid calendar date") from exc


@dataclass(frozen=True)
class AdjustmentItem:
    label: str
    value: Decimal
    note: str = ""


@dataclass(frozen=True)
class Adjustment:
    """One declared/proven adjustment block (KAFİF B/D/G/J)."""

    code: str                      # B | D | G | J
    total: Decimal
    basis: str                     # e.g. "dipnot", "beyan yok", free text
    items: tuple[AdjustmentItem, ...] = ()
    exhaustive: bool = False       # True only if the decomposition is complete

    def __post_init__(self) -> None:
        if self.code not in ADJUSTMENT_CODES:
            raise StatementError(f"adjustment code {self.code!r} not in {ADJUSTMENT_CODES}")
        if self.total < 0:
            raise StatementError(f"adjustment {self.code}: negative total {self.total}")
        if self.items:
            s = _exact_sum((i.value for i in self.items), f"adjustment {self.code}")
            if s != self.total:
                raise StatementError(
                    f"adjustment {self.code}: items sum {s} != total {self.total} "
                    "— the arithmetic must reproduce exactly"
                )


@dataclass(frozen=True)
class Breakdowns:
    """Optional dipnot-level detail enabling exact BMD/AAOIFI numerators."""

    vadeli_mevduat: Decimal | None = None
    vadesiz_mevduat: Decimal | None = None
    diger_nakit: Decimal | None = None
    faiz_gelir_tahakkuku: Decimal | None = None
    banka_kredileri: Decimal | None = None
    tahvil_ihraclari: Decimal | None = None
    kiralama_borclari: Decimal | None = None
    faizli_menkul_kiymetler: Decimal | None = None

    @property
    def has_nakit(self) -> bool:
        return self.vadeli_mevduat is not None and self.faiz_gelir_tahakkuku is not None

    @property
    def has_borclanma(self) -> bool:
        return self.banka_kredileri is not None and self.tahvil_ihraclari is not None


@dataclass(frozen=True)
class MarketCap:
    """Source-noted market value input for mcap-denominated regimes."""

    value: Decimal
    unit: str
    basis_note: str                # price date, share count basis
    source: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.value.is_finite() or self.value <= 0:
            raise MarketCapError(f"market cap must be positive, got {self.value}")
        if not self.basis_note.strip():
            raise MarketCapError("market cap requires a basis_note (source-noted input)")


@dataclass(frozen=True)
class ParsedStatement:
    ticker: str
    name: str
    period_end: str                       # ISO date
    unit: str
    captions: dict[str, Decimal]
    adjustments: dict[str, Adjustment]    # by code; ABSENT code = unknown -> 0 + bounded
    breakdowns: Breakdowns = Breakdowns()
    period_label: str = ""
    sources: tuple[dict[str, Any], ...] = ()
    consolidated: bool | None = None
    audit: str = ""
    note: str = ""
    # True when the parser saw CONFLICTING unit declarations across statement
    # pages (e.g. bilanço "milyon", gelir "bin" — an issuer-side header typo).
    # The doc-level ``unit`` is then a best-effort label, not a fact: ratios stay
    # valid, TL amounts do not (see :attr:`tl_multiplier`).
    unit_conflict: bool = False
    liability_evidence: dict[str, Any] = field(default_factory=dict)
    # What the statement reader proved about its own read (engine/okuma.py).
    # ``parser_version`` is "" for a hand-built statement (not a reader's
    # output), "?" when an IR read carries no version. ``balance_identity``:
    # the read found TOPLAM KAYNAKLAR and it equals TOPLAM VARLIKLAR (None for
    # a hand-built statement). ``liability_subtotals``: the read found both
    # KV/UV liability subtotals (None for a hand-built statement).
    parser_version: str = ""
    balance_identity: bool | None = None
    liability_subtotals: bool | None = None
    # Lease sub-rows the reader found inside a retained borrowing caption
    # (the parser's ``covered_financial_liabilities`` with a lease wording; PETKM
    # 30.06.2026 p5 «- Kiralama İşlemlerinden Borçlar» under «Kısa Vadeli
    # Borçlanmalar»). Each: parent parser code, the engine caption, caption text,
    # value, page, row index and ``confirmed`` (the value equals the current-period
    # cell of its printed row). Method version 3 deducts the confirmed ones.
    covered_leases: tuple[dict[str, Any], ...] = ()
    # The debt rows the read placed in each liability section and the section
    # subtotals it found (engine/okuma.py: a subtotal smaller than the debt rows
    # of its own section is not the printed total, PETKM 30.06.2026 p5).
    section_debt: dict[str, Decimal] = field(default_factory=dict)
    section_subtotals: dict[str, Decimal] = field(default_factory=dict)
    # The finance and investment lines the reader found printed net (AMB-12:
    # «… (net)», «Gelirler ve Giderler», «Gelirleri / (Giderleri)») or printed as
    # an expense line only, whose gross income the face does not prove (parser
    # >= 0.4.21.6.6, ``net_income_evidence`` / ``expense_income_evidence``).
    # Each: the engine caption, the parser code, presentation, page, caption
    # text, the current-period net amount (or None) and the note reference. The
    # engine counts a gross income only through the note of such a line
    # (engine/dipnot.py ``net_presentation_gross``); the line itself is never income.
    net_income_lines: tuple[dict[str, Any], ...] = ()
    # The note number the balance sheet prints beside what the group's own bank or finance companies owe (KCHOL Not 14, SAHOL Not 20): the page names it
    finans_borclari_dipnot: str | None = None
    # Amounts the statement itself names as interest, or as debt to a financing
    # institution, outside the lines the KAFİF form lists (ir/talimat.py
    # ``EK_KURALLAR``; rulesets/tkbb_current.yaml ``form_disi_kalemler``): undecided, they
    # enter the upper numerator of their screen and nothing else. Set from the
    # notes evidence (engine/dipnot.py ``DipnotEvidence.statement``).
    ek_suphe: tuple[dict[str, Any], ...] = ()
    # Loans the company's own form declares as participation-bank loans, where
    # the note prices the loans with interest and the result turns on them
    # (ir/talimat.py ``BeyanDusumu``): out of the proven lower bound of the debt
    # screen, still in the upper one.
    beyan_dusumu: dict[str, Any] | None = None
    # amounts inside loans the note prices together that the note itself calls interest-free, murabaha or a participation
    # bank's, or for which it prints no rate (ir/talimat.py ``AltDusum``): out of the proven lower bound, still in the upper one
    alt_dusumler: tuple[dict[str, Any], ...] = ()
    # participation-bank loans the company declares in its newest form (table J, row 2), in the statement's own unit: they come
    # off the proven loans of every company (decision of 24.12.2026; engine/beyan_siniri.py ``beyanli``)
    beyan_j2: dict[str, Any] | None = None
    beyan_j3: dict[str, Any] | None = None            # row J-3 of the same form: the company's own lease certificates
    # a loan rate the note prints without proving a row by it (ir/talimat.py ``OranNotu``): said, never measured
    oran_notu: dict[str, Any] | None = None
    # interest on trade the statement ties to no debt (ir/talimat.py ``TicariFaiz``): said, never measured
    ticari_faiz: dict[str, Any] | None = None
    # the income lines as the statement prints them, by engine caption: a line whose own name is net («Yatırım Faaliyetlerinden
    # Gelirler/Giderler», TCKRC, ARENA p5) is said to be net although no note of it was read
    gelir_adlari: dict[str, str] = field(default_factory=dict)
    # what the section check found in the company's own balance sheet (ir/bolumler.py «notlar»): said, never measured
    bolum_notlari: tuple[dict[str, Any], ...] = ()
    # the statement lines a written reading instruction read (ir/talimat.py):
    # {"kalemler": [codes], "sayfalar": [pages], "goz_ile": bool}; empty: none
    okuma_talimati: dict[str, Any] = field(default_factory=dict)

    def ek_suphe_toplami(self, ekran: str) -> Decimal:
        return _exact_sum((Decimal(str(x["value"])) for x in self.ek_suphe if x.get("ekran") == ekran and not x.get("sayilmaz")),
                          f"{self.ticker} ek şüphe {ekran}")

    def donem_ici_toplami(self) -> Decimal:
        """The third quarter's negative income put back (ir/talimat.py
        ``donem_ici_netlesme``): it also belongs to the total income."""
        return _exact_sum((Decimal(str(x["value"])) for x in self.ek_suphe if x.get("kural") == "donem_ici_netlesme"),
                          f"{self.ticker} dönem içi netleşme")

    def __post_init__(self) -> None:
        _validate_liability_evidence(self)
        _validate_covered_leases(self)

    def caption(self, key: str) -> Decimal:
        if key in EXTRA_LIABILITY_CAPTIONS:
            # Legacy required captions retain their original aggregate meaning.
            # No extension contribution is not a claim of absent underlying debt.
            return self.captions.get(key, Decimal(0))
        return self.captions[key]

    @property
    def has_liability_additions(self) -> bool:
        return any(self.caption(k) > 0 for k in EXTRA_LIABILITY_CAPTIONS)

    @property
    def label(self) -> str:
        return self.period_label or derive_period_label(self.period_end)

    @property
    def kaynak_turu(self) -> str:
        """The record's source kind: the most cautious of its sources'
        (``kap`` > ``bilinmiyor`` > ``ir``; ``bilinmiyor`` without a source)."""
        return kaynak.en_temkinli(s.get("kaynak_turu") for s in self.sources)

    @property
    def tl_multiplier(self) -> Decimal | None:
        """Scale to full Turkish lira, or ``None`` when the unit is unknown or
        conflicting — callers export null amounts in that case, never a guess."""
        if self.unit_conflict:
            return None
        return unit_tl_multiplier(self.unit)


def derive_period_label(period_end: str) -> str:
    """'2024-06-30' -> '2024/6A'; 12-31 -> 'Yıllık' (KAP's own display style)."""
    parsed = _period_date(period_end, "period label")
    year, month = period_end[:4], parsed.month
    if month == 12:
        return f"{year}/Yıllık"
    quarters = {3: "3A", 6: "6A", 9: "9A"}
    if month in quarters:
        return f"{year}/{quarters[month]}"
    return f"{year}/{month:02d}"


def special_year_label(parser_period: str, span: dict[str, Any] | None) -> str:
    """The label of an interim statement of a fiscal year that does not start on 1 January: the months it covers,
    «2026/04-09» for 1 April to 30 September 2026 (24.12.2026; the page writes the span out). Until then the label
    named the last month only («2026/09»), and a reader took ARENA's and BORSK's six months for nine. Without a start
    date read from the statement, or across a year end, the last month stays the label: no span is guessed."""
    span = span or {}
    bas, bit = str(span.get("start") or ""), str(span.get("end") or "")
    if re.fullmatch(r"\d{4}-\d{2}-01", bas) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", bit) and bas[:4] == bit[:4] == parser_period[:4] \
            and "01" < bas[5:7] <= bit[5:7] == parser_period[5:7]:
        return f"{bas[:4]}/{bas[5:7]}-{bit[5:7]}"
    return parser_period


# companies whose fiscal year does not start on 1 January and whose column heading prints the last day only, so the reader
# finds no start: ticker -> the first month of the year, as the statement itself writes it (24.12.2026)
SPECIAL_YEAR_START = {
    "MAVI": 2,     # KAP 1709499, 31.10.2026, p6: «1 Şubat - 31 Ekim 2026»; year end 31 January
    "FENER": 6,    # KAP 1679718, 31.08.2026, p5: «1 Haziran 2026 - 31 Ağustos 2026»; year end 31 May
}


def special_year_of(ticker: str, period_end: str) -> str | None:
    """«2026/02-10» for MAVI's 31.10.2026; None for every company that is not in the table and across a year end"""
    bas, m = SPECIAL_YEAR_START.get(ticker.upper()), re.fullmatch(r"(\d{4})-(\d{2})-\d{2}", period_end)
    return f"{m.group(1)}/{bas:02d}-{m.group(2)}" if bas and m and bas <= int(m.group(2)) else None


def _canon_key(key: str) -> str:
    return _CAPTION_ALIASES.get(key, key)


# --------------------------------------------------------------------------- #
# adapter for the IR-parser output shape (saglama_engine.ir.parse)
# --------------------------------------------------------------------------- #
# The PDF reader emits {line_items: {code: {value, page, ...}},
# statement_date, parse_confidence, ...}. Its codes split some captions into
# dönen/duran and KV/UV rows; the engine sums them. Mapping engine-key -> parser
# codes:
_IR_PARSER_MAP: dict[str, tuple[str, ...]] = {
    "nakit_ve_nakit_benzerleri": ("nakit_ve_nakit_benzerleri",),
    "finansal_yatirimlar": ("finansal_yatirimlar_donen", "finansal_yatirimlar_duran"),
    "turev_araclar_varlik": ("turev_araclar_varlik_donen", "turev_araclar_varlik_duran"),
    "finans_sektoru_alacaklar": ("finans_sektoru_alacaklar",),
    "ozkaynak_yontemi_yatirimlar": ("ozkaynak_yontemi_yatirimlar",),
    "istirak_yatirimlari": ("istirakler_yatirimlar",),
    "toplam_varliklar": ("toplam_varliklar",),
    "kisa_vadeli_borclanmalar": ("kv_borclanmalar",),
    "uv_borclanmalarin_kv_kisimlari": ("uv_borclanmalarin_kv_kisimlari",),
    "uzun_vadeli_borclanmalar": ("uv_borclanmalar",),
    "turev_araclar_yukumluluk": ("turev_araclar_yukumluluk_kv", "turev_araclar_yukumluluk_uv"),
    "finans_sektoru_borclar": ("finans_sektoru_borclar",),
    "diger_borclar": ("diger_borclar_kv", "diger_borclar_uv"),
    "hasilat": ("hasilat",),
    "finans_sektoru_hasilati": ("finans_sektoru_hasilati",),
    "esas_faaliyet_diger_gelirler": ("esas_faaliyetlerden_diger_gelirler",),
    "yatirim_faaliyet_gelirleri": ("yatirim_faaliyetlerinden_gelirler",),
    "finansman_gelirleri": ("finansman_gelirleri",),
    "ozkaynak_yontemi_kar_zarar": ("ozkaynak_yontemi_kz_paylari",),
    **{key: (f"{key}_kv", f"{key}_uv") for key in EXTRA_LIABILITY_CAPTIONS},
}
# Borrowing rows the parser (>= 0.4.18) reads at the top level of a liability
# section without a «Kısa/Uzun Vadeli Borçlanmalar» heading (bank loans, issued
# debt, other borrowings; EKSUN/LKMNH 30.06.2026 p5). One parser code per
# wording, each proven a section sibling; the engine sums them into the
# borrowing caption the heading would have carried. Kept apart from
# _IR_PARSER_MAP: the split KV/UV presence rule and the note readers keep
# their meaning (ir.parse.BORROWING_COMPONENT_BASE is the parser side).
_IR_PARSER_COMPONENTS: dict[str, tuple[str, ...]] = {
    "kisa_vadeli_borclanmalar": ("kv_banka_kredileri", "kv_ihrac_edilmis_borclanma_araclari",
                                 "kv_diger_borclanmalar", "kv_finansal_borclar"),
    "uv_borclanmalarin_kv_kisimlari": ("uv_banka_kredilerinin_kv_kisimlari",),
    "uzun_vadeli_borclanmalar": ("uv_banka_kredileri", "uv_ihrac_edilmis_borclanma_araclari",
                                 "uv_diger_borclanmalar", "uv_finansal_borclar"),
}


def _parser_codes(key: str) -> tuple[str, ...]:
    """Every parser code the engine caption ``key`` sums (components included)."""
    return _IR_PARSER_MAP[key] + _IR_PARSER_COMPONENTS.get(key, ())


def looks_like_ir_parser_output(data: dict[str, Any]) -> bool:
    return "line_items" in data and "captions" not in data


# liability-side scan evidence the IR parser (>= v0.2) records: the KV/UV
# section subtotals. Their readable amounts prove the liabilities pages were read —
# the precondition for treating ABSENT 6I captions as factual zeros.
_LIAB_EVIDENCE_CODES = ("toplam_kv_yukumlulukler", "toplam_uv_yukumlulukler")


def _caption_key(text: str) -> str:
    """A caption's comparison form: the parser joins a wrapped caption's lines
    with an ellipsis («uzun vadeli finansal borclanmalarin … kısa vadeli
    kısımları», ATAKP 30.06.2026 p5); the words alone name the row."""
    from saglama_engine.ir import parse as ir_parser
    key = ir_parser._unglue_words(ir_parser.norm(str(text).replace("\u2026", " ").replace("...", " ")))
    # a note reference the caption itself carries («Ticari Borçlar Not.10»,
    # YEOTK 30.06.2026 p5) names no row
    return ir_parser.strip_not_ref(key)[0]


def is_lease_caption(text: str, *, legacy: bool = False) -> bool:
    """A balance-sheet caption that names a lease liability and nothing else:
    the reader's own lease families (``ir.parse._extra_liability_category``:
    «Kiralama İşlemlerinden Borçlar», «… Kaynaklanan Yükümlülükler»,
    «Finansal Kiralama …», «Kullanım hakkı yükümlülükleri») or a caption that
    opens with the lease word and names a debt (EFOR and EGEPO 30.06.2026 print
    «Kiralama İşlemlerimden Kaynaklanan Yükümlülükler»)."""
    from saglama_engine.ir import parse as ir_parser

    caption = ir_parser.norm(str(text).replace("…", " ").replace("...", " "))
    if ir_parser._extra_liability_category(caption) in ("kiralama_borclari", "finansal_kiralama_borclari"):
        return True
    clean = ir_parser._financial_liability_caption(caption).strip()
    if legacy:
        # the published rule before the 04.11.2026 fix round, kept for a screen
        # on hold (engine/bekletme.py): no prefix, plural wordings only
        return (clean.startswith(("kiralama ", "finansal kiralama ", "operasyonel kiralama "))
                and any(w in clean for w in ("borclar", "borclanmalar", "yukumlulukler", "yukumlukler")))
    # a sub-row names its counterparty and its maturity before the lease word
    # (red team 4.11.2026, class U02: TKNSA 30.06.2026 p5 «-İlişkili Olmayan
    # Taraflara Uzun Vadeli Kiralama Yükümlülükleri», PETKM p5 «- İlişkili
    # Taraflara Kiralama Borçları»); the lease word still opens what remains
    clean = _COUNTERPARTY_PREFIX.sub("", clean)
    clean = _MATURITY_PREFIX.sub("", clean)
    # the singular is the same liability (EMPAE 31.03.2026 p4 «- Kiralama
    # Yükümlülüğü», BAKAB 30.06.2026 p5 «Kiralama İşlemlerinden Kaynaklanan Yükümlülük»)
    return (clean.startswith(("kiralama ", "finansal kiralama ", "operasyonel kiralama "))
            and any(w in clean for w in ("borclar", "borclanmalar", "borcu", "yukumluluk", "yukumlulug",
                                         "yukumluk")))


_COUNTERPARTY_PREFIX = re.compile(r"^iliskili (?:olmayan )?taraf(?:lar)?(?:a|dan|la|tan)?\s+")
_MATURITY_PREFIX = re.compile(r"^(?:kisa|uzun) vadeli\s+")


# a note reference printed before the amounts («8», «14», «5.1», «7 b»)
_NOTE_REF_CELL = re.compile(r"^\d{1,2}(?:[.,]\d{1,2})?(?:\s?[a-zA-Z])?$")
_AMOUNT_CELL = re.compile(r"^\d{1,3}(?:\.\d{3})*$")
_NIL_CELLS = frozenset({"-", "--", "—", "–", "−", "0"})


def _cell_amount(cell: str) -> Decimal | None:
    s = str(cell).strip()
    if s in _NIL_CELLS:
        return Decimal(0)
    return Decimal(s.replace(".", "")) if _AMOUNT_CELL.fullmatch(s) else None


def current_cell_confirms(value: Any, raw_values: Any, column: Any) -> bool:
    """The row's value is the amount printed in the current-period column of its
    own row: the raw cells (after a leading note reference) number exactly the
    page's amount columns, and the cell at the proven current index reads as
    the value. Pages without a column proof (older reads) are taken as two
    columns, current first."""
    if not isinstance(raw_values, list) or not raw_values:
        return False
    cells = [str(c).strip() for c in raw_values]
    columns, index = 2, 0
    if isinstance(column, dict):
        if isinstance(column.get("columns"), int) and not isinstance(column.get("columns"), bool):
            columns = column["columns"]
        if isinstance(column.get("index"), int) and not isinstance(column.get("index"), bool):
            index = column["index"]
    if len(cells) == columns + 1 and _NOTE_REF_CELL.fullmatch(cells[0]):
        cells = cells[1:]
    if len(cells) != columns or not 0 <= index < columns:
        return False
    amount = _cell_amount(cells[index])
    try:
        return amount is not None and amount == Decimal(str(value))
    except InvalidOperation:
        return False


def _validate_covered_leases(stmt: ParsedStatement) -> None:
    """Each lease sub-row names a borrowing caption, is a lease wording, has a
    finite non-negative amount, and the sub-rows of one caption fit inside it."""
    ctx = f"{stmt.ticker} covered lease"
    per_parent: dict[str, Decimal] = {}
    parent_values: dict[str, Decimal] = {}
    seen: set[tuple[Any, ...]] = set()
    for row in stmt.covered_leases:
        if not isinstance(row, dict):
            raise StatementError(f"{ctx}: each row must be a mapping")
        caption = row.get("caption")
        parent = str(row.get("parent_code") or "")
        if caption not in LEASE_PARENT_CAPTIONS or parent not in _parser_codes(caption):
            raise StatementError(f"{ctx}: {parent!r} is not a parser code of a borrowing caption "
                                 "or of a separate financial-liability line")
        if not is_lease_caption(str(row.get("caption_text") or "")):
            raise StatementError(f"{ctx}: {row.get('caption_text')!r} is not a lease wording")
        value = _num(row.get("value"), f"{ctx} {row.get('caption_text')!r}")
        parent_value = _num(row.get("parent_value"), f"{ctx} parent {parent}")
        if parent_values.setdefault(parent, parent_value) != parent_value:
            raise StatementError(f"{ctx}: {parent} carries two amounts")
        key = (row.get("page"), row.get("row_index"), parent)
        if key in seen:
            raise StatementError(f"{ctx}: row {key} listed twice")
        seen.add(key)
        if not isinstance(row.get("confirmed"), bool):
            raise StatementError(f"{ctx}: 'confirmed' must be a boolean")
        per_parent[parent] = per_parent.get(parent, Decimal(0)) + value
    for parent, total in per_parent.items():
        if total > parent_values[parent]:
            raise StatementError(f"{ctx}: lease sub-rows ({total}) exceed their caption {parent} ({parent_values[parent]})")


def _validate_instructed_line(code: str, item: dict[str, Any], items: dict[str, Any], ctx: str) -> None:
    """A separate liability line a written reading instruction read at its printed
    place (ir/talimat.py: the page, the line and the current-period column were
    checked there, the amount equals the adjudicated one). Here: the line's own
    wording must be the category it is counted under, and it may not repeat a
    line the parser already kept."""
    from ..ir import parse as ir_parser

    caption, section = str(item.get("caption_text") or ""), code.rsplit("_", 1)[1]
    if not caption.strip() or type(item.get("page")) is not int or item.get("section") != section \
            or not isinstance(item.get("raw_values"), list) or not item["raw_values"]:
        raise StatementError(f"{ctx}: {code} read by instruction without its printed line")
    lease = code.startswith(("ek_kiralama_borclari_", "ek_finansal_kiralama_borclari_"))
    other = code.startswith("ek_diger_finansal_yukumlulukler_")
    if code.startswith("ek_") and not (lease and "kirala" in _caption_key(caption)) and \
            not (other and "finansal yukumluluk" in _caption_key(caption)) and \
            ir_parser._extra_liability_category(_caption_key(caption)) != code.removeprefix("ek_").rsplit("_", 1)[0]:
        raise StatementError(f"{ctx}: {caption!r} is not a line of the kind {code}")
    for kept, row in items.items():
        if kept != code and isinstance(row, dict) and row.get("page") == item["page"] \
                and row.get("raw_values") == item["raw_values"] \
                and _caption_key(str(row.get("caption_text") or "")) == _caption_key(caption):
            raise StatementError(f"{ctx}: {code} repeats the line kept as {kept}")


def _validate_liability_evidence(stmt: ParsedStatement) -> None:
    """Validate the additive parser contract at the canonical boundary too.

    Positive extension amounts require exact section reconciliation, unique
    physical rows and unchanged base caption amounts. No bare canonical input
    may override them. Evidence is retained in full for independent handchecks.
    """
    ctx = f"{stmt.ticker} liability extension"
    extras = {k: _num(stmt.captions.get(k, 0), f"{ctx} {k}")
              for k in EXTRA_LIABILITY_CAPTIONS}
    evidence = stmt.liability_evidence
    if not isinstance(evidence, dict):
        raise StatementError(f"{ctx}: liability_evidence must be a mapping")
    if not any(extras.values()) and not evidence:
        return
    from ..ir import parse as ir_parser

    if stmt.unit_conflict or stmt.tl_multiplier is None:
        raise StatementError(f"{ctx}: readable, unambiguous statement unit required")
    items = evidence.get("line_items")
    if not isinstance(items, dict):
        raise StatementError(f"{ctx}: positive extras require source-backed line_items evidence")
    source_hashes = set()
    for source in stmt.sources:
        digest = source.get("sha256")
        fetched_at = source.get("fetched_at")
        file_path = source.get("file") or source.get("path") or source.get("local_path")
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest) \
                or not isinstance(fetched_at, str) or not isinstance(file_path, str) \
                or not file_path.strip():
            continue
        try:
            fetched = datetime.fromisoformat(fetched_at)
        except ValueError:
            continue
        if fetched.tzinfo is not None and fetched.utcoffset() is not None:
            source_hashes.add(digest)
    if not source_hashes:
        raise StatementError(f"{ctx}: document path, SHA-256 and timezone-aware fetched_at required")
    _period_date(stmt.period_end, ctx)
    for code in _LIAB_EVIDENCE_CODES:
        if code not in items:
            if any(extras.values()):
                raise StatementError(f"{ctx}: both liability anchors required")
            continue              # a borrowing row is checked against its own section's anchor
        _num(items[code], f"{ctx} anchor {code}")

    # Reproduce all original six captions from the retained parser rows. This
    # prevents a canonical caller from folding an extra into a parent and also
    # submitting the same amount as an extension.
    for key in BASE_BORC_SUSPECTS + EXTRA_LIABILITY_CAPTIONS:
        total = _exact_sum((_num(items[c], f"{ctx} {c}") for c in _parser_codes(key)
                            if c in items), f"{ctx} {key}")
        if total != stmt.caption(key):
            raise StatementError(f"{ctx}: evidence sum differs from caption {key}")
    gross = _exact_sum((stmt.caption(k) for k in BORC_SUSPECTS), ctx)
    known_bank_bond = _exact_sum((v for v in (stmt.breakdowns.banka_kredileri,
                                             stmt.breakdowns.tahvil_ihraclari)
                                 if v is not None), ctx)
    if known_bank_bond > gross:
        raise StatementError(f"{ctx}: known bank/bond debt exceeds reconciled gross bound")

    seen_ids: set[str] = set()
    reconciliations: dict[str, Any] = {}
    # every row a section proof retains: the standalone additions (ek_*) and,
    # since parser 0.4.18, the top-level borrowing rows printed without a
    # borrowing heading. Each is checked against its own proof, so a forged
    # amount or a deleted proof is refused whether or not an addition exists
    # (parser review 17.10.2026, F3).
    proven: list[tuple[str, str, str, dict[str, Any]]] = []
    for key in EXTRA_LIABILITY_CAPTIONS:
        for code in _IR_PARSER_MAP[key]:
            proven.append((code, "liability_component", code.rsplit("_", 1)[1], {
                "schema_version": "1", "category": key.removeprefix("ek_"),
                "treatment": "standalone_addition",
                "classification_basis": "conservative_gross_unadjusted",
                "overlap_basis": "same_level_siblings_reconcile_section_total",
                "statement_date": stmt.period_end, "unit": stmt.unit,
            }))
    for component_section, code, _pattern in ir_parser._BORROWING_COMPONENTS:
        proven.append((code, "borrowing_component", component_section, {
            "schema_version": "1", "base_code": ir_parser.BORROWING_COMPONENT_BASE[code],
            "basis": "top_level_row_reconciles_section_total",
            "statement_date": stmt.period_end, "unit": stmt.unit,
        }))
    for code, proof_name, section, expected in proven:
        if code not in items or _num(items[code], f"{ctx} {code}") == 0:
            continue
        item = items[code]
        if not isinstance(item, dict):
            raise StatementError(f"{ctx}: {code} must carry a source row")
        if item.get("talimat") is True:
            _validate_instructed_line(code, item, items, ctx)
            continue
        proof = item.get(proof_name)
        if not isinstance(proof, dict):
            raise StatementError(f"{ctx}: {code} missing {proof_name} proof")
        if any(proof.get(k) != v for k, v in expected.items()):
            raise StatementError(f"{ctx}: {code} inconsistent classification/period/unit proof")
        if proof.get("source_sha256") not in source_hashes:
            raise StatementError(f"{ctx}: {code} source SHA mismatch")
        component_id = proof.get("component_id")
        match = re.fullmatch(r"p([1-9][0-9]*):(kv|uv):r([1-9][0-9]*)",
                             component_id if isinstance(component_id, str) else "")
        if match is None or item.get("page") != int(match[1]) or item.get("section") != section \
                or match[2] != section or isinstance(item.get("page"), bool):
            raise StatementError(f"{ctx}: {code} inconsistent physical row identity")
        if component_id in seen_ids:
            raise StatementError(f"{ctx}: duplicate liability component {component_id}")
        seen_ids.add(component_id)
        recon = proof.get("section_reconciliation")
        anchor_code = _LIAB_EVIDENCE_CODES[0 if section == "kv" else 1]
        if not isinstance(recon, dict) or recon.get("anchor_code") != anchor_code:
            raise StatementError(f"{ctx}: {code} missing matching section reconciliation")
        anchor_item = items.get(anchor_code)
        if not isinstance(anchor_item, dict) or anchor_item.get("page") != item["page"] \
                or anchor_item.get("section") != section:
            raise StatementError(f"{ctx}: anchor physical page/section mismatch")
        anchor = _num(items[anchor_code], f"{ctx} anchor {anchor_code}")
        if _num(recon.get("anchor_value"), ctx) != anchor:
            raise StatementError(f"{ctx}: {code} anchor value mismatch")
        rows = recon.get("sibling_rows")
        if not isinstance(rows, list) or not rows:
            raise StatementError(f"{ctx}: {code} readable sibling rows required")
        row_ids: set[int] = set()
        retained_codes: set[str] = set()
        amounts: list[Decimal] = []
        indents: list[Decimal] = []
        matched_row = None
        if item.get("currency") not in (None, "TL (dual-currency page, TL column)"):
            raise StatementError(f"{ctx}: unknown currency-column proof")
        current_index = recon.get("current_amount_index")
        if type(current_index) is not int or current_index < 0 \
                or (item.get("currency") is None and current_index != 0):
            raise StatementError(f"{ctx}: explicit current amount column required")
        for row in rows:
            if not isinstance(row, dict):
                raise StatementError(f"{ctx}: malformed sibling row")
            row_id = row.get("row_index")
            if type(row_id) is not int or row_id <= 0 or row_id in row_ids:
                raise StatementError(f"{ctx}: duplicate/invalid sibling row identity")
            row_ids.add(row_id)
            if not isinstance(row.get("caption_text"), str) or not row["caption_text"].strip() \
                    or not isinstance(row.get("raw_values"), list) or not row["raw_values"] \
                    or any(not isinstance(v, str) for v in row["raw_values"]):
                raise StatementError(f"{ctx}: unreadable sibling row evidence")
            if row.get("dipnot_ref") is not None and not isinstance(row["dipnot_ref"], str):
                raise StatementError(f"{ctx}: invalid sibling note reference")
            indents.append(_num(row.get("x0"), f"{ctx} sibling indent"))
            value = _num(row.get("value"), f"{ctx} sibling amount")
            children = row.get("children")
            if children is not None:
                # sub-rows recorded with their parent (0.4.17): every child
                # cell must decode to its value and the children must sum
                # exactly to the parent (a heading valued by them, or a
                # valued row whose sub-rows reproduce it)
                if not isinstance(children, list) or not children:
                    raise StatementError(f"{ctx}: heading without readable sub-rows")
                child_sum = Decimal(0)
                for child in children:
                    if not isinstance(child, dict) or not isinstance(child.get("raw_values"), list) \
                            or not child["raw_values"]:
                        raise StatementError(f"{ctx}: unreadable sibling sub-row evidence")
                    child_value = _num(child.get("value"), f"{ctx} sub-row amount")
                    if child.get("blank_current") is True:
                        # a blank current cell read as nil (USAK 30.06.2026
                        # p5): only the parent's exact sum below proves it
                        if child_value != 0:
                            raise StatementError(f"{ctx}: blank sub-row cell carries a value")
                        continue
                    cell = _cell_after_note(child["raw_values"], child.get("dipnot_ref"),
                                            str(child.get("caption_text", "")), current_index)
                    if cell is None or _num(cell, ctx) != child_value:
                        raise StatementError(f"{ctx}: sub-row cell differs from its value")
                    child_sum += child_value
                if child_sum != value:
                    raise StatementError(f"{ctx}: sub-rows do not sum to their heading")
                if not row["raw_values"] or " (alt kalemlerden: " in str(row.get("caption_text", "")):
                    amounts.append(value)
                    if row_id == int(match[3]):
                        matched_row = row
                    continue
            if row.get("blank_current") is True:
                # a printed line whose current cell is blank («Dönem karı
                # vergi yükümlülüğü [11]», USAK p5): nil only because the
                # section sum below reconciles exactly with it at zero
                if value != 0:
                    raise StatementError(f"{ctx}: blank sibling cell carries a value")
            else:
                cell = _cell_after_note(row["raw_values"], row.get("dipnot_ref"),
                                        str(row.get("caption_text", "")), current_index)
                if cell is None:
                    raise StatementError(f"{ctx}: note reference is not in source raw cells")
                if _num(cell, ctx) != value:
                    raise StatementError(f"{ctx}: raw current amount differs from sibling value")
            amounts.append(value)
            normalized_caption = _caption_key(row["caption_text"])
            spec = ir_parser._match_caption(normalized_caption, "bilanco", section, set())
            expected_code = spec.code if spec and spec.code in ir_parser._DEBT_ROW_CODES else None
            category = ir_parser._extra_liability_category(normalized_caption)
            if category is not None:
                expected_code = f"ek_{category}_{section}"
            if expected_code is None:
                # a top-level borrowing row without a borrowing heading
                # (parser 0.4.18, EKSUN p5 «Banka kredileri»)
                expected_code = ir_parser._borrowing_component_code(normalized_caption, section)
            if expected_code is None and ir_parser._is_financial_liability(normalized_caption):
                raise StatementError(f"{ctx}: unmapped financial sibling is not a nonsuspect row")
            if "retained_code" not in row or row["retained_code"] != expected_code:
                raise StatementError(f"{ctx}: sibling retained code does not match caption")
            if expected_code is not None:
                if expected_code in retained_codes:
                    raise StatementError(f"{ctx}: duplicate mapped debt sibling")
                retained_codes.add(expected_code)
                retained = items.get(expected_code)
                if retained is None and value == 0:
                    # Explicit source nil contributes zero without requiring
                    # an optional extra entry. Unknown/nonzero cannot use it.
                    continue
                if isinstance(retained, dict) and isinstance(retained.get("components"), list):
                    # a caption the statement repeats in KV and UV (finans
                    # sektörü faaliyetlerinden borçlar, SAHOL 30.06.2026 p6)
                    # is summed across the sections; the sibling is the
                    # section's own component
                    retained = next((part for part in retained["components"]
                                     if isinstance(part, dict) and part.get("section") == section), None)
                if not isinstance(retained, dict) or retained.get("page") != item["page"] \
                        or retained.get("section") != section \
                        or _caption_key(str(retained.get("caption_text", ""))) != normalized_caption \
                        or retained.get("raw_values") != row["raw_values"] \
                        or retained.get("dipnot_ref") != row.get("dipnot_ref") \
                        or _num(retained, ctx) != value:
                    raise StatementError(f"{ctx}: known debt sibling missing or differs from mapped row")
            if row_id == int(match[3]):
                matched_row = row
        # top-level rows share the section's base indentation; an outdented
        # row (AYEN 30.06.2026 p5 prints one base row 4.6 pt further left)
        # is still top level, an indented one is not
        rounded = [x.quantize(Decimal("0.1")) for x in indents]
        base = sorted(rounded, key=lambda x: (-rounded.count(x), x))[0]
        if recon.get("base_x0") is not None \
                and _num(recon.get("base_x0"), ctx).quantize(Decimal("0.1")) != base:
            raise StatementError(f"{ctx}: recorded base indentation differs from the siblings")
        for row, x in zip(rows, indents):
            if x > base + Decimal(2) and not ir_parser._is_top_level_caption(
                    _caption_key(str(row.get("caption_text", "")).split(" (alt kalemlerden: ")[0]), section):
                # only the format's own top-level captions may sit off the
                # base line (NTGAZ/GOLTS 30.06.2026 p5 print some of them
                # 2 to 7 pt to the right)
                raise StatementError(f"{ctx}: sibling indentation does not prove same-level rows")
        sibling_sum = _exact_sum(amounts, ctx)
        if sibling_sum != anchor or _num(recon.get("sum"), ctx) != sibling_sum \
                or _num(recon.get("difference"), ctx) != 0:
            raise StatementError(f"{ctx}: section siblings do not exactly reconcile")
        if matched_row is None or matched_row.get("retained_code") != code \
                or any(matched_row.get(k) != item.get(k)
                for k in ("caption_text", "raw_values", "dipnot_ref")) \
                or _num(matched_row["value"], ctx) != _num(item, ctx):
            raise StatementError(f"{ctx}: extra is not the matching reconciled sibling")
        if section in reconciliations and reconciliations[section] != recon:
            raise StatementError(f"{ctx}: inconsistent reconciliation for one section")
        reconciliations[section] = recon
        for base in BASE_BORC_SUSPECTS:
            for base_code in _parser_codes(base):
                if base_code == code:
                    continue          # a borrowing row is its own caption's component
                parent = items.get(base_code)
                parent_proof = ((parent.get("liability_component") or parent.get("borrowing_component"))
                                if isinstance(parent, dict) else None)
                if isinstance(parent, dict) and parent.get("page") == item["page"] \
                        and ((isinstance(parent_proof, dict)
                              and parent_proof.get("component_id") == component_id)
                             or (ir_parser.norm(str(parent.get("caption_text", "")))
                                 == ir_parser.norm(item["caption_text"])
                                 and all(parent.get(k) == item.get(k)
                                         for k in ("raw_values", "dipnot_ref")))):
                    raise StatementError(f"{ctx}: extra overlaps existing mapped parent")


_NIL_CELL = frozenset({"-", "–", "—", "−", "--"})


def _cell_after_note(raw_values: list[Any], ref: Any, caption_text: str, index: int) -> Any:
    """The amount cell at ``index`` once the recorded note reference is removed
    from the source cells (a multi-token «5 - 10» included); a reference the
    caption itself carries («Ticari Borçlar Not.10», YEOTK 30.06.2026 p5)
    strips nothing. None when the reference is nowhere or a cell is unreadable."""
    from ..ir import parse as ir_parser
    raw = [str(x) for x in raw_values]
    if ref is not None:
        key = str(ref).replace(" ", "")
        prefix = next((n for n in range(1, len(raw) + 1)
                       if "".join(raw[:n]).strip("[]").replace(" ", "") == key), None)
        if prefix is not None:
            raw = raw[prefix:]
        elif ir_parser.norm(str(ref)) not in ir_parser.norm(caption_text):
            return None
    decoded = [ir_parser.parse_amount(token) for token in raw]
    if any(v is None for v in decoded) or not 0 <= index < len(decoded):
        return None
    return decoded[index]


def _amount_at(raw: list[Any], index: int) -> Any:
    """The amount cell at ``index`` after an optional leading note reference."""
    from ..ir import parse as ir_parser
    _ref, amounts, warning = ir_parser.interpret_values([str(x) for x in raw])
    if warning or not 0 <= index < len(amounts):
        return None
    return amounts[index]


def _repair_note_number_amounts(
    items: dict[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    """Legacy parser outputs (< 0.4.15) could read a bare note number as the
    current-period amount when the cell itself held a double dash, e.g.
    ``["18", "--", "11.778.822"]`` published as value 18. The row is evidence
    that the caption exists and that its current amount is nil, so the factual
    value is 0. Repaired rows keep their raw cells; the caller notes the repair.
    Values that do not equal the leading bare integer are left untouched."""
    repaired: dict[str, Any] = dict(items)
    fixed: list[str] = []
    for code, item in items.items():
        if not isinstance(item, dict):
            continue
        raw = item.get("raw_values")
        value = item.get("value")
        if not (isinstance(raw, list) and len(raw) >= 2 and value not in (None, 0)):
            continue
        head, nxt = str(raw[0]), str(raw[1])
        if not (re.fullmatch(r"\d{1,2}", head) and nxt in _NIL_CELL):
            continue
        if item.get("dipnot_ref") not in (None, "", head):
            continue
        if isinstance(value, bool) or value != int(head):
            continue
        fixed_item = dict(item)
        fixed_item["value"] = 0
        if fixed_item.get("dipnot_ref") in (None, ""):
            fixed_item["dipnot_ref"] = head
        fixed_item["note_number_repaired"] = True
        repaired[code] = fixed_item
        fixed.append(code)
    return repaired, fixed


def _kaynak_turu(source: dict[str, Any], ticker: str, ctx: str, etiket_beyani: bool = False) -> str:
    """The source's kind against the active target book (ir/kaynak.py)."""
    try:
        return kaynak.kaynak_turu(source, ticker, etiket_beyani=etiket_beyani)
    except kaynak.KaynakHatasi as exc:
        raise StatementError(f"{ctx}: {exc}") from exc


def _bilanco_denk(varlik: Any, kaynak: Any) -> bool:
    """TOPLAM VARLIKLAR equals TOPLAM KAYNAKLAR as printed. The two may differ by one presentation unit, the
    statement's own rounding (BAKAB 30.09.2026 p3 and p5: 7.168.889.628 and ...627; TGSAS p3 and p4)."""
    a, b = ((x.get("value") if isinstance(x, dict) else None) for x in (varlik, kaynak))
    return a is not None and b is not None and abs(a - b) <= 1


def adapt_ir_parser_output(data: dict[str, Any], origin: str = "<dict>") -> dict[str, Any]:
    """IR-parser output -> the engine statement shape.

    The source's ``kaynak_turu`` and default label come from its provenance and
    the active target book (``ir/kaynak.py``; ``ir/targets.yaml`` unless a
    caller set another with ``kaynak.hedef_kitabi``).

    Only ``parse_confidence == "full"`` files are accepted: the parser asserts
    all anchor captions + period + (where present) the balance identity — under
    that completeness claim, a caption the parser did not find means the
    statement genuinely lacks the line, so an explicit 0 is factual, not a
    fabricated unknown. Partial/failed parses are refused with the parser's own
    reason; they are reported as failures, never zero-filled.

    Honesty guards:
    * any caption the parser saw WITHOUT amounts => REFUSE the statement — a
      decomposed header whose sub-rows could not be read is evidence-absence,
      and absence is never published as zero;
    * zero-filling the 6I borç captions additionally requires the liability-
      side scan evidence (KV/UV subtotals in ``line_items``); without it the
      statement is refused, whatever the confidence label says;
    * a true all-zero 6I WITH evidence is publishable and carries a factual
      note — not the DİKKAT alarm (that alarm marked the old zero-fill defect).
    """
    ticker = str(data.get("ticker", "?")).upper()
    ctx = f"ir-parser statement {origin} ({ticker})"
    conf = data.get("parse_confidence")
    if conf != "full":
        raise StatementError(
            f"{ctx}: parse_confidence={conf!r} "
            f"({data.get('confidence_basis', 'no basis')}) — only 'full' parses "
            "enter the engine; partial extractions are failures, not zeros"
        )
    # 24.12.2026 (an outside review): a statement without its largest loan line was measured as complete. The reader writes every
    # line of the balance sheet beside its totals (ir/bolumler.py); a statement whose lines do not give the totals, or whose
    # debt is not the debt of its own sections, is refused here again.
    # A reading without the check is stopped by the publication audit (engine/publication.py SECTION_CHECK_MISSING).
    if "bolumler" in data:
        from ..ir.bolumler import BolumHatasi, dogrula

        try:
            dogrula(data)
        except BolumHatasi as exc:
            raise StatementError(f"{ctx}: section check: {exc}") from exc
    warnings = data.get("warnings", [])
    if not isinstance(warnings, list) or any(not isinstance(w, str) for w in warnings):
        raise StatementError(f"{ctx}: 'warnings' must be a list of strings")
    no_amount_warns = [w for w in warnings if "WITHOUT amounts" in w]
    if no_amount_warns:
        raise StatementError(
            f"{ctx}: caption(s) present WITHOUT amounts — ölçüm REFUSED, "
            "absence is not zero: " + " | ".join(no_amount_warns)
        )
    period_end = data.get("statement_date")
    if not period_end:
        raise StatementError(f"{ctx}: statement_date missing")
    _period_date(period_end, ctx)
    items = data.get("line_items")
    if not isinstance(items, dict):
        raise StatementError(f"{ctx}: 'line_items' must be a mapping")
    captions: dict[str, Any] = {}
    items, note_as_amount = _repair_note_number_amounts(items)
    for eng_key in _IR_PARSER_MAP:
        vals = []
        for code in _parser_codes(eng_key):
            if code not in items:
                continue
            item = items[code]
            if not isinstance(item, dict) or item.get("value") is None:
                raise StatementError(f"{ctx}: null/missing value in line_items for {code}")
            # Validate each split row before summing: a negative row must not
            # cancel known debt/assets/income into a deceptively lower bound.
            vals.append(_num(item, f"{ctx} line_items {code}",
                             allow_negative=eng_key == "ozkaynak_yontemi_kar_zarar"))
        # absent under a FULL parse = the statement lacks the line -> explicit 0
        captions[eng_key] = _exact_sum(vals, f"{ctx} caption {eng_key}")

    liab_evidence = True
    for code in _LIAB_EVIDENCE_CODES:
        if code not in items:
            liab_evidence = False
            continue
        item = items[code]
        if not isinstance(item, dict) or item.get("value") is None:
            raise StatementError(
                f"{ctx}: liability-side scan evidence {code} has no amount "
                "— absence is not zero; ölçüm REFUSED"
            )
        _num(item, f"{ctx} liability-side scan evidence {code}")
    # A missing half of a split KV/UV caption is also an inferred zero.
    borc_absent = [k for k in BASE_BORC_SUSPECTS
                   if not all(c in items for c in _IR_PARSER_MAP[k])]
    if borc_absent and not liab_evidence:
        raise StatementError(
            f"{ctx}: 6I captions absent ({borc_absent}) WITHOUT liability-side "
            "scan evidence (KV/UV subtotals not in line_items — pre-v0.2 parse?) "
            "— absence is not zero; ölçüm REFUSED"
        )

    src = data.get("source")
    if src is None:
        src = {}
    if not isinstance(src, dict):
        raise StatementError(f"{ctx}: 'source' must be a mapping")
    # Keep fetched_at, published_at, file/path and legacy source fields exactly
    # as recorded. Neither the report period nor parsed_at proves publication.
    source = dict(src)
    # The label names where the document came from (ir/kaynak.py): a KAP copy
    # says «KAP bildirimi <no>», the company's own site «şirket IR sitesi», a
    # document the target book cannot tie to the company names no publisher.
    # Before 4 Nov 2026 every source got «şirket IR sitesi».
    turu = _kaynak_turu(source, ticker, ctx)
    source["kaynak_turu"] = turu
    source.setdefault("label", kaynak.kaynak_etiketi(
        ticker, period_end, turu, kaynak.kaynak_bildirimi(source) if turu == kaynak.KAP else None))
    source.setdefault("url", None)
    source.setdefault("sha256", None)
    if "date" not in source:
        source["date"] = period_end  # frozen legacy display field
        source.setdefault("date_basis", "statement_period")
    unit = data.get("unit") or ""
    note_bits = [f"ir-parser v{data.get('parser_version', '?')} 'full' dönüşümü"]
    if not unit:
        unit = "belirtilmemiş"
        note_bits.append("birim raporda tespit edilemedi (oranlar birimden bağımsız)")
    # An issuer-side conflict makes the retained document unit unreliable for
    # TL amounts. The warnings list has already passed strict schema checks.
    unit_conflict = any("conflicting unit" in w.casefold() for w in warnings)
    if warnings:
        note_bits.append("parser uyarıları: " + "; ".join(warnings))
    if note_as_amount:
        note_bits.append(
            "dipnot numarası tutar olarak okunmuş kalem(ler) sıfırlandı, cari dönem "
            "sütunu belgede boştur: " + ", ".join(note_as_amount)
        )
    if borc_absent and all(captions[k] == 0 for k in BORC_SUSPECTS):
        # reachable only WITH liability evidence (the guard above) — a factual
        # zero, stated as such; the page still deserves the hand-verify gate
        note_bits.append(
            "6I borç kalemleri raporda yok; KV/UV ara toplamları okundu "
            "(yükümlülük sayfası tarandı) — kanıtlı gerçek sıfır olarak "
            "yayımlanıyor, el doğrulaması yine de önerilir"
        )
    # the read's own reconciliation of the balance sheet (engine/okuma.py): the
    # reader checks TOPLAM VARLIKLAR against TOPLAM KAYNAKLAR only when it found
    # the latter; a missing or different total leaves the identity unproven
    total_assets = items.get("toplam_varliklar")
    total_sources = items.get("toplam_kaynaklar")
    balance_identity = _bilanco_denk(total_assets, total_sources)
    # lease sub-rows the reader found inside a retained borrowing caption: the
    # parser's covered rows with a lease wording (method version 3 deducts the
    # confirmed ones under 6J, Rehber 6.2)
    covered_leases: list[dict[str, Any]] = []
    seen_leases: set[tuple[Any, ...]] = set()
    # a borç screen on hold reads lease sub-rows with the published rule
    # (engine/bekletme.py): covered rows only, the published wording test
    lease_legacy = _bekletme.held(ticker, (src or {}).get("sha256") if isinstance(src, dict) else None,
                                  "borc", "kiralama_alt_satir")
    # the separate lines' lease sub-lines too (review wave 3, part 5); a held screen keeps
    # the published rule, the borrowing captions only
    for cap in BORROWING_CAPTIONS if lease_legacy else LEASE_PARENT_CAPTIONS:
        for code in _parser_codes(cap):
            parent = items.get(code)
            if not isinstance(parent, dict) or parent.get("value") is None:
                continue
            for row in _lease_candidate_rows(parent, legacy=lease_legacy):
                if not is_lease_caption(str(row.get("caption_text") or ""), legacy=lease_legacy):
                    continue
                key = (row.get("page"), row.get("row_index"), code)
                if key in seen_leases:
                    continue
                seen_leases.add(key)
                covered_leases.append({
                    "caption": cap, "parent_code": code, "parent_value": parent.get("value"),
                    "caption_text": str(row.get("caption_text") or "").strip(),
                    "value": row.get("value"), "page": row.get("page"), "row_index": row.get("row_index"),
                    "basis": str(row.get("basis") or "child_row"),
                    "confirmed": current_cell_confirms(row.get("value"), row.get("raw_values"),
                                                       parent.get("period_column")),
                })
    # the debt rows the read placed in each liability section, and the section
    # subtotals it found (engine/okuma.py checks one against the other)
    section_debt: dict[str, Decimal] = {}
    for code in {c for k in BORC_SUSPECTS for c in _parser_codes(k)}:
        item = items.get(code)
        if not isinstance(item, dict) or item.get("value") is None:
            continue
        section = item.get("section")
        if section not in ("kv", "uv"):
            section = ("kv" if code.endswith("_kv") or code.startswith("kv_") or "_kv_kisim" in code
                       else "uv" if code.endswith("_uv") or code.startswith("uv_") else None)
        if section is not None:
            section_debt[section] = section_debt.get(section, Decimal(0)) + _num(item, f"{ctx} {code}")
    section_subtotals = {section: _num(items[code], f"{ctx} {code}")
                         for section, code in (("kv", "toplam_kv_yukumlulukler"), ("uv", "toplam_uv_yukumlulukler"))
                         if isinstance(items.get(code), dict) and items[code].get("value") is not None}
    out = {
        "ticker": ticker,
        "name": str(data.get("name", "")),
        "period_end": period_end,
        "unit": unit,
        "captions": captions,
        # no adjustments from the statement parser: B/D/G/J default 0 -> bounded
        "adjustments": {},
        "sources": [source],
        "consolidated": data.get("konsolide"),
        "note": " · ".join(note_bits),
        "unit_conflict": unit_conflict,
        "parser_version": str(data.get("parser_version") or "?"),
        "balance_identity": bool(balance_identity),
        "liability_subtotals": liab_evidence,
        "covered_leases": covered_leases,
        "section_debt": {k: str(v) for k, v in section_debt.items()},
        "section_subtotals": {k: str(v) for k, v in section_subtotals.items()},
    }
    out["net_income_lines"] = _net_income_lines_from_ir(data, ctx)
    ref = ((data.get("line_items") or {}).get("finans_sektoru_borclar") or {}).get("dipnot_ref")
    if isinstance(ref, str) and ref.strip().isdigit():
        out["finans_borclari_dipnot"] = ref.strip()
    out["gelir_adlari"] = {k: " ".join(str(items[c].get("caption_text")).split()) for k in GELIR_SUSPECTS for c in _parser_codes(k)
                           if isinstance(items.get(c), dict) and items[c].get("caption_text")}
    out["bolum_notlari"] = list((data.get("bolumler") or {}).get("notlar") or [])
    mark = data.get("talimat")
    if isinstance(mark, dict) and mark.get("durum") == "uygulandi":
        codes = [c for c in mark.get("kalemler") or [] if isinstance(items.get(c), dict)]
        out["okuma_talimati"] = {"kalemler": codes, "goz_ile": bool(mark.get("goz_ile")),
                                 "sayfalar": sorted({items[c]["page"] for c in codes if items[c].get("page")})}
    component_rows = any(code in items and isinstance(items[code], dict)
                         and items[code].get("value") not in (None, 0)
                         for codes in _IR_PARSER_COMPONENTS.values() for code in codes)
    if any(captions[k] > 0 for k in EXTRA_LIABILITY_CAPTIONS) or component_rows:
        retained_codes = {*_LIAB_EVIDENCE_CODES,
                          *(c for k in BORC_SUSPECTS for c in _parser_codes(k))}
        out["liability_evidence"] = {"line_items": deepcopy(
            {k: v for k, v in items.items() if k in retained_codes})}
    # non-calendar fiscal years (BORSK family): the parser detected a span not
    # starting 1 Ocak and already switched its period to the MAVİ month-end
    # convention ("YYYY/MM") — carry it as period_label so the engine does not
    # relabel an annual Apr–Mar statement as "3A". The note travels too.
    if data.get("fiscal_note"):
        parser_period = str(data.get("period") or "")
        if re.fullmatch(r"\d{4}/\d{2}", parser_period):
            out["period_label"] = special_year_label(parser_period, data.get("period_span"))
        out["note"] = str(out["note"]) + " · " + str(data["fiscal_note"])
    tablodan = special_year_of(str(data.get("ticker") or ""), str(data.get("statement_date") or "")[:10])
    if tablodan and "-" not in str(out.get("period_label") or ""):
        out["period_label"] = tablodan
    return out


def _lease_candidate_rows(parent: dict[str, Any], *, legacy: bool = False) -> list[dict[str, Any]]:
    """The sub-rows of a retained borrowing caption (or of a separate line that
    is not a lease caption, :data:`LEASE_PARENT_CAPTIONS`) that may be lease rows:
    the parser's covered rows under a valued caption, and the leaves of an
    amount-less caption the parser valued by its sub-rows (``decomposition``:
    INGRM, FROTO, TTKOM, BOSSA 30.06.2026; red team 4.11.2026, class U02). A
    leaf sits on its caption's page; a read before parser 0.4.19.1 recorded
    no row number for it, so its place in the caption («d1», «d2» …) names it.
    The leaves sum exactly to the caption's value (the parser's own proof)."""
    rows = [r for r in parent.get("covered_financial_liabilities") or [] if isinstance(r, dict)]
    if legacy:
        return rows
    leaves = parent.get("decomposition") or []
    if not isinstance(leaves, list):
        return rows
    for n, leaf in enumerate(leaves, 1):
        if not isinstance(leaf, dict):
            continue
        rows.append({
            "caption_text": leaf.get("caption_text") or leaf.get("caption"),
            "value": leaf.get("value"), "raw_values": leaf.get("raw_values"),
            "page": leaf.get("page", parent.get("page")),
            "row_index": leaf.get("row_index") or f"d{n}",
            "basis": "decomposition_leaf",
        })
    return rows


def parse_statement(data: dict[str, Any], origin: str = "<dict>") -> ParsedStatement:
    """Validate + type a parsed statement. Missing captions are named, never 0'd.

    Accepts both the canonical engine shape and the IR-parser output shape
    (auto-adapted via :func:`adapt_ir_parser_output`).
    """
    # every source gets its kaynak_turu (ir/kaynak.py) below; a label saying
    # «şirket IR sitesi» on a document not on the company's own site is refused
    ir_shape = looks_like_ir_parser_output(data)
    if ir_shape:
        data = adapt_ir_parser_output(data, origin)
    ctx = f"statement {origin}"
    for req in ("ticker", "period_end", "unit", "captions"):
        if not data.get(req):
            raise StatementError(f"{ctx}: required field {req!r} missing/empty")
    _period_date(data["period_end"], ctx)

    captions_in = data["captions"]
    if not isinstance(captions_in, dict):
        raise StatementError(f"{ctx}: 'captions' must be a mapping")
    captions: dict[str, Decimal] = {}
    seen_captions: dict[str, Decimal | None] = {}
    for k, v in captions_in.items():
        ck = _canon_key(str(k))
        if ck in EXTRA_LIABILITY_CAPTIONS and v is None:
            raise StatementError(f"{ctx}: unknown extra liability {ck} is not zero")
        value = None if v is None else _num(
            v, f"{ctx} caption {ck!r}",
            allow_negative=ck == "ozkaynak_yontemi_kar_zarar" or
                ck not in REQUIRED_CAPTIONS + EXTRA_LIABILITY_CAPTIONS,
        )
        if ck in seen_captions and seen_captions[ck] != value:
            raise StatementError(
                f"{ctx}: conflicting canonical/alias values for caption {ck!r} "
                "— evidence cannot be chosen by insertion order"
            )
        seen_captions[ck] = value
        if value is not None:
            captions[ck] = value
        # explicit null = unknown -> counts as missing below, even via aliases
    missing = [k for k in REQUIRED_CAPTIONS if k not in captions]
    if missing:
        raise StatementError(
            f"{ctx}: missing captions {missing} — unknowns are not zeros; the "
            "parser must write an explicit 0 when the statement lacks the line "
            f"(dictionary: docs/KAP_ACCESS.md §7; keys: {list(REQUIRED_CAPTIONS)})"
        )

    adjustments: dict[str, Adjustment] = {}
    adj_in = data.get("adjustments")
    if adj_in is None:
        adj_in = {}
    if not isinstance(adj_in, dict):
        raise StatementError(f"{ctx}: 'adjustments' must be a mapping of B/D/G/J blocks")
    for code, block in adj_in.items():
        code = str(code).upper()
        actx = f"{ctx} adjustment {code}"
        if block is None:
            continue
        if not isinstance(block, dict):
            raise StatementError(f"{actx}: block must be a mapping")
        items_in = block.get("items", [])
        if not isinstance(items_in, list) or any(not isinstance(i, dict) for i in items_in):
            raise StatementError(f"{actx}: items must be a list of amount mappings")
        if "total" not in block and not items_in:
            raise StatementError(f"{actx}: total or nonempty items required — unknown is not zero")
        exhaustive = block.get("exhaustive", False)
        if not isinstance(exhaustive, bool):
            raise StatementError(f"{actx}: exhaustive must be a boolean")
        items = tuple(
            AdjustmentItem(
                label=str(i.get("label", f"kalem-{n}")),
                value=_num(i, f"{actx} item {n}"),
                note=str(i.get("note", "")),
            )
            for n, i in enumerate(items_in, 1)
        )
        total = _num(block["total"], actx) if "total" in block else _exact_sum(
            (i.value for i in items), actx
        )
        adjustments[code] = Adjustment(
            code=code,
            total=total,
            basis=str(block.get("basis", "")),
            items=items,
            exhaustive=exhaustive,
        )

    bd_in = data.get("breakdowns")
    if bd_in is None:
        bd_in = {}
    if not isinstance(bd_in, dict):
        raise StatementError(f"{ctx}: 'breakdowns' must be a mapping")
    nakit = bd_in.get("nakit")
    borc = bd_in.get("borclanmalar")
    nakit = {} if nakit is None else nakit
    borc = {} if borc is None else borc
    if not isinstance(nakit, dict) or not isinstance(borc, dict):
        raise StatementError(f"{ctx}: nakit/borclanmalar breakdowns must be mappings")

    def opt(d: dict[str, Any], k: str, ctx2: str) -> Decimal | None:
        return _num(d[k], f"{ctx} breakdown {ctx2}.{k}") if k in d and d[k] is not None else None

    breakdowns = Breakdowns(
        vadeli_mevduat=opt(nakit, "vadeli_mevduat", "nakit"),
        vadesiz_mevduat=opt(nakit, "vadesiz_mevduat", "nakit"),
        diger_nakit=opt(nakit, "diger_nakit", "nakit"),
        faiz_gelir_tahakkuku=opt(nakit, "faiz_gelir_tahakkuku", "nakit"),
        banka_kredileri=opt(borc, "banka_kredileri", "borclanmalar"),
        tahvil_ihraclari=opt(borc, "tahvil_ihraclari", "borclanmalar"),
        kiralama_borclari=opt(borc, "kiralama_borclari", "borclanmalar"),
        faizli_menkul_kiymetler=opt(bd_in, "faizli_menkul_kiymetler", ""),
    )

    sources_in = data.get("sources")
    if sources_in is None:
        sources_in = []
    if not isinstance(sources_in, list):
        raise StatementError(f"{ctx}: 'sources' must be a list")
    if any(not isinstance(s, dict) for s in sources_in):
        raise StatementError(f"{ctx}: each source must be a mapping")
    sources: list[dict[str, Any]] = []
    for s in sources_in:
        s = dict(s)
        # a hand-built statement's «(şirket IR sitesi)» is its curator's claim
        # unless KAP evidence contradicts it; an IR read's label was set above
        turu = _kaynak_turu(s, str(data["ticker"]), ctx, etiket_beyani=not ir_shape)
        if kaynak.ir_ibareli(s.get("label")) and turu != kaynak.IR:
            raise StatementError(
                f"{ctx}: source {s.get('url')!r} is labelled {s.get('label')!r} but its provenance "
                f"is {turu!r}; a document is named «{kaynak.IR_IBARESI}» only when it is on the "
                "company's own site (ir/kaynak.py)")
        s["kaynak_turu"] = turu
        sources.append(s)

    return ParsedStatement(
        ticker=str(data["ticker"]).upper(),
        name=str(data.get("name", "")),
        period_end=str(data["period_end"]),
        unit=str(data["unit"]),
        captions=captions,
        adjustments=adjustments,
        breakdowns=breakdowns,
        period_label=str(data.get("period_label", "")),
        sources=tuple(sources),
        consolidated=data.get("consolidated"),
        audit=str(data.get("audit", "")),
        note=str(data.get("note", "")),
        unit_conflict=bool(data.get("unit_conflict", False)),
        liability_evidence=deepcopy(data.get("liability_evidence", {})),
        parser_version=str(data.get("parser_version") or ""),
        balance_identity=_optional_flag(data.get("balance_identity"), ctx, "balance_identity"),
        liability_subtotals=_optional_flag(data.get("liability_subtotals"), ctx, "liability_subtotals"),
        covered_leases=_covered_leases(data.get("covered_leases"), ctx),
        section_debt=_section_amounts(data.get("section_debt"), ctx, "section_debt"),
        section_subtotals=_section_amounts(data.get("section_subtotals"), ctx, "section_subtotals"),
        net_income_lines=_net_income_lines(data.get("net_income_lines"), ctx),
        finans_borclari_dipnot=data.get("finans_borclari_dipnot"),
        okuma_talimati=dict(data.get("okuma_talimati") or {}),
        gelir_adlari={str(k): str(v) for k, v in (data.get("gelir_adlari") or {}).items()},
        bolum_notlari=tuple(dict(x) for x in data.get("bolum_notlari") or []),
    )


def _covered_leases(value: Any, ctx: str) -> tuple[dict[str, Any], ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or any(not isinstance(r, dict) for r in value):
        raise StatementError(f"{ctx}: 'covered_leases' must be a list of mappings")
    return tuple(deepcopy(r) for r in value)


# parser code of a net or expense line -> the engine caption whose gross it hides
_NET_LINE_CAPTIONS = {"finansman_gelirleri": "finansman_gelirleri",
                      "yatirim_faaliyetlerinden_gelirler": "yatirim_faaliyet_gelirleri"}
_NET_LINE_KEYS = ("caption", "parser_code", "presentation", "page", "caption_text", "value", "dipnot_ref")


def _net_income_lines_from_ir(data: dict[str, Any], ctx: str) -> list[dict[str, Any]]:
    """The reader's net-only lines whose gross the face does not prove, and its
    finance/investment expense lines when the face prints neither the gross
    caption nor a net line of that kind (parser >= 0.4.21.6.6)."""
    lines: list[dict[str, Any]] = []
    for key, expense in (("net_income_evidence", False), ("expense_income_evidence", True)):
        rows = data.get(key) or []
        if not isinstance(rows, list):
            raise StatementError(f"{ctx}: {key!r} must be a list")
        for row in rows:
            if not isinstance(row, dict) or row.get("gross_income_proven_on_statement"):
                continue
            if expense and row.get("net_line_on_statement"):
                continue
            code = str(row.get("gross_income_code") or "")
            if code not in _NET_LINE_CAPTIONS:
                continue
            lines.append({
                "caption": _NET_LINE_CAPTIONS[code], "parser_code": code,
                "presentation": "expense_line" if expense else "net_line",
                "page": row.get("page"), "caption_text": str(row.get("caption_text") or ""),
                "value": row.get("value"), "dipnot_ref": row.get("dipnot_ref"),
            })
    return lines


def _net_income_lines(value: Any, ctx: str) -> tuple[dict[str, Any], ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or any(not isinstance(r, dict) for r in value):
        raise StatementError(f"{ctx}: 'net_income_lines' must be a list of mappings")
    out = []
    for row in value:
        if row.get("caption") not in _NET_LINE_CAPTIONS.values():
            raise StatementError(f"{ctx}: net income line names {row.get('caption')!r}, not a 4C caption")
        amount = row.get("value")
        if amount is not None and (isinstance(amount, bool) or not isinstance(amount, int)):
            raise StatementError(f"{ctx}: net income line amount {amount!r} is not a whole number")
        out.append({k: deepcopy(row.get(k)) for k in _NET_LINE_KEYS})
    return tuple(out)


def with_net_income_gross(stmt: "ParsedStatement", gross: dict[str, Decimal]) -> "ParsedStatement":
    """The statement with the gross income a net-only line hides, read from its
    note (engine/dipnot.py ``net_presentation_gross``), set as the caption the
    face does not print. Only a caption the statement reads as 0 and names in
    ``net_income_lines`` is set; anything else is refused."""
    if not gross:
        return stmt
    named = {line["caption"] for line in stmt.net_income_lines}
    captions = dict(stmt.captions)
    for cap, value in gross.items():
        if cap not in named:
            raise StatementError(f"{stmt.ticker}: {cap} has no net-only line on the statement")
        if captions.get(cap, Decimal(0)) != 0:
            raise StatementError(f"{stmt.ticker}: {cap} is printed on the statement; a net line's gross is not added")
        captions[cap] = _num(value, f"{stmt.ticker} net-line gross {cap}")
    return replace(stmt, captions=captions)


def _section_amounts(value: Any, ctx: str, key: str) -> dict[str, Decimal]:
    if value is None:
        return {}
    if not isinstance(value, dict) or any(k not in ("kv", "uv") for k in value):
        raise StatementError(f"{ctx}: {key!r} must map kv/uv to amounts")
    return {k: _num(v, f"{ctx} {key}.{k}") for k, v in value.items()}


def _optional_flag(value: Any, ctx: str, key: str) -> bool | None:
    if value is None or isinstance(value, bool):
        return value
    raise StatementError(f"{ctx}: {key!r} must be true, false or absent")


def load_statement(path: Path, *, raw_ir: Path | None = None,
                   targets_path: Path | None = None) -> ParsedStatement:
    """Load one statement file. ``raw_ir``: the archive root holding
    ``<TICKER>/manifest.json``; an IR read written before the parser recorded
    its document's provenance gets it from there. ``targets_path``: the target
    book its sources are named against (default ``ir/targets.yaml``; ``ir/kaynak.py``)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise StatementError(f"statement {path}: invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise StatementError(f"statement {path}: top level must be a mapping")
    if raw_ir is not None and looks_like_ir_parser_output(data) and isinstance(data.get("source"), dict):
        data = {**data, "source": kaynak.manifestten_tamamla(
            data["source"], str(data.get("ticker", "")), raw_ir)}
    with kaynak.hedef_kitabi(targets_path):
        return parse_statement(data, origin=str(path.name))


def scan_parsed_dir(parsed_dir: Path, *, raw_ir: Path | None = None,
                    targets_path: Path | None = None) -> tuple[list[ParsedStatement], list[tuple[Path, str]]]:
    """Load every ``*.json`` in the dir; failures are collected, never dropped."""
    ok: list[ParsedStatement] = []
    failed: list[tuple[Path, str]] = []
    if not parsed_dir.is_dir():
        return ok, failed
    for p in sorted(parsed_dir.glob("*.json")):
        try:
            ok.append(load_statement(p, raw_ir=raw_ir, targets_path=targets_path))
        except StatementError as exc:
            failed.append((p, str(exc)))
    return ok, failed
