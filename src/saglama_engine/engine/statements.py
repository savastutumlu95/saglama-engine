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
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, DecimalException, Inexact, InvalidOperation, Overflow, localcontext
from pathlib import Path
from typing import Any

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
    "finansal_yatirimlar": "Finansal Yatırımlar (dönen+duran)",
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
BORC_SUSPECTS = (  # 6I
    "kisa_vadeli_borclanmalar",
    "uv_borclanmalarin_kv_kisimlari",
    "uzun_vadeli_borclanmalar",
    "turev_araclar_yukumluluk",
    "finans_sektoru_borclar",
    "diger_borclar",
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

    def caption(self, key: str) -> Decimal:
        return self.captions[key]

    @property
    def label(self) -> str:
        return self.period_label or derive_period_label(self.period_end)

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
}


def looks_like_ir_parser_output(data: dict[str, Any]) -> bool:
    return "line_items" in data and "captions" not in data


# liability-side scan evidence the IR parser (>= v0.2) records: the KV/UV
# section subtotals. Their readable amounts prove the liabilities pages were read —
# the precondition for treating ABSENT 6I captions as factual zeros.
_LIAB_EVIDENCE_CODES = ("toplam_kv_yukumlulukler", "toplam_uv_yukumlulukler")


def adapt_ir_parser_output(data: dict[str, Any], origin: str = "<dict>") -> dict[str, Any]:
    """IR-parser output -> the engine statement shape.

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
    for eng_key, g_codes in _IR_PARSER_MAP.items():
        vals = []
        for code in g_codes:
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
    borc_absent = [k for k in BORC_SUSPECTS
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
    source.setdefault("label", f"{ticker} finansal rapor {period_end} (şirket IR sitesi)")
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
    if borc_absent and all(captions[k] == 0 for k in BORC_SUSPECTS):
        # reachable only WITH liability evidence (the guard above) — a factual
        # zero, stated as such; the page still deserves the hand-verify gate
        note_bits.append(
            "6I borç kalemleri raporda yok; KV/UV ara toplamları okundu "
            "(yükümlülük sayfası tarandı) — kanıtlı gerçek sıfır olarak "
            "yayımlanıyor, el doğrulaması yine de önerilir"
        )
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
    }
    # non-calendar fiscal years (BORSK family): the parser detected a span not
    # starting 1 Ocak and already switched its period to the MAVİ month-end
    # convention ("YYYY/MM") — carry it as period_label so the engine does not
    # relabel an annual Apr–Mar statement as "3A". The note travels too.
    if data.get("fiscal_note"):
        parser_period = str(data.get("period") or "")
        if re.fullmatch(r"\d{4}/\d{2}", parser_period):
            out["period_label"] = parser_period
        out["note"] = str(out["note"]) + " · " + str(data["fiscal_note"])
    return out


def parse_statement(data: dict[str, Any], origin: str = "<dict>") -> ParsedStatement:
    """Validate + type a parsed statement. Missing captions are named, never 0'd.

    Accepts both the canonical engine shape and the IR-parser output shape
    (auto-adapted via :func:`adapt_ir_parser_output`).
    """
    if looks_like_ir_parser_output(data):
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
        value = None if v is None else _num(
            v, f"{ctx} caption {ck!r}",
            allow_negative=ck == "ozkaynak_yontemi_kar_zarar" or ck not in REQUIRED_CAPTIONS,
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

    return ParsedStatement(
        ticker=str(data["ticker"]).upper(),
        name=str(data.get("name", "")),
        period_end=str(data["period_end"]),
        unit=str(data["unit"]),
        captions=captions,
        adjustments=adjustments,
        breakdowns=breakdowns,
        period_label=str(data.get("period_label", "")),
        sources=tuple(dict(s) for s in sources_in),
        consolidated=data.get("consolidated"),
        audit=str(data.get("audit", "")),
        note=str(data.get("note", "")),
        unit_conflict=bool(data.get("unit_conflict", False)),
    )


def load_statement(path: Path) -> ParsedStatement:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise StatementError(f"statement {path}: invalid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise StatementError(f"statement {path}: top level must be a mapping")
    return parse_statement(data, origin=str(path.name))


def scan_parsed_dir(parsed_dir: Path) -> tuple[list[ParsedStatement], list[tuple[Path, str]]]:
    """Load every ``*.json`` in the dir; failures are collected, never dropped."""
    ok: list[ParsedStatement] = []
    failed: list[tuple[Path, str]] = []
    if not parsed_dir.is_dir():
        return ok, failed
    for p in sorted(parsed_dir.glob("*.json")):
        try:
            ok.append(load_statement(p))
        except StatementError as exc:
            failed.append((p, str(exc)))
    return ok, failed
