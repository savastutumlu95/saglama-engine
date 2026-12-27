"""The screens calculator — KAFİF formulas over parsed statements, per ruleset.

Formulas (printed on the blank KAFİF form, the KAFİF form):

    gelir   [(4B + 4C − 4D) / 4E] × 100
    varlık  [(5F − 5G) / 5H] × 100
    borç    [(6I − 6J) / 5H] × 100      (payda iki ekranda da TOPLAM VARLIKLAR)

The recomputability split: 4C/4E/5F/5H/6I are public statement captions (always
recomputable); 4B/4D/5G/6J are company-declared adjustments. THE BOUNDED
MECHANIC: an absent adjustment defaults to 0 → the ratio is an upper bound
(``bounded=True``) and ``numerator_note`` says so; a present-but-non-exhaustive
adjustment (dipnot-proven subset) still leaves ihtiyat residue in the numerator
→ also an upper bound. Only an ``exhaustive: true`` block yields an exact side.

THE INTERVAL MECHANIC (v0.2, ``engine/dipnot.py``): every screen now carries a
LOWER bound next to the upper bound. The upper bound is today's ihtiyatlı figure
(suspect captions whole, minus what the notes PROVE permissible — fed as a
partial 4D/5G/6J adjustment with basis ``dipnot``). The lower bound is what the
statement and its notes PROVE impure (``faiz`` rows of reconciled notes; 4B stays
0 and is stated as unknown, so the lower bound remains valid). Without notes the
lower bound is 0. The verdict is taken on the pair (L = lower, U = upper, T =
threshold, G = grace limit):

    U ≤ T                    → uygun (or yakin when U > 0.9·T, product convention)
    L > G                    → degil, band_state asim_bant_ustu (certain, above band)
    T < L ≤ G and U ≤ G      → yakin, band_state asim_bant_ici (certain, inside band)
    T < L ≤ G and U > G      → beyana_bagli, band_state asim_kesin_bant_belirsiz
    L ≤ T and U > T          → beyana_bagli, band_state beyana_bagli

``certainty`` is ``kesin`` when L and U fall on the same side of the verdict and
``beyana_bagli`` otherwise. ``value_pct`` stays equal to the upper bound for
backward compatibility.

Denominator families come from the ruleset YAML itself (never guessed):
``total_income`` / ``total_assets`` (TKBB) and ``market_cap`` (BMD legacy §6.1-b-i,
AAOIFI SS-21 3/4/2–3/4/3) — market cap is a source-noted input.

Status vocabulary (voice canon T1): ``uygun`` (Üç oran eşik içinde) · ``yakin``
(Eşiğe yakın — covers BOTH the product's approach band [> %90 of the threshold,
a v0 PRODUCT convention, not primary text] AND a within-grace-band breach
[Standart 3.5: eşik + eşiğin %10'u → bir sonraki değerlemeye kadar beklenir]) ·
``beyana_bagli`` (Karar beyana bağlı: the interval straddles the verdict) ·
``degil`` (Eşik aşımı var — band exceeded → derhal, Gerekçe §3).

The one-period-wait semantics (Kural Seti 6.8.f: "Üst üste iki dönemsel
değerlemede de ... aşılması durumunda ... endeksten çıkarılır"; Standart 3.5:
next valuation ANY breach on ANY screen → loss) are cross-period and therefore
live in :func:`apply_grace_history`, fed by the PIT store's previous run. A
``beyana_bagli`` screen is "breach not established" there.

Decision rounding (v0, documented): the verdict is decided on the SAME 2-decimal
half-up percent the product displays — what you see is what was judged; both
bounds are rounded the same way.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from . import bekletme
from .dipnot import (
    CATEGORY_LABEL_TR,
    FOOTNOTE_NOTE_TR,
    DipnotEvidence,
    ScreenEvidence,
    clean_note_ref,
    empty_dipnot_block,
    format_amount_tr,
    format_pct_tr,
    normalise_label,
    caption_tr,
    note_label_tr,
    note_not_used_tr,
    note_refs_tr,
    rate_rule_enabled,
)
from .errors import (
    DipnotError,
    InconsistentAdjustmentError,
    MarketCapError,
    ZeroDenominatorError,
)
from .rulesets import Ruleset, Screen
from .statements import (
    _IR_PARSER_MAP,
    BORC_SUSPECTS,
    EXTRA_LIABILITY_CAPTIONS,
    GELIR_SUSPECTS,
    LEASE_EXTRA_CAPTIONS,
    LIABILITY_PRIMARY_BASIS,
    OTHER_EXTRA_LIABILITY_CAPTIONS,
    VARLIK_SUSPECTS,
    Adjustment,
    MarketCap,
    ParsedStatement,
    _exact_sum,
    _parser_codes,
)
from ..ir import kaynak

_PCT_2 = Decimal("0.01")
_RATIO_4 = Decimal("0.0001")
_NEAR_BAND = Decimal("0.90")  # product convention: "Eşiğe yakın" > %90 of threshold

STATUS_ORDER = {"uygun": 0, "yakin": 1, "beyana_bagli": 2, "degil": 3}
BREACH_STATES = ("asim_bant_ici", "asim_bant_ustu", "asim")
INTERVAL_STATES = ("beyana_bagli", "asim_kesin_bant_belirsiz")
BAND_STATES = ("uygun", "yaklasiyor") + BREACH_STATES + INTERVAL_STATES
CERTAINTY_KESIN = "kesin"
CERTAINTY_BEYAN = "beyana_bagli"
# The verdict would be certain on the items read, but the read of the screen's
# statement is not proven complete (engine/okuma.py): no certainty is claimed
# until the statement is read again (owner's decision, 17.10.2026). The status
# is shown as computed; ``beyana_bagli`` stays as it is (it claims no certainty).
CERTAINTY_OKUMA = "okuma_bekliyor"
CERTAINTIES = (CERTAINTY_KESIN, CERTAINTY_BEYAN, CERTAINTY_OKUMA)

_MAX_NOTE_ROWS = 8   # rows quoted per dipnot in numerator_note before "ve N satır daha"


def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def round_pct(numerator: Decimal, denominator: Decimal) -> Decimal:
    return (numerator / denominator * 100).quantize(_PCT_2, ROUND_HALF_UP)


def ratio_4dp(numerator: Decimal, denominator: Decimal) -> Decimal:
    return (numerator / denominator).quantize(_RATIO_4, ROUND_HALF_UP)


@dataclass(frozen=True)
class ScreenResult:
    screen_id: str
    kind: str                      # gelir | varlik | borc
    numerator: Decimal             # UPPER-bound numerator (today's ihtiyatlı pay)
    denominator: Decimal
    denominator_kind: str
    ratio: Decimal                 # 4dp half-up (fixture convention), upper bound
    value_pct: Decimal             # 2dp half-up — the displayed & judged UPPER bound
    threshold_pct: Decimal
    grace_limit_pct: Decimal | None
    comparator: str
    status: str                    # uygun | yakin | beyana_bagli | degil
    band_state: str                # see BAND_STATES
    bounded: bool
    numerator_note: str
    components: dict[str, Any] = field(default_factory=dict)
    # statement unit -> full TL scale (``ParsedStatement.tl_multiplier``);
    # None = unit unknown/conflicting -> TL amounts export as null
    tl_multiplier: Decimal | None = None
    # interval side (None = not computed, e.g. hand-built results: lower == upper)
    lower_numerator: Decimal | None = None
    lower_pct: Decimal | None = None
    certainty: str = CERTAINTY_KESIN
    dipnot: dict[str, Any] = field(default_factory=dict)
    # the read of this screen's statement items is proven complete (engine/okuma.py)
    okuma_tam: bool = True

    @property
    def breached(self) -> bool:
        """A CERTAIN breach (band states only). ``beyana_bagli`` screens are
        'breach not established' for the cross-period grace logic."""
        return self.band_state in BREACH_STATES

    @property
    def upper_pct(self) -> Decimal:
        return self.value_pct

    @property
    def lower_pct_effective(self) -> Decimal:
        return self.value_pct if self.lower_pct is None else self.lower_pct

    @property
    def numerator_try(self) -> Decimal | None:
        """Numerator in full Turkish lira (``None`` when the unit is unknown)."""
        return None if self.tl_multiplier is None else self.numerator * self.tl_multiplier

    @property
    def denominator_try(self) -> Decimal | None:
        """Denominator in full Turkish lira (``None`` when the unit is unknown)."""
        return None if self.tl_multiplier is None else self.denominator * self.tl_multiplier

    @property
    def lower_numerator_try(self) -> Decimal | None:
        if self.tl_multiplier is None or self.lower_numerator is None:
            return None
        return self.lower_numerator * self.tl_multiplier

    def to_contract_ratio(self) -> dict[str, Any]:
        """The export contract's per-ratio block.

        ``numerator_try`` / ``denominator_try`` / ``denominator_kind`` are the
        ADDITIVE "sağlama" fields: the schoolbook arithmetic behind ``value_pct``
        (numerator ÷ denominator × 100, rounded half-up to 2 dp).

        Interval fields (additive, v0.2): ``lower_pct`` / ``upper_pct`` (the
        judged pair; ``upper_pct == value_pct``), ``lower_numerator_try``,
        ``certainty`` (``kesin`` | ``beyana_bagli`` | ``okuma_bekliyor``), the
        per-screen ``status`` and ``band_state``, and ``dipnot`` — the note
        evidence behind the bounds. ``okuma_tam`` (additive, 17.10.2026): the
        read of the screen's statement items is proven complete; when it is
        false the ratio rests on the items read, ``value_pct`` is not claimed as
        a bound of the statement and ``certainty`` is never ``kesin``.

        Unit handling: ``numerator`` and ``denominator`` are in the statement's
        own unit ("TL" | "bin TL" | "milyon TL", the IR parser's closed
        vocabulary — see ``statements.UNIT_TL_MULTIPLIER``); they are multiplied
        by ``tl_multiplier`` (1 / 1 000 / 1 000 000) so the exported amounts are
        FULL TL. A market-cap denominator shares the statement unit by
        construction (``_denominator`` rejects a mismatch). When the unit is
        unknown ("belirtilmemiş") or the parser flagged conflicting unit
        declarations, both amounts are ``null`` — the ratio stays valid because
        both sides share the same unknown scale, but no TL figure is guessed.
        """
        num_try = self.numerator_try
        den_try = self.denominator_try
        low_try = self.lower_numerator_try
        return {
            "value_pct": float(self.value_pct),
            "threshold_pct": float(self.threshold_pct),
            "grace_pct": float(self.grace_limit_pct) if self.grace_limit_pct is not None else None,
            "numerator_note": self.numerator_note,
            "bounded": self.bounded,
            "numerator_try": float(num_try) if num_try is not None else None,
            "denominator_try": float(den_try) if den_try is not None else None,
            "denominator_kind": self.denominator_kind,
            "lower_pct": float(self.lower_pct_effective),
            "upper_pct": float(self.value_pct),
            "lower_numerator_try": float(low_try) if low_try is not None else None,
            "certainty": self.certainty,
            "status": self.status,
            "band_state": self.band_state,
            "dipnot": dict(self.dipnot),
            "okuma_tam": self.okuma_tam,
        }


@dataclass(frozen=True)
class OlcumResult:
    ticker: str
    period_end: str
    period_label: str
    ruleset_id: str
    method_version: str
    computed_at: str
    status: str                            # worst of screens
    screens: dict[str, ScreenResult]       # by kind
    bounded: bool                          # any screen bounded
    failing_screens: tuple[str, ...]       # screen ids with status degil
    notes: tuple[str, ...] = ()
    sources: tuple[dict[str, Any], ...] = ()
    certainty: str = CERTAINTY_KESIN       # beyana_bagli when the roll-up is undecided
    beyana_bagli_screens: tuple[str, ...] = ()
    # the company's declared income outside the principles, when it alone makes the result depend on the declaration
    # (engine/beyan_siniri.py faaliyet_geliri_baglar, 24.12.2026): share and the two ends with it, in per cent
    faaliyet_geliri: dict[str, Any] | None = None

    @property
    def kaynak_turu(self) -> str:
        """Where the measured document came from (``ir/kaynak.py``): ``kap``,
        ``bilinmiyor`` or ``ir``, the most cautious of the sources' (a source that
        never passed the provenance check counts as ``bilinmiyor``)."""
        return kaynak.en_temkinli(s.get("kaynak_turu") for s in self.sources)

    def to_contract_olcum(self) -> dict[str, Any]:
        """The export contract's ``olcum`` block (universe.json companies[]).

        ``kaynak_turu`` is written only for a record not measured on the
        company's own site (``kap`` or ``bilinmiyor``): a company-site record's
        block, and so its page and sitemap date, stay as before. Absent = ``ir``."""
        out = {
            "status": self.status,
            "period": self.period_label,
            "period_end": self.period_end,
            "computed_at": self.computed_at,
            "method_version": self.method_version,
            "bounded": self.bounded,
            "certainty": self.certainty,
            "beyana_bagli_screens": list(self.beyana_bagli_screens),
            # every screen's read is proven complete (engine/okuma.py, 17.10.2026)
            "okuma_tam": all(s.okuma_tam for s in self.screens.values()),
            "ratios": {k: s.to_contract_ratio() for k, s in self.screens.items()},
            "sources": [kaynak.site_kaynagi(s) for s in self.sources],
        }
        if self.sources and self.kaynak_turu != kaynak.IR:
            out["kaynak_turu"] = self.kaynak_turu
        if self.faaliyet_geliri:
            out["faaliyet_geliri"] = dict(self.faaliyet_geliri)
        return out


@dataclass(frozen=True)
class MissingKafifVerdict:
    """Kural Seti 6.8.b: KAFİF girilmemiş/eksik veya mali tablo ilan edilmemiş →
    muhafazakâr yaklaşımla ölçütleri sağlamadığı varsayılır. No ratios exist —
    nothing is fabricated; the status is the rule's own conservative call."""

    ticker: str
    period_label: str
    ruleset_id: str
    method_version: str
    computed_at: str
    status: str                     # always "degil"
    rule: str                       # "kural_seti 6.8.b"
    note: str
    quote: str


def conservative_missing_verdict(
    ruleset: Ruleset, ticker: str, period_label: str
) -> MissingKafifVerdict:
    quote = ""
    try:
        quote = ruleset.raw["kafif_interplay"]["missing_form_rule"]["quote"]["text"]
    except (KeyError, TypeError):
        pass
    return MissingKafifVerdict(
        ticker=ticker.upper(),
        period_label=period_label,
        ruleset_id=ruleset.ruleset_id,
        method_version=ruleset.method_version,
        computed_at=_now_utc(),
        status="degil",
        rule="kural_seti 6.8.b",
        note=(
            "KAFİF formu girilmemiş veya eksik ya da mali tablo ilan edilmemiş. "
            "Kural Seti 6.8.b gereği ihtiyaten ölçütlere uygun değil sayılır. "
            "Oran hesaplanmadı."
        ),
        quote=quote,
    )


# --------------------------------------------------------------------------- #
# sums & adjustment handling
# --------------------------------------------------------------------------- #
def _sum(stmt: ParsedStatement, keys: tuple[str, ...]) -> Decimal:
    return _exact_sum((stmt.caption(k) for k in keys), f"{stmt.ticker} caption sum")


def gelir_c_sum(stmt: ParsedStatement) -> Decimal:
    """4C toplamı — özkaynak K/Z payı yalnız KÂR ise dahil (Rehber 4.3: zarar → 0)."""
    ozkaynak = max(stmt.caption("ozkaynak_yontemi_kar_zarar"), Decimal(0))
    return _sum(stmt, GELIR_SUSPECTS) + ozkaynak


def toplam_gelir(stmt: ParsedStatement) -> Decimal:
    """4E = Hasılat + 4C kalemleri (Rehber 4.3)."""
    return stmt.caption("hasilat") + gelir_c_sum(stmt)


def varlik_f_sum(stmt: ParsedStatement) -> Decimal:
    return _sum(stmt, VARLIK_SUSPECTS)


def borc_i_sum(stmt: ParsedStatement) -> Decimal:
    return _sum(stmt, BORC_SUSPECTS)


@dataclass(frozen=True)
class _AdjUse:
    total: Decimal
    defaulted: bool          # block absent -> 0 assumed
    exhaustive: bool
    basis: str


def _use_adjustment(stmt: ParsedStatement, code: str) -> _AdjUse:
    adj: Adjustment | None = stmt.adjustments.get(code)
    if adj is None:
        return _AdjUse(total=Decimal(0), defaulted=True, exhaustive=False, basis="bilinmiyor")
    return _AdjUse(total=adj.total, defaulted=False, exhaustive=adj.exhaustive, basis=adj.basis)


def _dipnot_adjustment(code: str, ev: ScreenEvidence | None) -> Adjustment | None:
    """The notes' proven-permissible rows as a PARTIAL adjustment (basis dipnot,
    exhaustive False) — used only when the statement carries no block of its own."""
    if ev is None or not ev.has_usable or ev.proven_clean <= 0:
        return None
    return Adjustment(code=code, total=ev.proven_clean, basis="dipnot",
                      items=ev.clean_items(), exhaustive=False)


def _check_within(code: str, adj_total: Decimal, cap_sum: Decimal, cap_label: str) -> None:
    if adj_total > cap_sum:
        raise InconsistentAdjustmentError(
            f"KAFİF {code} düzeltmesi ({adj_total}) {cap_label} toplamını "
            f"({cap_sum}) aşıyor. Form yapısı gereği {code} bu kalemlerin "
            "içinden düşülür. Girdi tutarsız, hesap reddedildi."
        )


# The bound sentence of the varlık and borç screens. It describes the method:
# the suspect statement captions taken whole, minus what the notes prove. It
# makes no claim about the company's own KAFİF figures, which can count more on
# a line than the statement prints (engine/beyan_siniri.py, SASA 2026/6A).
BOUND_SENTENCE = "Oran bu nedenle mali tablodaki kalemlere göre üst sınırdır."
# Printed instead of the bound claims (and of «… kamuya açık tablodan tam
# alındı») on a screen whose read is not proven complete (engine/okuma.py): an
# older reader, a balance identity the read did not prove, or a statement row
# the read is known to have left out. It names no direction: a new read can
# move the ratio either way.
READ_PENDING_SENTENCE = "Oran, mali tablodan okunan kalemlere dayanır; tablo yeniden okunacaktır."
PARTICIPATION_DEDUCTION_NOTE = (
    "(Katılım bankası kredileri ve kira sertifikaları ancak dipnotta ayrıca "
    "gösterildiğinde düşülür; bu ölçümde düşülen tutar yoktur.)"
)
# the same, when balance-sheet leases were deducted (method version 3): the
# participation-bank loans and lease certificates are still not deducted
PARTICIPATION_DEDUCTION_NOTE_AFTER_LEASES = (
    "(Katılım bankası kredileri ve kira sertifikaları ancak dipnotta ayrıca "
    "gösterildiğinde düşülür; bu ölçümde bunlardan düşülen tutar yoktur.)"
)
# Method version 3 (17.10.2026): only the standalone rows that are not leases
# («Finansal Borçlanmalar», «Diğer Finansal Yükümlülükler») are still added as a
# precaution; standalone lease rows are deducted under 6J (Rehber 6.2).
# 24.12.2026: with the amount. «Bu bir varsayımdır: bu kalemlerin faizli olduğu ispatlanmış değildir» named nothing, and readers took it to speak of
# the loans or leases of the sentence before it (KMPUR, TKNKA, OBASE, IDGYO, TARKM, ORZAX, MAKIM, TMPOL)
EXTENSION_ADDED_NOTE = (
    "Bilançonun borçlanmalardan ayrı bir satırda gösterdiği finansal yükümlülüklerin {tutar} tutarındaki bölümü ihtiyaten üst sınırda "
    "sayıldı; faizli olduğu ispatlanmış değildir."
)
EXTENSION_BOUND_SENTENCE = "Ek kalemler kullanıldığı için oran mali tablodaki kalemlere göre üst sınırdır."
# a statement with its own 6J block (hand-built) and standalone rows: the block is
# not shown to cover the rows, so they stay gross and nothing is deducted twice
DECLARED_EXTENSION_NOTE = (
    "Ana borç toplamının dışında ayrı satırda gösterilen finansal yükümlülükler bölüm "
    "toplamıyla doğrulandıktan sonra bir kez eklendi; tablodaki 6J bloğunun bunları kapsadığı "
    "gösterilmediği için ayrıca düşülmedi."
)
# when the balance-sheet leases are deducted and no note proves a deduction,
# the company's own declared deductions are still not used (they cannot be
# confirmed); the 0 of the plain sentence would no longer be true of 6J. The
# sentence states the rule: it does not presuppose that the company declares
# other deductions (ZEDUR's form declares none besides leases, EDATA's only its
# leases) nor blame the documents (EBEBK note 11 lists its murabaha financing;
# fix round 17.10.2026)
OTHER_DECLARED_DEDUCTIONS_SENTENCE = (
    "Şirket beyanındaki 6J indirimleri ancak mali tablo veya dipnotla doğrulandığında düşülür."
)
# the lexicon rule that proves a note row to be a lease liability (Rehber 6.2)
LEASE_RULE_IDS = frozenset({"kiralama_borcu"})
# lexicon rules that name the instrument a footnote-decided row is (LKMNH
# 30.06.2026 note 6: the row «Kısa vadeli diğer finansmanlar*» is the company's
# own kira sertifikası; recheck 17.10.2026, finding 10)
INSTRUMENT_NAME_TR = {
    "kira_sertifikasi": "kira sertifikasıdır (sukuk)",
    "katilim_bankasi": "katılım bankasından kullanılan kredidir",
}


def _bound_note(kind: str, uses: dict[str, _AdjUse], tam: bool = True) -> tuple[bool, str]:
    """Bounded flag + honest Turkish note for the SUBTRACTIVE adjustments
    (5G / 6J — and their screens only; gelir builds its own note because 4B's
    direction differs). ``tam``: the read of the screen's statement items is
    proven complete (engine/okuma.py); otherwise neither «… tam alındı» nor a
    bound claim is printed, only :data:`READ_PENDING_SENTENCE`."""
    defaulted = sorted(c for c, u in uses.items() if u.defaulted)
    partial = sorted(c for c, u in uses.items() if not u.defaulted and not u.exhaustive)
    exact = not defaulted and not partial
    parts: list[str] = []
    if kind == "varlik" and tam:
        parts.append("Şüpheli varlık kalemleri (5F) kamuya açık tablodan tam alındı.")
    elif kind == "borc" and tam:
        parts.append("Şüpheli borç kalemleri (6I) kamuya açık tablodan tam alındı.")
    if defaulted:
        # the engine never takes a deduction from the company's KAFİF form (the
        # record shows the declaration beside the measurement); only a note
        # that proves a row permissible is deducted (SASA 2026/6A, wording review)
        parts.append(
            f"Şirketin beyanındaki indirimler ({', '.join(defaulted)}) ölçüme alınmaz; "
            "mali tablo ve dipnotlardan doğrulanamadıkları için 0 alındı."
        )
    if partial:
        parts.append(
            f"Düzeltme(ler) {', '.join(partial)} dipnotlardan ispatlanabilen kadarıyla "
            "düşüldü; ayrıştırılamayan kalemler ihtiyat gereği payın içinde bırakıldı."
        )
    if exact and tam:
        parts.append("Düzeltmeler eksiksiz beyan edildi; oran bire bir hesaptır.")
    elif exact:
        parts.append("Düzeltmeler eksiksiz beyan edildi.")
    if not tam:
        parts.append(READ_PENDING_SENTENCE)
    elif not exact:
        parts.append(BOUND_SENTENCE)
    return (not exact, " ".join(parts))


# --------------------------------------------------------------------------- #
# dipnot evidence -> Turkish sentences
# --------------------------------------------------------------------------- #
def row_source_tr(c: Any, r: Any, kind: str) -> str:
    """Where a row stands: «Dipnot 7», or «Bilanço (sayfa 4)» for a line the balance sheet prints and the note does not
    (KONKA, DYOBY, GOLDA, ISSEN 30.09.2026: «Dipnot 9» named an amount of Note 6)."""
    if r.bilanco:
        return f"{'Gelir tablosu' if kind == 'gelir' else 'Bilanço'} (sayfa {r.bilanco})"
    return note_label_tr("dipnot", r.dipnot) if r.dipnot else c.label


def _row_class_tr(r: Any) -> str:
    return "alt sınırdan düşüldü" if r.dagitilmayan else CATEGORY_LABEL_TR[r.category]


def _dipnot_sentences(ev: ScreenEvidence | None, unit: str | None, exact: bool, tam: bool = True,
                      kiralama: Mapping[str, Decimal] | None = None) -> str:
    """What the notes proved, dipnot by dipnot; or the honest absence.

    ``exact``: the lower bound is already settled elsewhere (an exhaustive
    declaration, or the hand-transcribed dipnot breakdown) — then the absence of
    note rows is not worth a "lower bound is 0" sentence.
    ``tam``: the read is proven complete (engine/okuma.py). A pending read names
    no bound: the proven amount is 0, without «alt sınır yüzde 0» (recheck
    17.10.2026, nit 6; the API says a pending ratio is not a bound). Without
    any note evidence it says that the notes were not part of the read, not
    that the notes prove nothing: HEKTS and SASA 30.06.2026 have no notes read,
    while their notes price the loans at interest (Not 5, Not 4).
    """
    zero = "ispatlı mahzurlu tutar 0 alındı, alt sınır yüzde 0." if tam else "ispatlı mahzurlu tutar 0 alındı."
    if ev is None:
        if exact:
            return ""
        return ("Dipnot kanıtı yok; " if tam else "Dipnotlar bu okumaya alınmadı; ") + zero
    parts: list[str] = []
    for c in ev.captions.values():
        # a row that is empty this period enters no ratio and says nothing
        rows = [r for r in c.rows if r.value] if c.usable else []
        shown, extra = rows[:_MAX_NOTE_ROWS], len(rows) - _MAX_NOTE_ROWS
        groups: dict[str, list[str]] = {}
        for r in shown:
            groups.setdefault(row_source_tr(c, r, ev.kind), []).append(
                f"{r.label} {format_amount_tr(r.value, unit)} {_row_class_tr(r)}")
        for n, (label, bits) in enumerate(groups.items(), 1):
            if extra > 0 and n == len(groups):
                bits.append(f"ve {extra} satır daha")
            said = f"{label}: " + "; ".join(bits) + "."
            # the same words for a second line of the statement (FADE Not 47): that line is named
            parts.append(said if said not in parts else f"{label}, {caption_tr(c.caption)}: " + "; ".join(bits) + ".")
    # one line per distinct reason: two borrowing rows of one caption that cite
    # the same note (EKSUN note 4) give the same sentence
    kullanilan = frozenset(p for c in ev.captions.values() if c.usable for r in c.rows if not r.bilanco
                           for p in (r.dipnot or c.dipnot_ref).split(", ") if p)
    unusable = list(dict.fromkeys(note_not_used_tr(u, unit, (kiralama or {}).get(u.kod, Decimal(0)), kullanilan, tam)
                                  for c in ev.captions.values() for u in c.kullanilmayan))
    if unusable:
        parts.append("Dipnotu kullanılmayan kalemler: " + " ".join(unusable))
    if not ev.has_usable and not exact:
        parts.append("Kullanılabilir dipnot kanıtı yok; " + zero)
    return " ".join(parts)


def _dipnot_block(ev: ScreenEvidence | None, undecided: Decimal, unit: str | None,
                  reason: str) -> dict[str, Any]:
    if ev is None:
        return empty_dipnot_block(undecided, unit, reason)
    return ev.to_contract(undecided, unit)


# --------------------------------------------------------------------------- #
# numerators per (kind, denominator family)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class _Numerator:
    upper: Decimal
    lower: Decimal
    bounded: bool
    note: str
    comps: dict[str, Any]
    dipnot: dict[str, Any]


_NO_NOTES = "Dipnot kanıtı yok."
_NO_NOTES_MCAP = "Dipnot kanıtı piyasa değeri paydalı rejimlerde kullanılmaz; kesinlik dipnot dökümüne bağlıdır."


def net_gross_sentence(ev: ScreenEvidence | None, unit: str | None) -> str:
    """What was done with a net-only face line whose note gives the gross income
    (AMB-12, engine/dipnot.py ``net_presentation_gross``): one sentence per line,
    naming the face line, the note and the amounts taken and set apart."""
    if ev is None or not ev.net_gross:
        return ""
    parts = []
    for g in ev.net_gross:
        where = f" (sayfa {g.face_page})" if g.face_page else ""
        pages = ", ".join(str(p) for p in g.pages)
        how = "net sunuldu" if g.presentation == "net_line" else "gelirlerle netleştirilmiş sunuldu"
        sentence = (f"«{g.face_caption}» kâr veya zarar tablosunda {how}{where}; 4C ve 4E'ye "
                    f"{g.label} içindeki gelir satırları alındı"
                    + (f" (sayfa {pages})" if pages else "")
                    + f": {format_amount_tr(g.gross, unit)}.")
        if g.other:
            sentence += (f" Aynı dipnottaki gider ve zarar satırları ({format_amount_tr(-g.other, unit)}) "
                         "gelir sayılmadı.")
        parts.append(sentence)
    return " ".join(parts)


_ALACAK_SOZU = {
    "faiz": "bu paraya faiz işlediğini yazıyor", "gelir": "aynı taraflardan faiz geliri yazıyor", "adat": "aynı taraflardan adat (faiz) geliri yazıyor",
    "piyasa": "bu alacakların «finansman niteliğinde» olduğunu ve «piyasa koşullarında borçlanma oranlarına» sahip olduğunu yazıyor",
    "genel": "ilişkili taraflardan alacaklara faiz işletildiğini yazıyor, hangi alacağa ne kadar işletildiğini yazmıyor",
    "vade_farki": "bu paraya faiz oranıyla vade farkı işletildiğini yazıyor", "rapor": "bu alacağı «faizli» diye anıyor", "finansman": "aynı taraftan finansman geliri yazıyor", "maliyet": "bu tutara «finansal maliyetler» eklendiğini yazıyor", "fatura": "aynı adlara faiz faturası kesildiğini yazıyor", "satis_bedeli": "bunun vadesinde ödenmeyen bir satış bedeli olduğunu ve vadesinden beri yıllık faiz işlediğini yazıyor", "tahakkuk": "", "ticari": "", "esit": "", "kur_faiz": "",        # these two quote the page (below)
}
_EK_SONUC = "tutar belirsiz sayıldı, üst sınıra eklendi ve alt sınıra girmedi."


def ek_suphe_sentence(stmt: ParsedStatement, kind: str, ust: Decimal | None = None) -> str:
    """The amounts the statement itself names outside the form's lines, one
    sentence each (ir/talimat.py ``EK_KURALLAR``): where they stand, how much, and
    that they widen the range only upwards."""
    parts = []
    for x in stmt.ek_suphe:
        if x.get("ekran") != kind:
            continue
        where = f"Dipnot {note_refs_tr(clean_note_ref(x['dipnot']))} (sayfa {x['sayfa']})" if x.get("dipnot") else f"Belge (sayfa {x['sayfa']})"
        amount = format_amount_tr(Decimal(str(x["value"])), stmt.unit)
        if x["kural"] == "hasilat_ici_faiz":
            parts.append(f"{where} hasılatın içinde «{x['label']}» adıyla {amount} gösteriyor. Beyan formunda bu satırın "
                         f"ayrı bir yeri yok; {_EK_SONUC}")
        elif x["kural"] == "imtiyaz_varligi":
            # off a note the amount is the balance sheet's current and non-current line together (ENJSA, AKFIS, ARASE p3: no
            # single line prints it, last readers 24.12.2026)
            place, two = (where, "") if x.get("dipnot") else (f"Finansal tablo (sayfa {x['sayfa']})", "dönen ve duran varlıklarda toplam ")
            parts.append(f"{place} «{x['label']}» adıyla {two}{amount} gösteriyor. Beyan formunda "
                         f"bu satırın ayrı bir yeri yok; {_EK_SONUC}")
        elif x["kural"] == "faizli_alacak":
            says = _ALACAK_SOZU[x.get("soz") or "faiz"] + ("" if x["aciklama_sayfa"] == x["sayfa"] else f" (sayfa {x['aciklama_sayfa']})") + (f"; raporun finansman gelirinin tamamı faizdir (sayfa {x['aciklama2_sayfa']})" if x.get("aciklama2_sayfa") else "")
            if x.get("soz") == "tahakkuk":
                says = f"bir satırında «{x['alinti']}» yazıyor (sayfa {x['aciklama_sayfa']}), hangi alacağa ait olduğunu yazmıyor"
            if x.get("soz") == "ticari":                    # the form has no line for trade receivables either (guide 5: the suspect captions)
                parts.append(f"{where} «{x['label']}» için {amount} ticari alacak gösteriyor; rapor aynı taraftan alınan geliri «{x['alinti']}» diye anlatıyor (sayfa {x['aciklama_sayfa']}). "       # noqa: ISC003
                             + (f"Ticari alacak bu orana girmez; sayılsaydı üst sınır yüzde {format_pct_tr(round_pct((ust or Decimal(0)) + Decimal(str(x['value'])), stmt.caption('toplam_varliklar')))} olurdu."
                                if x.get("sayilmaz") else f"Beyan formunda ticari alacaklar için bir yer yok; {_EK_SONUC}"))
                continue
            if x.get("soz") in ("esit", "kur_faiz"):
                why = (f"raporun faiz geliri satırındaki tutar ({x['alinti']}, sayfa {x['aciklama_sayfa']}), bu tarafın adıyla yazılı tutara liraya kadar eşit (sayfa {x['aciklama2_sayfa']})"
                       if x["soz"] == "esit" else f"rapor aynı tarafla faizi ve kur farkını tek tutar olarak yazıyor, faizi ayırmıyor (sayfa {x['aciklama_sayfa']})")
                parts.append(f"{where} «{x['label']}» için {amount} ticari olmayan alacak gösteriyor; {why}. Beyan formunda «diğer alacaklar» için bir yer yok; {_EK_SONUC}")
                continue
            who = "rapor" if x.get("soz") in ("rapor", "tahakkuk", "satis_bedeli") else f"dipnot {note_refs_tr(clean_note_ref(x['aciklama_dipnot']))}" if x.get("aciklama_dipnot") else ""
            parts.append((f"Bilanço (sayfa {x['sayfa']}) ilişkili taraflardan {amount} diğer alacak gösteriyor; {who} {says}. "
                          if x.get("aciklama_dipnot") else f"{where} ilişkili taraflardan {amount} ticari olmayan alacak gösteriyor; {who} {says}. "
                          if x.get("soz") in ("tahakkuk", "satis_bedeli") else f"{where} «{x['label']}» için {amount} ticari ve diğer alacak gösteriyor ve {says}. " if x.get("soz") == "fatura"
                          else f"{where} ilişkili taraflara verilmiş {amount} gösteriyor ve {says}. ") +
                         f"Beyan formunda «diğer alacaklar» için bir yer yok; {_EK_SONUC}")
        elif x["kural"] in ("satis_amacli_borc", "satis_amacli_varlik"):
            line = "yükümlülüklerin" if kind == "borc" else "varlıkların"
            named = "; ".join(f"{p['etiket']} {format_amount_tr(Decimal(str(p['tutar'])), stmt.unit)}" for p in x["parcalar"])
            total = f" (toplam {amount})" if len(x["parcalar"]) > 1 else ""
            parts.append(f"{where} bilançodaki satış amaçlı {line} içinde şu satırları gösteriyor: {named}{total}. Beyan formunda satış "
                         f"amaçlı {line} ayrı bir yeri yok; {_EK_SONUC}")
        elif x["kural"] == "adsiz_yukumluluk":
            parts.append(f"Bilanço (sayfa {x['sayfa']}) yükümlülüklerin arasında «{x['label']}» adıyla {amount} tutarında bir satır gösteriyor. "
                         f"Satırın ne olduğu yazılı değil, dipnotu da yok; {_EK_SONUC}")
        elif x["kural"] == "donem_ici_netlesme":
            place = where if x.get("dipnot") else f"Finansal tablo (sayfa {x['sayfa']})"
            son = "üst sınırın payına ve paydasına geri eklendi, alt sınırın payına girmedi."
            if x.get("yol") == "iki_rapor":
                ay = _ay_adi(int(x["once_donem"][5:7]))
                parts.append(f"{place} «{x['label']}» satırında, {ay} raporunun (sayfa {x['once_sayfa']}) ilk yarı için yazdığı gelirin "
                             f"{amount} tutarındaki bölümü aynı tutarda bir giderle birlikte düşülmüş. Tutar {son}")
                continue
            if x.get("yol") == "form":
                dokuz, ilk = (format_amount_tr(Decimal(str(x[k])), stmt.unit) for k in ("dokuz_ay", "ilk_yari"))
                parts.append(f"{place} «{x['label']}» satırını dokuz ayda {dokuz} yazıyor; şirketin {_form_donemi(x['form_donem'])} "
                             f"formunda ilk yarı için {ilk} vardı. Aradan eksilen {amount} {son}")
                continue
            parts.append(f"{place} «{x['label']}» satırını son üç ayda eksi {amount} gösteriyor; dokuz aylık tutar, ilk yarıda yazılan "
                         "geliri bu kadar küçültüyor. Tutar üst sınırın payına ve paydasına geri eklendi, alt sınırın payına girmedi.")
        elif x["kural"] == "finansman_kurulusuna_borc" and x.get("tur"):
            what = {"akreditif": "akreditif borcu", "banka_akreditifi": "bankalara akreditif borcu",
                    "tedarikci_finansmani": "tedarikçi finansmanı borcu"}[x["tur"]]
            parts.append(f"{where} ticari borçların {amount} tutarındaki bölümünün {what} olduğunu yazıyor. Beyan formunda "
                         f"ticari borçların ayrı bir yeri yok; {_EK_SONUC}")
        elif x["kural"] == "faizli_ticari_borc" and x.get("tur") == "cari_hesap":       # DGATE 30.09.2026 Not 37 p42
            parts.append(f"{where} ticari borçların {amount} tutarındaki bölümünün cari hesapta durduğunu ve cari hesaplara faiz "
                         f"işletildiğini yazıyor. Beyan formunda ticari borçların ayrı bir yeri yok; {_EK_SONUC}")
        elif x["kural"] == "faizli_ticari_borc" and x.get("oran"):
            parts.append(f"{where} ticari borçların {amount} tutarındaki bölümünün yıllık {x['oran']} faiz taşıdığını yazıyor. Beyan "
                         f"formunda ticari borçların ayrı bir yeri yok; {_EK_SONUC}")
        elif x["kural"] == "faizi_sahipsiz_ticari_borc":
            paid = format_amount_tr(Decimal(str(x["faiz_gideri"])), stmt.unit)
            parts.append(f"{where} «{x['label']}» satırında {amount} ticari borç gösteriyor. Şirket aynı ilişkili tarafa {paid} {'adat' if x.get('adat') else 'faiz'} "
                         f"gideri yazıyor (sayfa {x['faiz_sayfa']}), hangi borca ait olduğunu yazmıyor; {_EK_SONUC}")
        elif x["kural"] == "ticari_borctaki_faiz":
            parts.append(f"{where} ticari borçların içinde «{x['label']}» adıyla {amount} gösteriyor; bu, şirketin başkasına ödeyeceği faizdir. "
                         f"Beyan formunda ticari borçların ayrı bir yeri yok; {_EK_SONUC}")
        elif x["kural"] == "finansman_kurulusuna_borc":
            parts.append(f"{where} ticari borçların {amount} tutarındaki bölümünün finansman kuruluşlarına borç olduğunu "
                         f"yazıyor. Faiz taşıyıp taşımadığı yazılı değil; {_EK_SONUC}")
        elif x["kural"] == "faizli_ticari_borc":
            parts.append(f"{where} ticari borçların {amount} tutarındaki bölümü için vadesine göre faiz ödendiğini yazıyor. "
                         f"Ne kadarının faiz taşıdığı yazılı değil; {_EK_SONUC}")
        else:
            noted, counted = (format_amount_tr(Decimal(str(x[k])), stmt.unit) for k in ("dipnottaki", "tablodaki"))
            parts.append(f"{where} {noted} adat geliri yazıyor, tablodaki finansman gelirleri satırının tamamı {counted}. "
                         f"Aradaki {amount} için iki yer birbirini tutmuyor; {_EK_SONUC}")
    return " ".join(parts)


_BOLUM_ADI = {"kv": "kısa vadeli", "uv": "uzun vadeli"}


def bolum_sentence(stmt: ParsedStatement) -> str:
    """What the section check found in the company's own balance sheet (ir/bolumler.py): a line it left out, a subtotal its
    breakdown contradicts, a large liability no page explains. Nothing is measured by it."""
    parts = []
    for x in stmt.bolum_notlari:
        amount = format_amount_tr(Decimal(str(x["tutar"])), stmt.unit)
        if x["tur"] == "eksik_satir":
            parts.append(f"Şirketin bilançosunda {_BOLUM_ADI[x['bolum']]} yükümlülük satırlarının toplamı, basılı toplamdan {amount} eksik (sayfa {x['bilanco_sayfa']}). "
                         f"Raporun kendi satırları (sayfa {x['sayfa']}) eksik tutarın «{x['ad']}» olduğunu gösteriyor; bu bir borçlanma değildir ve orana girmedi.")
        elif x["tur"] == "yanlis_ara_toplam":
            parts.append(f"Şirketin bilançosundaki «{x['ad']}» ara toplamı ({amount}) kendi dökümünün toplamını ({format_amount_tr(Decimal(str(x['yerine'])), stmt.unit)}) "
                         f"vermiyor; bölümün toplamı dökümle tutuyor (sayfa {x['sayfa']}). Borç satırları bundan etkilenmiyor.")
        else:
            parts.append(f"Bilançoda «{x['ad']}» adıyla {amount} duruyor (sayfa {x['sayfa']}); bu, toplam varlıkların yüzde {format_pct_tr(Decimal(str(x['pay'])))} kadarı. "
                         "Rapor bu satırın içinde ne olduğunu yazmıyor. Beyan formu bu satırı borçlar arasında saymadığı için tutar orana girmedi.")
    return " ".join(parts)


@dataclass(frozen=True)
class Sinir:
    """The two lines of one screen's answer, from the rule file: its threshold and the edge of the tolerance band
    (rulesets/tkbb_current.yaml screens[].threshold, grace_band). No figure of the method stands in this file."""

    esik: Decimal
    bant: Decimal | None

    @classmethod
    def of(cls, ruleset: Ruleset, screen: Screen) -> "Sinir":
        return cls(screen.threshold_pct, ruleset.grace_limit_pct(screen))

    @property
    def hepsi(self) -> tuple[Decimal, ...]:
        return (self.esik,) if self.bant is None else (self.esik, self.bant)


def sinir_tr(value: Decimal) -> str:
    """«36,3», «5»: a line of the rule file as the page writes it."""
    return format(value.normalize(), "f").replace(".", ",")


_AY_DA = ("Ocak'ta", "Şubat'ta", "Mart'ta", "Nisan'da", "Mayıs'ta", "Haziran'da", "Temmuz'da", "Ağustos'ta", "Eylül'de",
          "Ekim'de", "Kasım'da", "Aralık'ta")


def _ay_adi(ay: int) -> str:
    return _AY_DA[ay - 1].split("'")[0].lower()


def _form_donemi(form: Mapping[str, Any] | str) -> str:
    """«2026/6A» → «haziran dönemine ait», «2026/04-09» → «eylül dönemine ait», «2025/Yıllık» → «2025 yılına ait»; a company whose year does not
    end in December: the day of the form's figures (``form_gunu``, MERKO)."""
    if not isinstance(form, str) and form.get("form_gunu"):
        return f"{form['form_gunu']} tarihli"
    period = form if isinstance(form, str) else str(form["form_donem"])
    m = re.fullmatch(r"(\d{4})/(?:\d{2}-)?0?(\d{1,2})A?", period)
    if m and 1 <= int(m.group(2)) <= 12:
        return _ay_adi(int(m.group(2))) + " dönemine ait"
    return f"{period.split('/')[0]} yılına ait"


# proven debt that is no loan of a bank: a participation loan cannot be among it
_KREDI_DEGIL = re.compile(r"tahvil|\bbono|ihraç|borçlanma arac|borçlanma sened|menkul|faktoring|factoring|türev|kredi kart|kira sertifika|sukuk")
# … and a row whose name says nothing while its class does (ALVES 30.09.2026 Not 5 p. 22: «Diğer Uzun Vadeli Borçlanmaların Kısa Vadeli Kısımları» is the
# balance sheet's «İhraç Edilmiş Borçlanma Araçları», p. 3)
_KREDI_DEGIL_KURAL = frozenset({"tahvil_bono", "turev", "faktoring", "kredi_karti_borc", "kira_sertifikasi"})
_BORCLANMA_KALEMI = re.compile(r"borclanma|banka_kredi|finansal_borc|diger_finansal|^dfy")


def ispatli_krediler(ev: ScreenEvidence | None) -> Decimal:
    """The part of the proven debt that is loans: the note rows under the borrowing captions, without bonds, bills, factoring and cards."""
    return _exact_sum((r.value for key, c in (ev.captions.items() if ev is not None else ()) if c.usable and _BORCLANMA_KALEMI.search(key)
                       for r in c.rows if r.category == "faiz" and r.rule_id not in _KREDI_DEGIL_KURAL and not _KREDI_DEGIL.search(normalise_label(r.label))), "ispatlı krediler")


# the statement's general heading for whatever a company issued; «tahvil», «bono» and «eurobond» name an instrument and stay proven
_GENEL_IHRAC = re.compile(r"ihraç|çıkarılmış|borçlanma arac|borçlanma sened|menkul")
_ADLI_IHRAC = re.compile(r"tahvil|\bbono|eurobond")


def ispatli_ihraclar(ev: ScreenEvidence | None) -> Decimal:
    """The proven debt under a general name of issue («İhraç edilmiş borçlanma araçları»), where the note names no lease certificate in a row
    of its own: which part of it are the certificates the company declares is then written nowhere (EKGYO 30.09.2026 Not 5 p. 20)."""
    rows = [r for key, c in (ev.captions.items() if ev is not None else ()) if c.usable and _BORCLANMA_KALEMI.search(key) for r in c.rows if r.value]
    if any(r.rule_id == "kira_sertifikasi" or re.search(r"kira sertifika|sukuk", normalise_label(r.label)) for r in rows):
        return Decimal(0)
    ad = {id(r): normalise_label(" ".join([r.label, *re.findall(r"«([^»]+)»", str((r.talimat or {}).get("karar") or ""))])) for r in rows}   # with the balance sheet's own name for it (ALVES)
    return _exact_sum((r.value for r in rows if r.category == "faiz" and _GENEL_IHRAC.search(ad[id(r)]) and not _ADLI_IHRAC.search(ad[id(r)])), "ispatlı ihraçlar")


def _beyan_kira_sertifikasi(stmt: ParsedStatement, lower: Decimal, ihrac: Decimal) -> tuple[Decimal, Decimal, str]:
    """(lower bound, what came off, the sentence): lease certificates the company declares in row J-3 while the note writes one general name for
    everything it issued. The same rule as for row J-2 (tkbb_current.yaml rate_rule.beyan, 24.12.2026)."""
    b = stmt.beyan_j3
    off = min(Decimal(b["value"]), ihrac, lower) if b else Decimal(0)
    if off <= 0:
        return lower, Decimal(0), ""
    before = round_pct(lower, stmt.caption("toplam_varliklar"))
    return lower - off, off, (
        f"Şirket {_form_donemi(b)} formunda {format_amount_tr(Decimal(b['value']), stmt.unit)} kira sertifikası beyan ediyor. Dipnot ihraç edilen "
        f"araçların ne kadarının kira sertifikası olduğunu yazmıyor; tutar alt sınırdan düşüldü, üst sınırda kaldı. Düşülmeseydi alt sınır yüzde {format_pct_tr(before)} olurdu.")


_ALT_SONUC = "Tutar alt sınırdan düşüldü, üst sınırda kaldı."
# what the note itself calls interest-free, murabaha or owed to participation banks on the balance sheet's own date is no open question: it leaves
# both ends (decision of 24.12.2026 11:02; TUPRS p. 21 and 22, BETAE p. 32)
IKI_UCTAN = ("faizsiz_kredi", "murabaha", "katilim_kredisi")


def _borc_adi(ad: str) -> str:
    """a row the note names by its currency alone («TL», «PKR»: KOPOL p. 33, ZOREN p. 33) is not a name a reader understands beside an amount"""
    return f"{ad} cinsinden borç" if re.fullmatch(r"TL|TRY|[A-Z]{3}|Avro|Euro|ABD Doları", ad) else ad


def _alt_dusumler(stmt: ParsedStatement, lower: Decimal, krediler: Decimal) -> tuple[Decimal, Decimal, list[dict[str, Any]], str]:
    """(lower bound, proven loans left, what came off, the sentences): the amounts inside priced loans that the note itself takes out of the
    proof (ir/talimat.py ``AltDusum``, ``OranTablosu``; rulesets/tkbb_current.yaml rate_rule, 24.12.2026)."""
    off, parts = [], []
    for x in stmt.alt_dusumler:
        said, iki = Decimal(x["value"]), x["tur"] in IKI_UCTAN
        value = max(min(said, krediler), Decimal(0))
        if value <= 0 and not iki:
            continue
        lower, krediler = lower - value, krediler - value
        off.append({"tur": x["tur"], "tutar": value, "sayfa": x["sayfa"], "ad": x["ad"], **({"ust": said} if iki else {})})
        if x.get("sayfa_sozu"):                         # said below, once the lower end is known (:func:`sayfa_sozu_sentence`)
            continue
        amount = format_amount_tr(said, stmt.unit)
        if iki:
            what = {"faizsiz_kredi": "içinde {} tutarında faizsiz kredi bulunduğunu yazıyor", "murabaha": "içinde {} tutarında murabaha finansmanı bulunduğunu yazıyor",
                    "katilim_kredisi": "{} tutarındaki bölümünün katılım bankalarına borç olduğunu yazıyor"}[x["tur"]].format(amount)
            parts.append(f"Dipnot {'finansal yükümlülüklerin' if x['tur'] == 'katilim_kredisi' else 'kredilerin'} {what} (sayfa {x['sayfa']}). Bu borç faiz taşımaz (Rehber 6.2); oranın iki ucundan da düşüldü.")
            continue
        if x["tur"] == "oransiz_kredi":
            parts.append(f"Dipnotun faiz oranı yazmadığı tutar (sayfa {x['sayfa']}): {_borc_adi(x['ad'])}, {amount}. {_ALT_SONUC}")
        elif x["tur"] == "murabaha_alindi":
            parts.append(f"Dipnot {x['tarih']} tarihinde {x['yazili']} tutarında murabaha finansmanı alındığını yazıyor (sayfa {x['sayfa']}), bilanço günündeki "
                         f"bakiyesini yazmıyor. TL karşılığını, {amount}, raporun yazdığı kurla (sayfa {x['kur_sayfa']}) Sağlama hesapladı. {_ALT_SONUC}")
        elif x["tur"] == "faizsiz_banka":
            parts.append(f"Dipnotta borcun {amount} tutarındaki bölümünün alacaklısı «{x['ad']}» (sayfa {x['sayfa']}); bu banka kendi sayfasında "
                         f"faizsiz ilkelerle çalıştığını yazıyor. {_ALT_SONUC}")
        else:                                           # an amount beside the loans (KOPOL p. 45: an export commitment to a participation bank)
            parts.append(f"Dipnot kredilerin {amount} tutarındaki bölümü için «{x['ad']}» diyor (sayfa {x['sayfa']}). {_ALT_SONUC}")
    return lower, krediler, off, " ".join(parts)


def _beyan_dusumu(stmt: ParsedStatement, lower: Decimal, upper: Decimal, krediler: Decimal, sinir: Sinir) -> tuple[Decimal, str]:
    """The lower bound of the debt screen without the participation loans the
    company itself declares, and the sentence that says so (rulesets/
    tkbb_current.yaml rate_rule.beyan). Since 24.12.2026 the declared amount comes off for every company, whether it moves a
    line of the answer or not: BORSK's note prices 876.522.646 TL of loans at «faiz oranı %27-%28» and its form of the same
    day declares the same amount, to the lira, as participation-bank loans. A note's rate alone does not say who lent.
    Never more than the proven loans: bonds, bills and derivatives stay proven."""
    b = stmt.beyan_dusumu or stmt.beyan_j2
    if not b or krediler <= 0:
        return lower, ""
    assets = stmt.caption("toplam_varliklar")
    declared = Decimal(b["value"])
    off = min(declared, krediler)
    after, before = round_pct(lower - off, assets), round_pct(lower, assets)
    crossed = [line for line in sinir.hepsi if after <= line < before]
    _yil, ay, gun = (int(x) for x in str(stmt.period_end).split("-"))
    said = f"{_form_donemi(b)} formunda {format_amount_tr(declared, stmt.unit)}"
    if b.get("adsiz"):                                  # row J-4 without a word on what it is (OZYSR 2026/6A: 1.000.000.000)
        return lower - off, (
            f"Şirket {said} tutarında borcu, ne olduğunu yazmadan, katılım finansı ilkelerine uygun sayıyor; dipnot ise kredilerin tamamına faiz oranı "
            f"yazıyor. Form ile dipnot çeliştiği için tutar alt sınırdan düşüldü, üst sınırda kaldı. Düşülmeseydi alt sınır yüzde {format_pct_tr(before)} olurdu.")
    if not crossed:
        whole = "Bu tutar, alt sınırdaki kredilerin tamamını karşılıyor; o krediler" if declared >= krediler else "Dipnot hangi kredinin katılım bankasından alındığını yazmıyor; tutar"
        return lower - off, (f"Şirket {said} katılım bankası kredisi beyan ediyor. {whole} alt sınırdan düşüldü, üst sınırda kaldı. "
                             f"Düşülmeseydi alt sınır yüzde {format_pct_tr(before)} olurdu.")

    def span(x: Decimal, y: Decimal) -> str:
        return f"yüzde {format_pct_tr(x)}" + (f"–{format_pct_tr(y)}" if y != x else "")

    # where the line still lies between the two ends once the declared loans are out, the answer hangs on the undecided amounts too (HEKTS 36,3; SMRTG 33)
    kalan = round_pct(upper - declared, assets)
    ayrica = " ve belirsiz sayılan öteki tutarlara" if after <= crossed[0] < kalan else ""
    form = f"şirketin {said} katılım bankası kredisine{ayrica} bağlı.".replace(" formunda ", " formunda beyan ettiği ", 1)
    if after > sinir.esik:
        head = f"Borç oranı iki durumda da yüzde {sinir_tr(sinir.esik)} eşiğinin üzerinde; yüzde {sinir_tr(crossed[0])} sınırını aşıp aşmadığı, {form}"
    else:
        head = f"Borç oranının yüzde {sinir_tr(sinir.esik)} eşiğini aşıp aşmadığı, {form}"
    return lower - off, (
        f"{head} Bu krediler {gun} {_AY_DA[ay - 1]} aynı tutarda duruyorsa oran {span(after, kalan)}, "
        f"dipnotun faiz oranı yazdığı kredilerin tamamı faizliyse {span(before, round_pct(upper, assets))}.")


# an income row that is net by its own printed name («…, net», «Reeskont geliri, gideri net»)
# («gerçeğe uygun değer farkı kâr/zarara yansıtılan» is the name of an asset class, no net row: MOGAN, OYAKC, PATEK, VAKKO)
_NET_ETIKET = re.compile(r"\bnet\b|gelir\w*\s*[/,]\s*\(?\s*gider|\(gider\w*\)\s*/\s*gelir")
_NET_YAKIN = Decimal(1)          # within this many points under the threshold the page also says what would carry the ratio over it


def net_satir_sentence(stmt: ParsedStatement, ev: ScreenEvidence | None, upper: Decimal, esik: Decimal) -> str:
    """AMB-12, 24.12.2026: a note row that is net by its own label and is not proven
    permissible is counted with its net amount, and the page says so (twelve
    records of 30.09.2026; MAVI Not 18 p36 also names what its result hangs on)."""
    notlar = ev.captions if ev is not None else {}
    names = [r.label for c in notlar.values() if c.usable for r in c.rows
             if r.category != "uygun" and r.value and _NET_ETIKET.search(normalise_label(r.label))]
    # the statement's own line, where no note opens it
    names += [ad for k, ad in stmt.gelir_adlari.items() if stmt.captions.get(k, Decimal(0)) > 0
              and not (k in notlar and notlar[k].usable) and _NET_ETIKET.search(normalise_label(ad))]
    names = list(dict.fromkeys(names))
    if not names:
        return ""
    what = " ve ".join(filter(None, [", ".join(f"«{n}»" for n in names[:-1]), f"«{names[-1]}»"]))
    said = (f"Şirket {what} satır{'ını' if len(names) == 1 else 'larını'} net yazıyor; brüt tutar raporda yok, üst sınır net tutarla "
            "hesaplandı.")
    total = toplam_gelir(stmt)
    if total > 0 and esik - _NET_YAKIN <= upper / total * 100 < esik:
        gider = ((total * esik / 100 - upper) / (1 - esik / 100)).to_integral_value()
        said += f" Netleşen gider {format_amount_tr(gider, stmt.unit)} tutarını aşıyorsa oran yüzde {sinir_tr(esik)} eşiğini geçer."
    return said


_ORAN_NOTU_NEDEN = {
    "tutar_yok": "Dipnot bu oranın hangi tutara ait olduğunu yazmıyor",
    "maliyet": "Dipnot buna «maliyet» diyor, «faiz oranı» demiyor",
    "katilim_adi": "Aynı dipnot kredi veren bankaların arasında katılım bankalarını da sayıyor, tutarlarını ayırmıyor",
}


def oran_notu_sentence(stmt: ParsedStatement, lower: Decimal, upper: Decimal) -> str:
    """The note prints a rate for loans that are not in the lower bound, and why it does not
    prove them (ir/talimat.py ``OranNotu``; tkbb_current.yaml rate_rule, 24.12.2026)."""
    x = stmt.oran_notu
    if not x or lower >= upper:
        return ""
    son = "alt sınıra girmeyen krediler bu yüzden yalnız üst sınırda sayıldı." if lower > 0 else "bu krediler bu yüzden yalnız üst sınırda sayıldı."
    ayni = "".join(f", «{q['metin']}»" for q in x.get("ek") or () if q["sayfa"] == x["sayfa"])       # DCTTR p. 32: the table's euro row and its dollar row
    return f"Dipnot krediler için bir oran yazıyor (sayfa {x['sayfa']}): «{x['metin']}»{ayni}. {_ORAN_NOTU_NEDEN[x['neden']]}; {son}"


def celiski_sentence(stmt: ParsedStatement, ev: ScreenEvidence | None, lower: Decimal, upper: Decimal, payda: Decimal) -> str:
    """A decided row that another sentence of the same note names otherwise (LKMNH Not 4 p28: «Vadeli Katılım Hesabı»,
    «vadeli mevduatların … faiz oranı %37»; MCARD Not 5 p31). The class follows the row's own name (the decision of
    24.12.2026); the page quotes the other sentence and says what the end would be without it."""
    parts, grup = [], {}
    for c in ev.captions.values() if ev is not None else ():
        for r in c.rows if c.usable else ():
            x = (r.talimat or {}).get("celiski")
            if x:                    # the rows one sentence speaks of together stand under the note's own total (TTKOM p27: «Toplam ihraç edilmiş kira sertifikaları»)
                grup.setdefault((x["sayfa"], x["metin"], x.get("ad") or r.label, r.category == "uygun"), []).append(r.value)
    for (sayfa, metin, ad, uygun), degerler in grup.items():
        tutar = sum(degerler, Decimal(0))
        son = round_pct(upper + tutar if uygun else max(lower - tutar, Decimal(0)), payda)
        parts.append(f"«{ad}» satırı ({format_amount_tr(tutar, stmt.unit)}) kendi adına göre {'uygun' if uygun else 'mahzurlu'} sayıldı. "
                     f"Aynı dipnot bu tutarı başka bir adla da anıyor (sayfa {sayfa}): «{metin}». Satır belirsiz sayılsaydı oran "
                     f"{'en çok' if uygun else 'en az'} yüzde {format_pct_tr(son)} olurdu.")
    return " ".join(parts)


def yasal_sentence(stmt: ParsedStatement, ev: ScreenEvidence | None) -> str:
    """An interest-bearing deposit a law obliges the company to hold (TUPRS p. 20 and 29, KCHOL p. 34 and 52): the page names the law in the
    report's words and quotes the guide's own sentence, because without it the reader sees an interest account counted as permissible."""
    return " ".join(f"«{r.label}» ({format_amount_tr(r.value, stmt.unit)}) uygun sayıldı: {(r.talimat or {})['karar']}. Rehber 5.2 bunu şöyle yazıyor: «{r.alinti.rstrip('.')}»."
                    for c in (ev.captions.values() if ev is not None else ()) if c.usable for r in c.rows if r.alinti and (r.talimat or {}).get("karar"))


def temettu_sentence(stmt: ParsedStatement, ev: ScreenEvidence | None) -> str:
    """A payable the statement does not call a dividend, proven one by its amount: declared less paid, to the lira (BIMAS p. 4, 6, 7, 41;
    the decision of 24.12.2026). The reader gets the subtraction and the pages."""
    parts = []
    for c in ev.captions.values() if ev is not None else ():
        for r in c.rows if c.usable else ():
            x = (r.talimat or {}).get("temettu")
            if x:
                a, b, d = (format_amount_tr(Decimal(v), stmt.unit) for v in (x["ilan"], x["odenen"], r.value))
                parts.append(f"«{r.label}» satırındaki {d} ödenmemiş temettü taksitidir: ilan edilen {a}, ödenen {b} "
                             f"(sayfa {x['sayfalar'][0]} ve {x['sayfalar'][1]}); taksitin ödenmediğini dipnot yazıyor (sayfa {x['sayfalar'][2]}). "
                             "Temettü borcu kredi değildir, düşüldü.")
    return " ".join(parts)


def ticari_faiz_sentence(stmt: ParsedStatement, upper: Decimal, esik: Decimal) -> str:
    """SANKO 30.09.2026 (decision of 24.12.2026): an interest expense on trade that the statement ties to no debt.
    The figures stay; the page names the expense and what the ratio would at most be."""
    x = stmt.ticari_faiz
    if not x:
        return ""
    en_cok = round_pct(upper + Decimal(x["ticari_borc"]), stmt.caption("toplam_varliklar"))
    son = "; sonuç değişmezdi" if en_cok <= esik else ""
    return (f"Rapor ticari işlemler için {format_amount_tr(Decimal(x['gider']), stmt.unit)} «{x['metin']}» gideri yazıyor "
            f"(dipnot {x['dipnot']}, sayfa {x['sayfa']}), hangi borca ait olduğunu yazmıyor. Ticari borçların tamamı faizli "
            f"sayılsaydı oran en çok yüzde {format_pct_tr(en_cok)} olurdu{son}.")


def oranli_belirsiz_sentence(stmt: ParsedStatement, ev: ScreenEvidence | None) -> str:
    """Loan rows printed with an interest rate that stay undecided all the same, because the
    note itself names interest-free or murabaha money inside them (TUPRS 30.09.2026 Not 6
    p21 and p22). The reason is the instruction's own (``karar``), with its page."""
    rows = [r for c in (ev.captions.values() if ev is not None else ()) if c.usable for r in c.rows
            if r.category == "belirsiz" and r.rate and (r.talimat or {}).get("karar") and not (r.talimat or {}).get("soyle")]
    return " ".join(f"«{r.label}» satırı ({format_amount_tr(r.value, stmt.unit)}) faiz oranıyla yazılı, yine de belirsiz sayıldı: "
                    f"{r.talimat['karar']}; faizli bölümün tutarı ayrı yazılı değil." for r in rows if r.talimat)


def soylenen_sentence(stmt: ParsedStatement, ev: ScreenEvidence | None, lower: Decimal, payda: Decimal) -> str:
    """An undecided row two places name differently: the company's form against its report (ARENA, RGYAS), or two pages of one report
    (TKNSA). The page gives the reason and the end the other reading would have."""
    rows = [r for c in (ev.captions.values() if ev is not None else ()) if c.usable for r in c.rows if r.category == "belirsiz" and (r.talimat or {}).get("soyle")]
    ad = lambda r: re.sub(r"\s*\((?:\d|\*)+\)$", "", r.label)  # noqa: E731        # without its note mark: «… A.Ş. (1)» would end a sentence
    return " ".join(f"«{ad(r)}» ({format_amount_tr(r.value, stmt.unit)}) belirsiz sayıldı: {(r.talimat or {})['karar']}. "
                    f"İspatlı sayılsaydı alt sınır yüzde {format_pct_tr(round_pct(lower + r.value, payda))} olurdu." for r in rows)


def sayfa_sozu_sentence(stmt: ParsedStatement, ev: ScreenEvidence | None, lower: Decimal, payda: Decimal, dusenler: list[dict[str, Any]], sinir: Sinir) -> str:
    """The sentence approved with a ruling (ir/talimat.py ``_sayfa_sozu``): its words come from the instruction, its amount and the lower end the other reading
    would give are computed here. Rows that carry the same words are one amount (GLYHO p. 32: the current and the non-current part of one concession debt). A
    sentence that says the result would not change is refused when it would."""
    grup: dict[tuple[str, str], Decimal] = {}
    for c in ev.captions.values() if ev is not None else ():
        for r in c.rows if c.usable else ():
            if (r.talimat or {}).get("sayfa_sozu"):
                key = (r.talimat["sayfa_sozu"], r.category)
                grup[key] = grup.get(key, Decimal(0)) + r.value
    for x, d in ((x, d) for x in stmt.alt_dusumler if x.get("sayfa_sozu") for d in dusenler if (d["tur"], d["ad"]) == (x["tur"], x["ad"])):
        grup[(x["sayfa_sozu"], "belirsiz")] = d["tutar"]
    parts = []
    for (metin, sinif), tutar in grup.items():
        oteki = round_pct(max(lower - tutar if sinif == "faiz" else lower + tutar, Decimal(0)), payda)
        if "sonuç değişmezdi" in metin and any((oteki > s) != (round_pct(lower, payda) > s) for s in sinir.hepsi):
            raise DipnotError(f"{stmt.ticker}: the approved sentence says the result would not change, and it would ({oteki})")
        parts.append(metin.replace("{tutar}", format_amount_tr(tutar, stmt.unit)).replace("{oteki_alt}", format_pct_tr(oteki)))
    return " ".join(parts)


def baska_tutar_sentence(stmt: ParsedStatement, ev: ScreenEvidence | None, lower: Decimal, payda: Decimal) -> str:
    """A proven debt for which the same report prints a smaller amount elsewhere (DOGUB p. 30 and 47)."""
    parts = []
    for r in (r for c in (ev.captions.values() if ev is not None else ()) if c.usable for r in c.rows if r.category == "faiz" and (r.talimat or {}).get("baska_tutar")):
        x = (r.talimat or {})["baska_tutar"]
        fark = r.value - Decimal(str(x["tutar"]))
        parts.append(f"«{r.label}» satırı {format_amount_tr(r.value, stmt.unit)}; raporun faiz tablosu bu borç için {format_amount_tr(Decimal(str(x['tutar'])), stmt.unit)} yazıyor (sayfa {x['sayfa']}). "
                     f"Aradaki {format_amount_tr(fark, stmt.unit)} sayılmasaydı alt sınır yüzde {format_pct_tr(round_pct(lower - fark, payda))} olurdu.")
    return " ".join(parts)


def finans_borclari_sentence(stmt: ParsedStatement, ev: ScreenEvidence | None, upper: Decimal) -> str:
    """What the group's own bank or finance companies owe (deposits, repo): the form lists the line among the suspect ones, no rule says which of it is
    proven, and it stays open for everybody (KCHOL Not 14 p. 46, SAHOL; decision of 24.12.2026). The page names it: it can be most of the upper end."""
    tutar = stmt.caption("finans_sektoru_borclar")
    if tutar <= 0 or (ev is not None and "finans_sektoru_borclar" in ev.captions and ev.captions["finans_sektoru_borclar"].usable):
        return ""
    dipnot = f", dipnot {stmt.finans_borclari_dipnot}" if stmt.finans_borclari_dipnot else ""
    return (f"Finans sektörü faaliyetlerinden borçlar ({format_amount_tr(tutar, stmt.unit)}{dipnot}) yalnız üst sınırda sayıldı; ne kadarının faiz taşıdığı bu ölçümde ispatlı sayılmadı."
            + (" Üst sınırın en büyük bölümü bu tutardır." if tutar * 2 > upper else ""))


_TALIMAT_SONUC = "Program her tutarı talimatın gösterdiği satırdan aldı ve belgenin iki ayrı okumasıyla karşılaştırdı."
_GOZ_SENTENCE = ("Belge taranmış sayfalardan oluşuyor, metin katmanı yok. Tutarları sayfa görüntüsünden iki ayrı yapay zekâ "
                 "okuması aldı; iki okuma eşit, toplamlar tabloyla tutuyor.")


def talimat_sentence(stmt: ParsedStatement, ev: ScreenEvidence | None, kind: str) -> str:
    """Which places of this ratio a written reading instruction read (ir/talimat.py):
    the notes with their pages, and the statement's own lines of this screen."""
    named: dict[str, set[int]] = {}
    oranlar: set[int] = set()          # where the printed rate that proves a loan stands, when not beside its amount
    eye = ayri = False
    keys = {"gelir": GELIR_SUSPECTS + ("hasilat", "ozkaynak_yontemi_kar_zarar"), "varlik": VARLIK_SUSPECTS + ("toplam_varliklar",),
            "borc": BORC_SUSPECTS}[kind]
    codes = {c for k in keys for c in _parser_codes(k)}
    mark = stmt.okuma_talimati or {}
    if codes & set(mark.get("kalemler") or []):
        named.setdefault("finansal tablo", set()).update(mark.get("sayfalar") or [])
        eye = bool(mark.get("goz_ile"))
    for c in (ev.captions.values() if ev is not None else ()):
        rows = [r for r in c.rows if r.talimat is not None] if c.usable else []
        if rows:
            for r in rows:
                t = r.talimat or {}
                yer = f"{'gelir tablosu' if kind == 'gelir' else 'bilanço'}" if r.bilanco else row_source_tr(c, r, kind)
                named.setdefault(yer, set()).update(p for p in (t.get("sayfa"),) if isinstance(p, int))
                if isinstance(t.get("aciklama_sayfa"), int) and r.bilanco:
                    named.setdefault(c.label, set()).add(t["aciklama_sayfa"])      # the note's sentence that names the amount (EBEBK Not 13 p23)
                if isinstance(t.get("oran_sayfa"), int):
                    oranlar.add(t["oran_sayfa"])
                    ayri = ayri or t["oran_sayfa"] != t.get("sayfa")
            eye = eye or any(r.talimat.get("sutun") == "goz" for r in rows if r.talimat)
    for x in stmt.ek_suphe:
        if x.get("ekran") == kind:
            named.setdefault(f"Dipnot {note_refs_tr(clean_note_ref(x['dipnot']))}" if x.get("dipnot") else "finansal tablo", set()).add(x["sayfa"])
    if not named:
        return ""
    if eye:
        return _GOZ_SENTENCE
    places = ", ".join(f"{label} (sayfa {', '.join(str(p) for p in sorted(pages))})" if pages else label for label, pages in named.items())
    oran = f" Kredileri faizli saydıran oranların yazdığı yer: sayfa {', '.join(str(p) for p in sorted(oranlar))}." if ayri else ""      # all of them, once one stands apart (SARKY p30 and 31)
    return f"Bu belge için yazılmış okuma talimatıyla okunan yerler: {places}.{oran} {_TALIMAT_SONUC}"


def _numerator_gelir(stmt: ParsedStatement, ev: ScreenEvidence | None, tam: bool, sinir: Sinir) -> _Numerator:
    b = _use_adjustment(stmt, "B")
    d = _use_adjustment(stmt, "D")
    c_sum = gelir_c_sum(stmt)
    # «tam alındı» and «4C tarafı için oran üst sınırdır» claim a complete read
    # of the income statement; an unproven read says only READ_PENDING_SENTENCE
    parts = ["Şüpheli gelir kalemleri (4C) kamuya açık tablodan tam alındı."] if tam else []
    net_sentence = net_gross_sentence(ev, stmt.unit)
    if net_sentence:
        parts.append(net_sentence)
    bound_4c = " 4C tarafı için oran üst sınırdır." if tam else " " + READ_PENDING_SENTENCE
    notes_adj = _dipnot_adjustment("D", ev) if d.defaulted else None
    if notes_adj is not None:
        d = _AdjUse(total=notes_adj.total, defaulted=False, exhaustive=False, basis="dipnot")
    _check_within("4D", d.total, c_sum, "4C")
    ek = stmt.ek_suphe_toplami("gelir")
    upper = b.total + c_sum - d.total + ek
    if ek:
        parts.append(ek_suphe_sentence(stmt, "gelir"))
    if d.defaulted:
        parts.append("İspat edilebilir uygun gelir indirimi (4D) bilinmiyor ve 0 alındı." + bound_4c)
    elif not d.exhaustive:
        parts.append(
            "4D dipnotlardan ispatlanabilen kadarıyla düşüldü. Ayrıştırılamayan "
            "kalemler ihtiyat gereği payın içinde kaldı." + bound_4c
        )
        if notes_adj is None and ev is not None and ev.proven_clean > 0:
            parts.append("Tabloda 4D bloğu bulunduğu için dipnot indirimi ayrıca uygulanmadı.")
    else:
        parts.append("4D eksiksiz beyan edildi." + ("" if tam else " " + READ_PENDING_SENTENCE))
    if b.defaulted:
        parts.append(
            "Faaliyet bazlı mahzurlu gelirler (4B) finansal tablolarda yer almaz; "
            "yalnız şirketin KAP'ta yayımlanan KAFİF beyanında bulunur. Bu ölçümde "
            "bu bileşen 0 alındı; beyan varsa kayıtta bağlantısıyla ayrıca gösterilir."
        )
    elif b.total == 0:
        parts.append(f"4B = 0 ({b.basis})." if b.basis else "4B beyanı 0.")
    else:
        parts.append("4B beyan edilen tutarıyla eklendi.")
    # lower bound: what is PROVEN impure (4B only when declared; C side from the
    # exhaustive block or from the notes' faiz rows)
    b_known = Decimal(0) if b.defaulted else b.total
    if d.exhaustive:
        lower_c = c_sum - d.total
    elif ev is not None and ev.has_usable:
        lower_c = ev.proven_impure
    else:
        lower_c = Decimal(0)
    lower = min(b_known + lower_c, upper)
    sentence = _dipnot_sentences(ev, stmt.unit, exact=d.exhaustive, tam=tam)
    if sentence:
        parts.append(sentence)
    for extra in (net_satir_sentence(stmt, ev, upper, sinir.esik), talimat_sentence(stmt, ev, "gelir")):
        if extra:
            parts.append(extra)
    bounded = (not d.exhaustive) or (not b.exhaustive) or ek > 0
    comps = {
        **({"ek_suphe": ek} if ek else {}),
        "B_toplam": b.total, "C_toplam": c_sum, "D_toplam": d.total, "D_dayanak": d.basis,
        "alt_sinir_pay": lower,
        "ozkaynak_kar_zarar_kural": "zarar → 0 (Rehber 4.3)",
    }
    return _Numerator(
        upper=upper, lower=lower, bounded=bounded, note=" ".join(parts), comps=comps,
        dipnot=_dipnot_block(ev, upper - lower, stmt.unit, _NO_NOTES),
    )


# The face «Türev Araçlar» line in the lower bound (fix round 04.11.2026, 9A
# adjudication P1). AMB-18: «Alt sınır, tablodan ve toplamı kalemle birebir
# tutan dipnotlardan … faiz içerdiği kesin olan satırların toplamıdır»; the
# lexicon's rule «turev» (gelir_kalemleri.yaml, category faiz, screens gelir,
# varlik, borc) proves a derivatives line impure by its name, with the basis
# clause it gives per screen (5.1 varlık, 6.1 borç; pinned by a test). The face
# caption is its own 5F / 6I line, never a row of the notes the lower bound
# already counts, so nothing is counted twice.
FACE_DERIVATIVE_CAPTION = {"varlik": "turev_araclar_varlik", "borc": "turev_araclar_yukumluluk"}
FACE_DERIVATIVE_CLAUSE = {"varlik": "5.1", "borc": "6.1"}


def _face_derivatives(stmt: ParsedStatement, kind: str) -> Decimal:
    # a listed screen keeps its published lower bound until the rest of its
    # correction is reproduced and confirmed (engine/bekletme.py, the two-reader rule)
    if bekletme.held(stmt.ticker, bekletme.statement_sha256(stmt), kind, "turev_alt_sinir"):
        return Decimal(0)
    value = stmt.captions.get(FACE_DERIVATIVE_CAPTION[kind], Decimal(0))
    return value if value > 0 else Decimal(0)


def face_derivative_sentence(total: Decimal, unit: str | None, kind: str) -> str:
    return (f"Tablodaki türev araçlar satırı {format_amount_tr(total, unit)} ispatlı mahzurlu "
            f"(Rehber {FACE_DERIVATIVE_CLAUSE[kind]}); alt sınıra eklendi.")


def _numerator_varlik_tkbb(stmt: ParsedStatement, ev: ScreenEvidence | None, tam: bool, sinir: Sinir) -> _Numerator:
    g = _use_adjustment(stmt, "G")
    f_sum = varlik_f_sum(stmt)
    notes_adj = _dipnot_adjustment("G", ev) if g.defaulted else None
    if notes_adj is not None:
        g = _AdjUse(total=notes_adj.total, defaulted=False, exhaustive=False, basis="dipnot")
    _check_within("5G", g.total, f_sum, "5F")
    ek = stmt.ek_suphe_toplami("varlik")
    upper = f_sum - g.total + ek
    bounded, note = _bound_note("varlik", {"5G": g}, tam)
    bounded = bounded or ek > 0
    if notes_adj is None and ev is not None and ev.proven_clean > 0 and not g.defaulted:
        note += " Tabloda 5G bloğu bulunduğu için dipnot indirimi ayrıca uygulanmadı."
    # lower bound: the exact side, else the best PROVEN-impure evidence — the
    # notes' faiz rows and/or the hand-transcribed dipnot breakdown (vadeli
    # mevduat + faiz tahakkuku + faizli menkul, Rehber 5.1); both are valid lower
    # bounds, so the larger one is taken
    bd = stmt.breakdowns
    lower_bd = Decimal(0)
    if bd.has_nakit:
        lower_bd = ((bd.vadeli_mevduat or Decimal(0)) + (bd.faiz_gelir_tahakkuku or Decimal(0))
                    + (bd.faizli_menkul_kiymetler or Decimal(0)))
    lower_ev = ev.proven_impure if ev is not None and ev.has_usable else Decimal(0)
    face_turev = _face_derivatives(stmt, "varlik")
    if g.exhaustive:
        lower = upper
    else:
        lower = min(max(lower_ev, lower_bd) + face_turev, upper)
    sentence = _dipnot_sentences(ev, stmt.unit, exact=g.exhaustive or lower_bd > 0 or face_turev > 0, tam=tam)
    if sentence:
        note += " " + sentence
    if not g.exhaustive and lower_bd > 0 and lower_bd >= lower_ev:
        note += (
            f" Dipnot nakit dökümü: vadeli mevduat, faiz tahakkuku ve faizli menkul kıymet "
            f"toplamı {format_amount_tr(lower_bd, stmt.unit)} ispatlı mahzurlu (Rehber 5.1); "
            # the face derivatives add to it: the breakdown is then a part of the bound
            + ("alt sınıra eklendi." if face_turev > 0 else "alt sınır bu tutardır.")
        )
    if not g.exhaustive and face_turev > 0:
        note += " " + face_derivative_sentence(face_turev, stmt.unit, "varlik")
    for extra in (ek_suphe_sentence(stmt, "varlik", upper), celiski_sentence(stmt, ev, lower, upper, stmt.caption("toplam_varliklar")),
                  yasal_sentence(stmt, ev), talimat_sentence(stmt, ev, "varlik")):
        if extra:
            note += " " + extra
    comps = {**({"ek_suphe": ek} if ek else {}),
             "F_toplam": f_sum, "G_toplam": g.total, "G_dayanak": g.basis, "alt_sinir_pay": lower,
             "alt_sinir_dipnot_dokumu": lower_bd, "alt_sinir_turev_bilanco": face_turev}
    return _Numerator(
        upper=upper, lower=lower, bounded=bounded, note=note, comps=comps,
        dipnot=_dipnot_block(ev, upper - lower, stmt.unit, _NO_NOTES),
    )


def _proven_deduction_sentence(total: Decimal, ev: ScreenEvidence | None, unit: str | None) -> str:
    """The note-proven part of the 6J deduction of an extended borç numerator,
    named by its sources («Dipnot 6»): it comes first, apart from the
    assumption the added rows rest on (recheck 17.10.2026, finding E)."""
    labels: list[str] = []
    if ev is not None:
        labels = list(dict.fromkeys(row_source_tr(c, r, ev.kind) for c in ev.usable_captions
                                    for r in c.rows if c.label and r.category == "uygun" and r.value > 0))
    source = f"; kaynak: {'; '.join(labels)}" if labels else ""
    return f"Uygun olduğu ispatlanan {format_amount_tr(total, unit)} borç payından düşüldü (6J{source})."


def _instrument_sentences(ev: ScreenEvidence | None, unit: str | None) -> list[str]:
    """A row the lexicon decided from its own footnote names nothing on the
    page; the note says what the deducted amount is (LKMNH 30.06.2026 note 6:
    «Kısa vadeli diğer finansmanlar*» is the company's kira sertifikası)."""
    out: list[str] = []
    for c in ev.usable_captions if ev is not None else ():
        for r in c.rows:
            name = INSTRUMENT_NAME_TR.get(r.rule_id or "")
            if r.category != "uygun" or r.value <= 0 or name is None or FOOTNOTE_NOTE_TR not in r.note:
                continue
            source = f" (kaynak: {row_source_tr(c, r, ev.kind)})" if c.label and ev is not None else ""
            out.append(f"«{r.label}» satırı ({format_amount_tr(r.value, unit)}) dipnot açıklamasına göre "
                       f"{name}; Rehber 6.2 gereği borç payından düşüldü{source}.")
    return out


@dataclass(frozen=True)
class FaceLeases:
    """The lease liabilities the reader took from the balance sheet that the
    engine deducts under 6J (method version 3, Rehber 6.2): the standalone lease
    rows and the confirmed lease sub-rows of a borrowing caption, except a row
    whose usable note itself proves the caption's lease rows (then the note's
    own rows decide and nothing is counted twice)."""

    total: Decimal = Decimal(0)
    standalone: Decimal = Decimal(0)
    sub_rows: Decimal = Decimal(0)
    pages: tuple[int, ...] = ()
    rows: tuple[dict[str, Any], ...] = ()
    # rows left in the numerator for this deduction: the note proves the lease
    # itself («dipnot»), or the printed cell does not confirm the amount («hucre»)
    kept: tuple[dict[str, Any], ...] = ()

    def kept_total(self, neden: str) -> Decimal:
        return _exact_sum((Decimal(str(r["value"])) for r in self.kept if r.get("neden") == neden),
                          f"kiralama {neden}")


def note_decides_lease(caption_ev: Any, code: str) -> bool:
    """The caption's usable notes decompose the statement row read under
    ``code`` AND themselves prove a lease row permissible (lexicon rule
    ``kiralama_borcu``, Rehber 6.2): the note's own rows then decide the lease
    and the balance-sheet row is not deducted a second time (BIMAS 30.06.2026
    Dipnot 6, USAK Dipnot 4, TEZOL Dipnot 5). A note that covers the row with a
    lump total, maturity buckets or loan rows only decides nothing about the
    lease: the confirmed balance-sheet lease row is deducted (decision 2; KLSER
    30.06.2026 Dipnot 11, AYEN Dipnot 5, SELEC Dipnot 6; fix round 17.10.2026)."""
    if caption_ev is None or not caption_ev.covers(code):
        return False
    return any(r.category == "uygun" and r.rule_id in LEASE_RULE_IDS for r in caption_ev.rows)


def _evidence_of(ev: ScreenEvidence | None, caption: str, code: str) -> Any:
    """The caption's note evidence, or the one instructed note that covers its
    statement row together with another caption's (engine/dipnot._instructed_joint)."""
    if ev is None:
        return None
    return ev.captions.get(caption) or next((c for c in ev.captions.values() if c.covers(code)), None)


def face_leases(stmt: ParsedStatement, ev: ScreenEvidence | None) -> FaceLeases:
    rows: list[dict[str, Any]] = []
    kept: list[dict[str, Any]] = []
    standalone_read = Decimal(0)
    standalone = Decimal(0)
    evidence = (stmt.liability_evidence or {}).get("line_items") or {}
    for key in LEASE_EXTRA_CAPTIONS:
        for section in ("kv", "uv"):
            code = f"{key}_{section}"
            item = evidence.get(code)
            value = Decimal(str(item.get("value"))) if isinstance(item, dict) and item.get("value") is not None else None
            if value is None or value <= 0:
                continue
            standalone_read += value
            row = {"code": code, "caption_text": str(item.get("caption_text") or ""),
                   "value": value, "page": item.get("page"), "kind": "ayri_satir"}
            # a note keyed to the standalone caption that proves the lease has
            # already put it into the note-proven 6J: never deducted twice
            if note_decides_lease(_evidence_of(ev, key, code), code):
                kept.append({**row, "neden": "dipnot"})
                continue
            standalone += value
            rows.append(row)
    # the standalone captions are what 6I sums; the evidence rows must account for them
    if standalone_read != _sum(stmt, LEASE_EXTRA_CAPTIONS):
        raise InconsistentAdjustmentError(
            f"{stmt.ticker}: bilanço kiralama satırları ({standalone_read}) ek kalemlerle "
            f"({_sum(stmt, LEASE_EXTRA_CAPTIONS)}) tutmuyor; indirim yapılmadı, hesap reddedildi.")
    sub_rows = Decimal(0)
    for row in stmt.covered_leases:
        value = Decimal(str(row.get("value")))
        if value <= 0:
            continue
        caption_ev = _evidence_of(ev, str(row.get("caption")), str(row.get("parent_code")))
        if note_decides_lease(caption_ev, str(row.get("parent_code"))):
            # the caption's lease rows were themselves read on the balance sheet (EFOR, PENTA, SOHOE p4): no note breaks them down
            yuzden = all(r.bilanco for r in caption_ev.rows if r.category == "uygun" and r.rule_id in LEASE_RULE_IDS)
            kept.append({**row, "neden": "bilanco" if yuzden else "dipnot"})
            continue
        if not row.get("confirmed"):
            kept.append({**row, "neden": "hucre"})
            continue
        sub_rows += value
        rows.append({"code": row.get("parent_code"), "caption_text": row.get("caption_text"),
                     "value": value, "page": row.get("page"), "kind": "alt_satir"})
    pages = tuple(sorted({int(r["page"]) for r in rows if isinstance(r.get("page"), int)}))
    return FaceLeases(total=standalone + sub_rows, standalone=standalone, sub_rows=sub_rows,
                      pages=pages, rows=tuple(rows), kept=tuple(kept))


def _lease_rows_named(ev: ScreenEvidence | None, face: FaceLeases) -> ScreenEvidence | None:
    """The evidence as the page shows it: note rows that ARE the lease the balance sheet deduction took off are «uygun»
    (Rehber 6.2), not «belirsiz, üst sınırda» (last readers, 24.12.2026: TKNSA's lease table by maturity, SELEC «12 aydan
    fazla», AKYHO, CMBTN, CCOLA's unnamed remainder). Only on a caption whose undecided rows, all of them or exactly one,
    equal the lease rows deducted from it to the unit. Display only: every ratio and bound is computed before."""
    if ev is None or not face.rows:
        return ev
    dusulen: dict[str, Decimal] = {}
    for r in face.rows:
        kod = str(r.get("code") or "")
        ana = next((k for k, v in _IR_PARSER_MAP.items() if kod in v), kod)
        c = ev.captions.get(ana)
        if c is None or not c.usable:                            # one note table over two borrowing lines (CCOLA Not 7)
            ana = next((k for k, x in ev.captions.items() if x.usable and kod in x.joint_captions), ana)
        dusulen[ana] = dusulen.get(ana, Decimal(0)) + Decimal(str(r["value"]))
    captions = dict(ev.captions)
    for ana, tutar in dusulen.items():
        c = captions.get(ana)
        if c is None or not c.usable:
            continue
        acik = [i for i, r in enumerate(c.rows) if r.category == "belirsiz" and r.value != 0]
        tek = [i for i in acik if c.rows[i].value == tutar]
        hedef = acik if acik and sum((c.rows[i].value for i in acik), Decimal(0)) == tutar else tek if len(tek) == 1 else []
        if hedef:
            rows = tuple(replace(r, category="uygun", rule_id="kiralama_borcu", basis_clause="6.2",
                                 note="kiralama_borcu: ispatlı uygun (Rehber 6.2); bilançodaki kiralama satırıyla düşüldü.")
                         if i in hedef else r for i, r in enumerate(c.rows))
            captions[ana] = replace(c, rows=rows, proven_clean=c.proven_clean + tutar)
    return replace(ev, captions=captions)


def _face_lease_sentence(face: FaceLeases, unit: str | None) -> str:
    """The balance-sheet lease deduction, named as the rows deducted: «… kiralama
    satırlarından X …» is true whether X is every lease row the balance sheet
    prints or a part of them (a read not proven complete can miss one, PETKM
    30.06.2026 p5), and the rows a note decides or a cell does not confirm are
    named apart (wording review 17.10.2026: BIMAS, KLSER, PETKM, TEZOL, USAK)."""
    parts: list[str] = []
    if face.total > 0:
        where = f", sayfa {', '.join(str(p) for p in face.pages)}" if face.pages else ""
        parts.append(f"Bilançodaki kiralama satırlarından {format_amount_tr(face.total, unit)} "
                     f"Rehber 6.2 gereği uygun borçtur ve borç payından düşüldü (6J; kaynak: bilanço{where}).")
        by_note = face.kept_total("dipnot")
        if by_note > 0:
            parts.append(f"Bilançodaki öteki kiralama satırları ({format_amount_tr(by_note, unit)}) "
                         "için dipnottaki döküm esas alındı.")
    own = face.kept_total("bilanco")
    if own > 0:
        parts.append(f"Bilançodaki {'öteki ' if face.total > 0 else ''}kiralama satırları ({format_amount_tr(own, unit)}) doğrudan bilançodan "
                     "okundu ve uygun borç sayıldı.")
    by_cell = face.kept_total("hucre")
    if by_cell > 0:
        parts.append(f"Tutarı tablodaki hücreyle doğrulanamayan kiralama satırları "
                     f"({format_amount_tr(by_cell, unit)}) ihtiyaten payda kaldı.")
    return " ".join(parts)


# the parser codes of the separate lines that are not lease captions
_OTHER_EXTRA_CODES = frozenset(f"{key}_{section}" for key in OTHER_EXTRA_LIABILITY_CAPTIONS for section in ("kv", "uv"))


def _separate_line_proven(ev: ScreenEvidence | None) -> tuple[Decimal, Decimal]:
    """(proven uygun, proven faiz) of the separate lines' own notes
    (engine/dipnot.separate_line_evidence): parts of the note-proven 6J and of
    the lower bound like any caption's note rows."""
    if ev is None:
        return Decimal(0), Decimal(0)
    caps = [c for c in ev.usable_captions if c.caption in OTHER_EXTRA_LIABILITY_CAPTIONS]
    return (_exact_sum((c.proven_clean for c in caps), "separate-line clean"),
            _exact_sum((c.proven_impure for c in caps), "separate-line impure"))


def _numerator_borc_tkbb(stmt: ParsedStatement, ev: ScreenEvidence | None, tam: bool, sinir: Sinir) -> _Numerator:
    j = _use_adjustment(stmt, "J")
    i_sum = borc_i_sum(stmt)
    declared = not j.defaulted
    notes_adj = _dipnot_adjustment("J", ev) if not declared else None
    note_j = notes_adj.total if notes_adj is not None else Decimal(0)
    iki_uctan = Decimal(0) if declared else _exact_sum((Decimal(x["value"]) for x in stmt.alt_dusumler if x["tur"] in IKI_UCTAN), "faizsiz krediler")
    note_j += iki_uctan
    # method version 3: the balance-sheet leases are deducted like the leases
    # the notes prove (Rehber 6.2); a declared 6J block of the statement governs
    face = face_leases(stmt, ev) if not declared else FaceLeases()
    if not declared and note_j + face.total > 0:
        basis = " + ".join(b for b, v in (("dipnot", note_j), ("bilanço", face.total)) if v > 0)
        j = _AdjUse(total=note_j + face.total, defaulted=False, exhaustive=False, basis=basis)
    _check_within("6J", j.total, i_sum, "6I")
    ek = stmt.ek_suphe_toplami("borc")
    upper = i_sum - j.total + ek
    other_extras = _sum(stmt, OTHER_EXTRA_LIABILITY_CAPTIONS)
    # the separate lines that are not lease captions («Diğer Finansal
    # Yükümlülükler») stay in 6I as a precaution, except what their own note
    # decides (its uygun rows are part of the note-proven 6J, its faiz rows of
    # the lower bound, engine/dipnot.separate_line_evidence) and the lease
    # sub-lines the balance sheet prints under them (part of the balance-sheet
    # leases): AMB-14, AMB-18 (GMTAS 30.09.2026 Not 5 p25, VBTYZ p5)
    separate_clean, separate_faiz = _separate_line_proven(ev) if not declared else (Decimal(0), Decimal(0))
    separate_face = _exact_sum((Decimal(str(r["value"])) for r in face.rows
                                if r.get("kind") == "alt_satir" and r.get("code") in _OTHER_EXTRA_CODES),
                               f"{stmt.ticker} separate-line leases")
    # the part of those lines nothing decides: the precaution the extension sentences describe
    precaution = other_extras - separate_clean - separate_faiz - separate_face
    comps: dict[str, Any] = {"I_toplam": i_sum, "J_toplam": j.total, "J_dayanak": j.basis,
                             "J_dipnot": note_j, "J_bilanco_kiralama": face.total,
                             "J_bilanco_kiralama_satirlari": [dict(r) for r in face.rows],
                             "J_bilanco_kiralama_dusulmeyen": [dict(r) for r in face.kept],
                             "J_ayri_satir": separate_clean + separate_face,
                             "alt_sinir_ayri_satir": separate_faiz}
    if precaution > 0:
        # the standalone rows that are not leases stay inside 6I as a precaution
        bounded = True
        parts: list[str] = []
        if note_j > 0:
            parts.append(_proven_deduction_sentence(note_j, ev, stmt.unit))
        parts.extend(_instrument_sentences(ev, stmt.unit))
        lease_sentence = _face_lease_sentence(face, stmt.unit)
        if lease_sentence:
            parts.append(lease_sentence)
        parts.append(EXTENSION_ADDED_NOTE.format(tutar=format_amount_tr(precaution, stmt.unit)) + " " + (EXTENSION_BOUND_SENTENCE if tam else READ_PENDING_SENTENCE))
        note = " ".join(parts)
    elif declared and stmt.has_liability_additions:
        bounded = True
        note = DECLARED_EXTENSION_NOTE + " " + (EXTENSION_BOUND_SENTENCE if tam else READ_PENDING_SENTENCE)
        if ev is not None and ev.proven_clean > 0:
            note += " Tabloda 6J bloğu bulunduğu için dipnot indirimi ayrıca uygulanmadı."
    elif declared:
        bounded, note = _bound_note("borc", {"6J": j}, tam)
        if ev is not None and ev.proven_clean > 0:
            note += " Tabloda 6J bloğu bulunduğu için dipnot indirimi ayrıca uygulanmadı."
    else:
        parts = ["Şüpheli borç kalemleri (6I) kamuya açık tablodan tam alındı."] if tam else []
        if note_j > 0:
            parts.append("Düzeltme(ler) 6J dipnotlardan ispatlanabilen kadarıyla düşüldü; ayrıştırılamayan "
                         "kalemler ihtiyat gereği payın içinde bırakıldı.")
            parts.extend(_instrument_sentences(ev, stmt.unit))
        lease_sentence = _face_lease_sentence(face, stmt.unit)
        if lease_sentence:
            parts.append(lease_sentence)
        if note_j == 0:
            parts.append(OTHER_DECLARED_DEDUCTIONS_SENTENCE if face.total > 0 else
                         "Şirketin beyanındaki indirimler (6J) ölçüme alınmaz; mali tablo ve dipnotlardan "
                         "doğrulanamadıkları için 0 alındı.")
        parts.append(BOUND_SENTENCE if tam else READ_PENDING_SENTENCE)
        if note_j == 0:
            parts.append(PARTICIPATION_DEDUCTION_NOTE_AFTER_LEASES if face.total > 0 else PARTICIPATION_DEDUCTION_NOTE)
        bounded, note = True, " ".join(parts)
    if i_sum == 0 and other_extras == 0:
        # a zero suspect side rests entirely on the parser's completeness claim
        note += (
            " Dikkat: 6I şüpheli borç toplamı 0. Raporda borçlanma kalemi "
            "bulunamadı. Sıfır faizli borçlanma nadirdir ve yayın öncesi manuel "
            "doğrulama gerekir."
        )
    if stmt.has_liability_additions:
        bounded = True
        comps.update(_liability_extension_components(stmt))
    # lower bound: the exact side, else the best PROVEN-impure evidence — the
    # notes' faiz rows and/or the hand-transcribed dipnot borrowing breakdown
    # (banka kredileri + ihraç edilmiş tahviller, Rehber 6.1: a bank loan is
    # impure unless it is stated to come from a participation bank)
    bd = stmt.breakdowns
    lower_bd = Decimal(0)
    # the bank-loan half of the breakdown rests on the same reading as the
    # notes' rate rule (a bank loan priced at interest is faiz): it follows the
    # one switch of that owner decision (dipnot.rate_rule_enabled; switched off,
    # a bare bank-loan total stays undecided, AMB-18, and only the bonds count;
    # red team 4.11.2026, U17)
    bank_loans_proven = rate_rule_enabled()
    if bd.has_borclanma:
        lower_bd = ((bd.banka_kredileri or Decimal(0)) if bank_loans_proven else Decimal(0)) \
            + (bd.tahvil_ihraclari or Decimal(0))
    lower_ev = ev.proven_impure if ev is not None and ev.has_usable else Decimal(0)
    face_turev = _face_derivatives(stmt, "borc")
    exhaustive = j.exhaustive and not stmt.has_liability_additions
    if exhaustive:
        lower = upper
    else:
        # the priced rows still hold what the note itself calls interest-free; it leaves them just below (:func:`_alt_dusumler`)
        lower = min(max(lower_ev, lower_bd) + face_turev, upper + iki_uctan)
    krediler = min(ispatli_krediler(ev), lower)
    lower, krediler, dusenler, dusum_note = _alt_dusumler(stmt, lower, krediler)
    ispatli = lower
    lower, beyan_note = _beyan_dusumu(stmt, lower, upper, krediler, sinir)
    kredi_dusumu = ispatli - lower
    lower, sertifika, sertifika_note = _beyan_kira_sertifikasi(stmt, lower, ispatli_ihraclar(ev))
    ev_sayfa = _lease_rows_named(ev, face)
    kiralama: dict[str, Decimal] = {}
    for r in face.rows:
        kiralama[str(r.get("code"))] = kiralama.get(str(r.get("code")), Decimal(0)) + Decimal(str(r["value"]))
    sentence = _dipnot_sentences(ev_sayfa, stmt.unit, exact=lower == upper or lower_bd > 0 or face_turev > 0, tam=tam, kiralama=kiralama)
    if sentence:
        note += " " + sentence
    if lower != upper and lower_bd > 0 and lower_bd >= lower_ev:
        what = "banka kredileri ve ihraç edilmiş tahviller" if bank_loans_proven else "ihraç edilmiş tahviller"
        note += (
            f" Dipnot borçlanma dökümü: {what} toplamı "
            f"{format_amount_tr(lower_bd, stmt.unit)} ispatlı mahzurlu (Rehber 6.1); "
            + ("alt sınıra eklendi." if face_turev > 0 else "alt sınır bu tutardır.")
        )
    if not exhaustive and face_turev > 0:
        note += " " + face_derivative_sentence(face_turev, stmt.unit, "borc")
    for extra in (dusum_note, beyan_note, sertifika_note, oranli_belirsiz_sentence(stmt, ev), soylenen_sentence(stmt, ev, lower, stmt.caption("toplam_varliklar")), celiski_sentence(stmt, ev, lower, upper, stmt.caption("toplam_varliklar")),
                  sayfa_sozu_sentence(stmt, ev, lower, stmt.caption("toplam_varliklar"), dusenler, sinir), baska_tutar_sentence(stmt, ev, lower, stmt.caption("toplam_varliklar")),
                  finans_borclari_sentence(stmt, ev, upper), oran_notu_sentence(stmt, lower, upper), temettu_sentence(stmt, ev), ek_suphe_sentence(stmt, "borc"),
                  ticari_faiz_sentence(stmt, upper, sinir.esik), bolum_sentence(stmt), talimat_sentence(stmt, ev, "borc")):
        if extra:
            note += " " + extra
    if kredi_dusumu or sertifika or dusenler:
        # what the company declares, or the note leaves without a rate, came off the lower bound: «düşülen tutar yoktur» holds for the upper one only
        # (AKSEN, KARSN, SUWEN, ZERGY, AKHAN; blind readers 24.12.2026)
        note = note.replace(PARTICIPATION_DEDUCTION_NOTE_AFTER_LEASES, PARTICIPATION_DEDUCTION_NOTE_AFTER_LEASES.replace("bunlardan düşülen", "üst sınırdan bunlar için düşülen")) \
            .replace(PARTICIPATION_DEDUCTION_NOTE, PARTICIPATION_DEDUCTION_NOTE.replace("düşülen tutar yoktur", "üst sınırdan düşülen tutar yoktur"))
    if ek:
        bounded, comps["ek_suphe"] = True, ek
    if kredi_dusumu:
        comps["alt_sinir_beyan_dusumu"] = kredi_dusumu
    if sertifika:
        comps["alt_sinir_beyan_sertifika"] = sertifika
    if dusenler:
        comps["alt_sinir_dusumleri"] = dusenler
    comps["alt_sinir_pay"] = lower
    comps["alt_sinir_dipnot_dokumu"] = lower_bd
    comps["alt_sinir_turev_bilanco"] = face_turev
    return _Numerator(
        upper=upper, lower=lower, bounded=bounded, note=note, comps=comps,
        dipnot=_dipnot_block(ev_sayfa, upper - lower, stmt.unit, _NO_NOTES),
    )


def _liability_extension_components(stmt: ParsedStatement) -> dict[str, Any]:
    return {
        "I_ek_toplam": _sum(stmt, EXTRA_LIABILITY_CAPTIONS),
        "I_ek_kalemler": {k: stmt.caption(k) for k in EXTRA_LIABILITY_CAPTIONS},
        "I_ek_siniflandirma": "[VARSAYIM] conservative_gross_unadjusted",
        "I_ek_birincil_dayanak": list(LIABILITY_PRIMARY_BASIS),
        "I_ek_kanit": stmt.liability_evidence,
    }


def _numerator_borc_mcap(stmt: ParsedStatement, ev: ScreenEvidence | None, tam: bool, sinir: Sinir) -> _Numerator:
    """Faizli KREDİ+tahvil numerator (BMD 6.1-b-i-A / AAOIFI 3/4/2): leasing
    excluded per each ruleset's own v0 implementation note. Dipnot-row evidence is
    not consumed here: exactness comes from the ``breakdowns`` block; a fallback
    upper bound carries a lower bound of 0."""
    bd = stmt.breakdowns
    if stmt.has_liability_additions:
        # A separate bank/bond breakdown has no proof that it includes or
        # excludes the new presentation components. Use the reconciled gross
        # side once, without manufacturing a lease deduction or double count.
        i_sum = borc_i_sum(stmt)
        ek = _liability_extension_components(stmt)
        comps = {"I_toplam": i_sum, "kiralama_dusuldu": Decimal(0), **ek}
        said = EXTENSION_ADDED_NOTE.format(tutar=format_amount_tr(ek["I_ek_toplam"], stmt.unit)) + " " + EXTENSION_BOUND_SENTENCE
        return _Numerator(i_sum, Decimal(0), True, said, comps,
                          empty_dipnot_block(i_sum, stmt.unit, _NO_NOTES_MCAP))
    if bd.has_borclanma:
        pay = (bd.banka_kredileri or Decimal(0)) + (bd.tahvil_ihraclari or Decimal(0))
        note = (
            "Faizli krediler = banka kredileri + ihraç edilmiş faizli tahviller "
            "(dipnot dökümünden). Kiralama borçları ruleset'in kendi v0 notu "
            "gereği hariç."
        )
        comps = {
            "banka_kredileri": bd.banka_kredileri,
            "tahvil_ihraclari": bd.tahvil_ihraclari,
            "kiralama_haric": bd.kiralama_borclari,
        }
        return _Numerator(pay, pay, False, note, comps,
                          empty_dipnot_block(Decimal(0), stmt.unit, _NO_NOTES_MCAP))
    # fallback: honest upper bound from the 6I side
    kiralama = bd.kiralama_borclari or Decimal(0)
    i_sum = borc_i_sum(stmt)
    pay = i_sum - kiralama
    note = (
        "Dipnot borçlanma dökümü yok. 6I şüpheli borç toplamından bilinen "
        "kiralama borçları düşüldü. Türev ve diğer borçlar gibi kredi olmayan "
        "kalemleri de içerdiği için oran üst sınırdır."
    )
    return _Numerator(pay, Decimal(0), True, note, {"I_toplam": i_sum, "kiralama_dusuldu": kiralama},
                      empty_dipnot_block(pay, stmt.unit, _NO_NOTES_MCAP))


def _numerator_varlik_mcap(stmt: ParsedStatement, ev: ScreenEvidence | None, tam: bool, sinir: Sinir) -> _Numerator:
    """Faiz getirili nakit + menkul kıymetler (BMD 6.1-b-i-B / AAOIFI 3/4/3)."""
    bd = stmt.breakdowns
    if bd.has_nakit:
        menkul = bd.faizli_menkul_kiymetler or Decimal(0)
        pay = (bd.vadeli_mevduat or Decimal(0)) + (bd.faiz_gelir_tahakkuku or Decimal(0)) + menkul
        note = (
            "Faiz getirili nakit, dipnot dökümünden vadeli mevduat, faiz "
            "tahakkukları ve ispatlanmış faizli menkul kıymetler toplamı olarak "
            "alındı. Faiz getirdiği ispatlanamayan ortaklık payları sürüm 0 "
            "gereği hariç tutuldu."
        )
        comps = {
            "vadeli_mevduat": bd.vadeli_mevduat,
            "faiz_tahakkuku": bd.faiz_gelir_tahakkuku,
            "faizli_menkul": menkul,
        }
        return _Numerator(pay, pay, False, note, comps,
                          empty_dipnot_block(Decimal(0), stmt.unit, _NO_NOTES_MCAP))
    pay = stmt.caption("nakit_ve_nakit_benzerleri") + stmt.caption("finansal_yatirimlar")
    note = (
        "Dipnot nakit dökümü yok. Nakit ve nakit benzerleri ile finansal "
        "yatırımların tamamı alındı (vadesiz mevduat ve kasa dahil). Oran üst "
        "sınırdır."
    )
    comps = {
        "nakit_ve_benzerleri": stmt.caption("nakit_ve_nakit_benzerleri"),
        "finansal_yatirimlar": stmt.caption("finansal_yatirimlar"),
    }
    return _Numerator(pay, Decimal(0), True, note, comps,
                      empty_dipnot_block(pay, stmt.unit, _NO_NOTES_MCAP))


# --------------------------------------------------------------------------- #
# denominators
# --------------------------------------------------------------------------- #
def _denominator(
    stmt: ParsedStatement, screen: Screen, market_cap: MarketCap | None
) -> tuple[Decimal, dict[str, Any]]:
    if screen.denominator_kind == "total_income":
        den = toplam_gelir(stmt)
        info: dict[str, Any] = {"kaynak": "4E = Hasılat + 4C kalemleri"}
        geri = stmt.donem_ici_toplami()
        if geri:
            den += geri
            info["donem_ici_netlesme"] = geri
    elif screen.denominator_kind == "total_assets":
        den = stmt.caption("toplam_varliklar")
        info = {"kaynak": "5H Toplam Varlıklar"}
    elif screen.denominator_kind == "market_cap":
        if market_cap is None:
            raise MarketCapError(
                f"screen {screen.id!r} ({stmt.ticker}) piyasa değeri paydası ister; "
                "kaynaklı market_cap girdisi verilmedi, hesap yapılmadı"
            )
        if market_cap.unit != stmt.unit:
            raise MarketCapError(
                f"unit mismatch: statement {stmt.unit!r} vs market cap "
                f"{market_cap.unit!r}, aynı birim şart"
            )
        den = market_cap.value
        info = {"kaynak": "piyasa değeri", "dayanak": market_cap.basis_note,
                "pd_kaynak": market_cap.source}
    else:  # pragma: no cover — loader guarantees membership
        raise MarketCapError(f"unknown denominator kind {screen.denominator_kind!r}")
    if den <= 0:
        raise ZeroDenominatorError(
            f"{stmt.ticker} {stmt.label} screen {screen.id!r}: payda "
            f"({screen.denominator_kind}) = {den}, oran tanımsız. Sayı üretilmedi."
        )
    return den, info


_NUMERATORS = {
    ("gelir", "total_income"): _numerator_gelir,
    ("varlik", "total_assets"): _numerator_varlik_tkbb,
    ("borc", "total_assets"): _numerator_borc_tkbb,
    ("varlik", "market_cap"): _numerator_varlik_mcap,
    ("borc", "market_cap"): _numerator_borc_mcap,
}


def _passes(value_pct: Decimal, screen: Screen) -> bool:
    thr = screen.threshold_pct
    return value_pct <= thr if screen.comparator == "<=" else value_pct < thr


def decide_interval(
    lower_pct: Decimal, upper_pct: Decimal, screen: Screen, ruleset: Ruleset
) -> tuple[str, str, str]:
    """(status, band_state, certainty) for the judged pair (see module docstring)."""
    thr = screen.threshold_pct
    grace_limit = ruleset.grace_limit_pct(screen)
    if _passes(upper_pct, screen):
        near = upper_pct > thr * _NEAR_BAND
        return ("yakin", "yaklasiyor", CERTAINTY_KESIN) if near else ("uygun", "uygun", CERTAINTY_KESIN)
    lower_breaches = not _passes(lower_pct, screen)
    if grace_limit is None:
        if lower_breaches:
            return ("degil", "asim", CERTAINTY_KESIN)
        return ("beyana_bagli", "beyana_bagli", CERTAINTY_BEYAN)
    if lower_pct > grace_limit:
        return ("degil", "asim_bant_ustu", CERTAINTY_KESIN)
    if lower_breaches:
        if upper_pct <= grace_limit:
            return ("yakin", "asim_bant_ici", CERTAINTY_KESIN)
        return ("beyana_bagli", "asim_kesin_bant_belirsiz", CERTAINTY_BEYAN)
    return ("beyana_bagli", "beyana_bagli", CERTAINTY_BEYAN)


def _decide(value_pct: Decimal, screen: Screen, ruleset: Ruleset) -> tuple[str, str]:
    """Single-value decision (lower == upper) — kept for callers of the v0 API."""
    status, band_state, _ = decide_interval(value_pct, value_pct, screen, ruleset)
    return status, band_state


def _interval_sentence(lower_pct: Decimal, upper_pct: Decimal, certainty: str, tam: bool = True) -> str:
    """The measured interval in words. On a screen whose read is not proven
    complete (engine/okuma.py) the sentence speaks of the items read only and
    claims neither a bound nor a result: the interval is that of the read, not
    a claim about every item the statement prints (BASGZ 30.06.2026 varlık
    beside a 5F caption the read left out; recheck 17.10.2026, finding A). It
    sets the interval beside neither the threshold nor the band: on such a
    screen the page prints the figures read and the re-read, no verdict
    (owner's decision 3, 17.10.2026; HEKTS, SASA, KLSER and KMPUR, whose notes
    price their loans at interest, read «eşik bu aralığın içinde» before)."""
    if not tam:
        if lower_pct == upper_pct:
            return f"Okunan kalemlerle ölçülen oran yüzde {format_pct_tr(upper_pct)}."
        return (f"Okunan kalemlerle ölçülen aralık yüzde {format_pct_tr(lower_pct)} ile "
                f"{format_pct_tr(upper_pct)} arasında.")
    if lower_pct == upper_pct:
        return f"Alt ve üst sınır aynıdır: yüzde {format_pct_tr(upper_pct)}."
    head = f"Oran aralığı yüzde {format_pct_tr(lower_pct)} ile {format_pct_tr(upper_pct)} arasında"
    if certainty == CERTAINTY_BEYAN:
        return head + "; karar şirket beyanına bağlı."
    return head + "; alt ve üst sınır aynı sonucu verir."


def compute_screen(
    stmt: ParsedStatement,
    ruleset: Ruleset,
    kind: str,
    market_cap: MarketCap | None = None,
    dipnot: DipnotEvidence | None = None,
    *,
    tam: bool = True,
) -> ScreenResult:
    screen = ruleset.screens[kind]
    key = (kind, screen.denominator_kind)
    if key not in _NUMERATORS:  # pragma: no cover — loader constrains kinds
        raise MarketCapError(f"no numerator rule for {key}")
    ev = dipnot.for_screen(kind) if dipnot is not None else None
    num = _NUMERATORS[key](stmt, ev, tam, Sinir.of(ruleset, screen))
    den, den_info = _denominator(stmt, screen, market_cap)
    value_pct = round_pct(num.upper, den)
    lower_pct = round_pct(num.lower, den)
    status, band_state, certainty = decide_interval(lower_pct, value_pct, screen, ruleset)
    if not tam and certainty == CERTAINTY_KESIN:
        # the status is that of the items read; it is not claimed as certain
        certainty = CERTAINTY_OKUMA
    grace_limit = ruleset.grace_limit_pct(screen)
    note = num.note
    # the band sentences are verdicts: a screen whose read is not proven complete
    # prints none (owner's decision 3, 17.10.2026; GENKM gelir read «Okunan
    # kalemlerle ispatlanan pay da eşiğin üstünde; … şirket beyanına bağlıdır»)
    if grace_limit is not None and tam:
        # gösterim: sondaki sıfırlar atılır (36.3000 → "36,3"), üs biçimi engellenir
        limit_tr = sinir_tr(grace_limit)
        if band_state == "asim_bant_ici":
            note += (
                f" Eşik aşıldı ancak bant içinde (≤ %{limit_tr}): bir sonraki "
                "dönemsel değerlemeye kadar beklenir (Standart 3.5 / Kural Seti 6.8.f)."
            )
        elif band_state == "asim_kesin_bant_belirsiz":
            note += (
                f" İspatlı alt sınır eşiğin üstündedir; aşımın bant içinde (≤ %{limit_tr}) kalıp "
                "kalmadığı şirket beyanına bağlıdır."
            )
    note += " " + _interval_sentence(lower_pct, value_pct, certainty, tam)
    comps = dict(num.comps)
    comps["payda"] = den_info
    return ScreenResult(
        screen_id=screen.id,
        kind=kind,
        numerator=num.upper,
        denominator=den,
        denominator_kind=screen.denominator_kind,
        ratio=ratio_4dp(num.upper, den),
        value_pct=value_pct,
        threshold_pct=screen.threshold_pct,
        grace_limit_pct=grace_limit,
        comparator=screen.comparator,
        status=status,
        band_state=band_state,
        bounded=num.bounded,
        numerator_note=note,
        components=comps,
        tl_multiplier=stmt.tl_multiplier,
        lower_numerator=num.lower,
        lower_pct=lower_pct,
        certainty=certainty,
        dipnot=num.dipnot,
        okuma_tam=tam,
    )


def rollup_certainty(status: str, screens: Mapping[str, ScreenResult]) -> str:
    """The record's certainty. ``beyana_bagli`` when the roll-up is undecided;
    ``okuma_bekliyor`` whenever the read of any screen is not proven complete:
    the owner's decision of 17.10.2026 («no page says kesin about a record whose
    statement read is not proven complete, until it has been fully re-read»)
    is read per record, so a breach proven on a fully read screen does not make
    the record certain while another screen of the same statement waits for its
    re-read (BINHO 30.06.2026; fix round 17.10.2026, finding KESIN-ON-PENDING).
    Otherwise ``kesin`` when every screen is certain, or when a certain breach
    settles «Eşik aşımı var»."""
    if status == "beyana_bagli":
        return CERTAINTY_BEYAN
    if any(not s.okuma_tam for s in screens.values()):
        return CERTAINTY_OKUMA
    if status == "degil" and any(s.status == "degil" and s.certainty == CERTAINTY_KESIN for s in screens.values()):
        return CERTAINTY_KESIN
    if all(s.certainty == CERTAINTY_KESIN for s in screens.values()):
        return CERTAINTY_KESIN
    return CERTAINTY_OKUMA


def compute_olcum(
    stmt: ParsedStatement,
    ruleset: Ruleset,
    market_cap: MarketCap | None = None,
    dipnot: DipnotEvidence | None = None,
    *,
    okuma_tam: Mapping[str, bool] | None = None,
) -> OlcumResult:
    # AMB-12: the gross income behind a net-only face line, read from its note,
    # is part of the statement the screens measure (engine/dipnot.py)
    if dipnot is not None:
        stmt = dipnot.statement(stmt)
    screens = {
        kind: compute_screen(stmt, ruleset, kind, market_cap, dipnot,
                             tam=True if okuma_tam is None else okuma_tam.get(kind, True))
        for kind in ("gelir", "varlik", "borc")
    }
    status = max((s.status for s in screens.values()), key=STATUS_ORDER.__getitem__)
    failing = tuple(s.screen_id for s in screens.values() if s.status == "degil")
    beyana = tuple(s.screen_id for s in screens.values() if s.status == "beyana_bagli")
    notes: list[str] = []
    # the record notes (kept in the PIT log) state a verdict only for screens
    # whose read is proven complete: a pending screen has none (owner's decision
    # 3, 17.10.2026; GENKM 30.06.2026 gelir stored «İspatlı pay eşiğin üstünde»
    # on a pending read, recheck 17.10.2026, nit 7)
    proven = [s for s in screens.values() if s.okuma_tam]
    if any(s.band_state == "asim_bant_ustu" for s in proven):
        notes.append(
            "Aşım bandın da üstündedir. Bekleme süresi işlemez, uygunluk derhal "
            "kaybedilir (Standart 3.5 Gerekçe; Kural Seti 6.8.f)."
        )
    straddle = tuple(s.screen_id for s in proven if s.band_state == "beyana_bagli")
    band = tuple(s.screen_id for s in proven if s.band_state == "asim_kesin_bant_belirsiz")
    if straddle:
        notes.append(
            "Ölçüm aralığı eşiği iki yanından kapsıyor (" + ", ".join(straddle) + "); "
            "karar şirketin KAP'taki KAFİF beyanına bağlıdır."
        )
    if band:
        # the proven share is above the threshold: only the band is open
        notes.append(
            "İspatlı pay eşiğin üstünde (" + ", ".join(band) + "); aşımın bant içinde kalıp "
            "kalmadığı şirketin KAP'taki KAFİF beyanına bağlıdır."
        )
    if dipnot is not None:
        notes.extend(dipnot.warnings)
    return OlcumResult(
        ticker=stmt.ticker,
        period_end=stmt.period_end,
        period_label=stmt.label,
        ruleset_id=ruleset.ruleset_id,
        method_version=ruleset.method_version,
        computed_at=_now_utc(),
        status=status,
        screens=screens,
        bounded=any(s.bounded for s in screens.values()),
        failing_screens=failing,
        notes=tuple(notes),
        sources=stmt.sources,
        certainty=rollup_certainty(status, screens),
        beyana_bagli_screens=beyana,
    )


def apply_grace_history(previous_breached: bool, current: OlcumResult) -> str:
    """Cross-period grace semantics (Standart 3.5 + Kural Seti 6.8.f).

    ``previous_breached``: did the PREVIOUS dönemsel değerleme carry a CERTAIN
    breach on any screen (band-içi dahil)? If yes and the CURRENT valuation
    breaches any screen by ANY amount, compliance is lost — the one-period wait
    is over. A ``beyana_bagli`` screen is "breach not established": it neither
    starts nor ends the wait. Single-period verdicts alone cannot express this;
    feed it from the PIT store.
    """
    current_breached = any(s.breached for s in current.screens.values())
    if previous_breached and current_breached:
        return "degil"
    return current.status
