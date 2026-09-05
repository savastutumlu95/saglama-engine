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

Denominator families come from the ruleset YAML itself (never guessed):
``total_income`` / ``total_assets`` (TKBB) and ``market_cap`` (BMD legacy §6.1-b-i,
AAOIFI SS-21 3/4/2–3/4/3) — market cap is a source-noted input.

Status vocabulary (voice canon T1): ``uygun`` (Ölçütlere uygun) · ``yakin``
(Eşiğe yakın — covers BOTH the product's approach band [> %90 of the threshold,
a v0 PRODUCT convention, not primary text] AND a within-grace-band breach
[Standart 3.5: eşik + eşiğin %10'u → bir sonraki değerlemeye kadar beklenir]) ·
``degil`` (Ölçütlere uygun değil — band exceeded → derhal, Gerekçe §3).

The one-period-wait semantics (Kural Seti 6.8.f: "Üst üste iki dönemsel
değerlemede de ... aşılması durumunda ... endeksten çıkarılır"; Standart 3.5:
next valuation ANY breach on ANY screen → loss) are cross-period and therefore
live in :func:`apply_grace_history`, fed by the PIT store's previous run.

Decision rounding (v0, documented): the verdict is decided on the SAME 2-decimal
half-up percent the product displays — what you see is what was judged.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from .errors import (
    InconsistentAdjustmentError,
    MarketCapError,
    ZeroDenominatorError,
)
from .rulesets import Ruleset, Screen
from .statements import (
    BORC_SUSPECTS,
    EXTRA_LIABILITY_CAPTIONS,
    GELIR_SUSPECTS,
    LIABILITY_PRIMARY_BASIS,
    VARLIK_SUSPECTS,
    Adjustment,
    MarketCap,
    ParsedStatement,
    _exact_sum,
)

_PCT_2 = Decimal("0.01")
_RATIO_4 = Decimal("0.0001")
_NEAR_BAND = Decimal("0.90")  # product convention: "Eşiğe yakın" > %90 of threshold

STATUS_ORDER = {"uygun": 0, "yakin": 1, "degil": 2}
BREACH_STATES = ("asim_bant_ici", "asim_bant_ustu", "asim")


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
    numerator: Decimal
    denominator: Decimal
    denominator_kind: str
    ratio: Decimal                 # 4dp half-up (fixture convention)
    value_pct: Decimal             # 2dp half-up — the displayed & judged number
    threshold_pct: Decimal
    grace_limit_pct: Decimal | None
    comparator: str
    status: str                    # uygun | yakin | degil
    band_state: str                # uygun | yaklasiyor | asim_bant_ici | asim_bant_ustu | asim
    bounded: bool
    numerator_note: str
    components: dict[str, Any] = field(default_factory=dict)
    # statement unit -> full TL scale (``ParsedStatement.tl_multiplier``);
    # None = unit unknown/conflicting -> TL amounts export as null
    tl_multiplier: Decimal | None = None

    @property
    def breached(self) -> bool:
        return self.band_state in BREACH_STATES

    @property
    def numerator_try(self) -> Decimal | None:
        """Numerator in full Turkish lira (``None`` when the unit is unknown)."""
        return None if self.tl_multiplier is None else self.numerator * self.tl_multiplier

    @property
    def denominator_try(self) -> Decimal | None:
        """Denominator in full Turkish lira (``None`` when the unit is unknown)."""
        return None if self.tl_multiplier is None else self.denominator * self.tl_multiplier

    def to_contract_ratio(self) -> dict[str, Any]:
        """The export contract's per-ratio block.

        ``numerator_try`` / ``denominator_try`` / ``denominator_kind`` are the
        ADDITIVE "sağlama" fields: the schoolbook arithmetic behind ``value_pct``
        (numerator ÷ denominator × 100, rounded half-up to 2 dp).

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
        return {
            "value_pct": float(self.value_pct),
            "threshold_pct": float(self.threshold_pct),
            "grace_pct": float(self.grace_limit_pct) if self.grace_limit_pct is not None else None,
            "numerator_note": self.numerator_note,
            "bounded": self.bounded,
            "numerator_try": float(num_try) if num_try is not None else None,
            "denominator_try": float(den_try) if den_try is not None else None,
            "denominator_kind": self.denominator_kind,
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

    def to_contract_olcum(self) -> dict[str, Any]:
        """The export contract's ``olcum`` block (universe.json companies[])."""
        return {
            "status": self.status,
            "period": self.period_label,
            "period_end": self.period_end,
            "computed_at": self.computed_at,
            "method_version": self.method_version,
            "bounded": self.bounded,
            "ratios": {k: s.to_contract_ratio() for k, s in self.screens.items()},
            "sources": [dict(s) for s in self.sources],
        }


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
            "KAFİF formu girilmemiş/eksik veya mali tablo ilan edilmemiş; "
            "ihtiyat gereği ölçütlere uygun değil sayılır (Kural Seti 6.8.b). "
            "Oran hesaplanmadı — veri yokken sayı üretilmez."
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


def _check_within(code: str, adj_total: Decimal, cap_sum: Decimal, cap_label: str) -> None:
    if adj_total > cap_sum:
        raise InconsistentAdjustmentError(
            f"KAFİF {code} düzeltmesi ({adj_total}) {cap_label} toplamını "
            f"({cap_sum}) aşıyor — form yapısı gereği {code} bu kalemlerin "
            "İÇİNDEN düşülür; girdi tutarsız, hesap reddedildi"
        )


def _bound_note(kind: str, uses: dict[str, _AdjUse]) -> tuple[bool, str]:
    """Bounded flag + honest Turkish note for the SUBTRACTIVE adjustments
    (5G / 6J — and their screens only; gelir builds its own note because 4B's
    direction differs)."""
    defaulted = sorted(c for c, u in uses.items() if u.defaulted)
    partial = sorted(c for c, u in uses.items() if not u.defaulted and not u.exhaustive)
    exact = not defaulted and not partial
    parts: list[str] = []
    if kind == "varlik":
        parts.append("Şüpheli varlık kalemleri (5F) kamuya açık tablodan tam alındı.")
    elif kind == "borc":
        parts.append("Şüpheli borç kalemleri (6I) kamuya açık tablodan tam alındı.")
    if defaulted:
        parts.append(
            f"Şirket beyanına bağlı düzeltme(ler) {', '.join(defaulted)} bilinmiyor; "
            "0 varsayıldı."
        )
    if partial:
        parts.append(
            f"Düzeltme(ler) {', '.join(partial)} dipnotlardan ispatlanabilen kadarıyla "
            "düşüldü; ayrıştırılamayan kalemler ihtiyat gereği payda bırakıldı."
        )
    if exact:
        parts.append("Düzeltmeler eksiksiz beyan edildi; oran bire bir hesaptır.")
    else:
        parts.append("Oran bu nedenle üst sınırdır; gerçek oran bundan yüksek çıkmaz.")
    return (not exact, " ".join(parts))


# --------------------------------------------------------------------------- #
# numerators per (kind, denominator family)
# --------------------------------------------------------------------------- #
def _numerator_gelir(stmt: ParsedStatement) -> tuple[Decimal, bool, str, dict[str, Any]]:
    b = _use_adjustment(stmt, "B")
    d = _use_adjustment(stmt, "D")
    c_sum = gelir_c_sum(stmt)
    _check_within("4D", d.total, c_sum, "4C")
    pay = b.total + c_sum - d.total
    parts = ["Şüpheli gelir kalemleri (4C) kamuya açık tablodan tam alındı."]
    if d.defaulted:
        parts.append(
            "İspat edilebilir uygun-gelir indirimi (4D) bilinmiyor; 0 alındı — "
            "4C tarafı için oran üst sınırdır."
        )
    elif not d.exhaustive:
        parts.append(
            "4D dipnotlardan ispatlanabilen kadarıyla düşüldü; ayrıştırılamayan "
            "kalemler ihtiyat gereği payda kaldı — 4C tarafı için oran üst sınırdır."
        )
    else:
        parts.append("4D eksiksiz beyan edildi.")
    if b.defaulted:
        parts.append(
            "Faaliyet-bazlı mahzurlu gelirler (4B) yalnız şirket beyanından "
            "bilinebilir; beyan yok — bu bileşen 0 alındı, beyan yayımlanırsa "
            "fark yan yana gösterilir."
        )
    elif b.total == 0:
        parts.append(f"4B = 0 ({b.basis})." if b.basis else "4B beyanı 0.")
    else:
        parts.append("4B beyan edilen tutarıyla eklendi.")
    bounded = (not d.exhaustive) or (not b.exhaustive)
    comps = {
        "B_toplam": b.total, "C_toplam": c_sum, "D_toplam": d.total,
        "ozkaynak_kar_zarar_kural": "zarar → 0 (Rehber 4.3)",
    }
    return pay, bounded, " ".join(parts), comps


def _numerator_varlik_tkbb(stmt: ParsedStatement) -> tuple[Decimal, bool, str, dict[str, Any]]:
    g = _use_adjustment(stmt, "G")
    f_sum = varlik_f_sum(stmt)
    _check_within("5G", g.total, f_sum, "5F")
    pay = f_sum - g.total
    bounded, note = _bound_note("varlik", {"5G": g})
    comps = {"F_toplam": f_sum, "G_toplam": g.total}
    return pay, bounded, note, comps


def _numerator_borc_tkbb(stmt: ParsedStatement) -> tuple[Decimal, bool, str, dict[str, Any]]:
    j = _use_adjustment(stmt, "J")
    i_sum = borc_i_sum(stmt)
    _check_within("6J", j.total, i_sum, "6I")
    pay = i_sum - j.total
    bounded, note = _bound_note("borc", {"6J": j})
    if j.defaulted:
        note += (
            " (Katılım bankası kredisi / kira sertifikası ayrımı halka açık "
            "tablodan görünmez; beyan yoksa 0 alınır.)"
        )
    if i_sum == 0:
        # a zero suspect side rests entirely on the parser's completeness claim
        note += (
            " DİKKAT: 6I şüpheli borç toplamı 0 — raporda hiç borçlanma kalemi "
            "bulunamadı; sıfır faizli-borçlanma nadirdir, yayın öncesi el "
            "doğrulaması gerekir."
        )
    comps = {"I_toplam": i_sum, "J_toplam": j.total}
    if stmt.has_liability_additions:
        bounded = True
        note = (
            "Mevcut borç kalemlerine, ana toplamda bulunmadığı bölüm ara toplamıyla "
            "doğrulanan ayrı finansal yükümlülükler bir kez eklendi. "
            f"6J indirimi {j.total} olarak korundu. " + _liability_extension_note()
        )
        comps.update(_liability_extension_components(stmt))
    return pay, bounded, note, comps


def _liability_extension_note() -> str:
    return (
        "[VARSAYIM] Bu ekleme ihtiyatlı sunum normalizasyonudur; kalemlerin faizli "
        "veya katılım ilkelerine aykırı olduğu ispatlanmış değildir. Kiralama "
        "borçları Rehber 6.2'de uygun borçlar arasında sayılır. Bu sınıflama tek "
        "başına otomatik 6J indirimi üretmez; I'ya dahil tutarın indirimi ayrıca "
        "kaynakla doğrulanmalıdır (KAFİF 6I/6J, Rehber 6.1–6.2). Ek kalemler "
        "kullanıldığı için oran üst sınır olarak yayımlanır; eksiksiz J beyanı "
        "da bu sunum varsayımını kesin sınıflamaya dönüştürmez."
    )


def _liability_extension_components(stmt: ParsedStatement) -> dict[str, Any]:
    return {
        "I_ek_toplam": _sum(stmt, EXTRA_LIABILITY_CAPTIONS),
        "I_ek_kalemler": {k: stmt.caption(k) for k in EXTRA_LIABILITY_CAPTIONS},
        "I_ek_siniflandirma": "[VARSAYIM] conservative_gross_unadjusted",
        "I_ek_birincil_dayanak": list(LIABILITY_PRIMARY_BASIS),
        "I_ek_kanit": stmt.liability_evidence,
    }


def _numerator_borc_mcap(stmt: ParsedStatement) -> tuple[Decimal, bool, str, dict[str, Any]]:
    """Faizli KREDİ+tahvil numerator (BMD 6.1-b-i-A / AAOIFI 3/4/2): leasing
    excluded per each ruleset's own v0 implementation note."""
    bd = stmt.breakdowns
    if stmt.has_liability_additions:
        # A separate bank/bond breakdown has no proof that it includes or
        # excludes the new presentation components. Use the reconciled gross
        # side once, without manufacturing a lease deduction or double count.
        i_sum = borc_i_sum(stmt)
        return i_sum, True, _liability_extension_note(), {
            "I_toplam": i_sum, "kiralama_dusuldu": Decimal(0),
            **_liability_extension_components(stmt),
        }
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
        return pay, False, note, comps
    # fallback: honest upper bound from the 6I side
    kiralama = bd.kiralama_borclari or Decimal(0)
    i_sum = borc_i_sum(stmt)
    pay = i_sum - kiralama
    note = (
        "Dipnot borçlanma dökümü yok: 6I şüpheli borç toplamından bilinen "
        "kiralama borçları düşüldü. Türev ve diğer borçlar gibi kredi olmayan "
        "kalemleri de içerir — oran üst sınırdır."
    )
    return pay, True, note, {"I_toplam": i_sum, "kiralama_dusuldu": kiralama}


def _numerator_varlik_mcap(stmt: ParsedStatement) -> tuple[Decimal, bool, str, dict[str, Any]]:
    """Faiz getirili nakit + menkul kıymetler (BMD 6.1-b-i-B / AAOIFI 3/4/3)."""
    bd = stmt.breakdowns
    if bd.has_nakit:
        menkul = bd.faizli_menkul_kiymetler or Decimal(0)
        pay = (bd.vadeli_mevduat or Decimal(0)) + (bd.faiz_gelir_tahakkuku or Decimal(0)) + menkul
        note = (
            "Faiz getirili nakit = vadeli mevduat + faiz tahakkukları "
            "(+ ispatlanmış faizli menkul kıymetler) — dipnot dökümünden. Faiz "
            "getirdiği ispatlanamayan ortaklık payları v0 gereği hariç (duyarlılık "
            "notu ruleset'te)."
        )
        comps = {
            "vadeli_mevduat": bd.vadeli_mevduat,
            "faiz_tahakkuku": bd.faiz_gelir_tahakkuku,
            "faizli_menkul": menkul,
        }
        return pay, False, note, comps
    pay = stmt.caption("nakit_ve_nakit_benzerleri") + stmt.caption("finansal_yatirimlar")
    note = (
        "Dipnot nakit dökümü yok: nakit ve nakit benzerleri + finansal "
        "yatırımların tamamı alındı (vadesiz mevduat ve kasa dahil) — oran üst "
        "sınırdır."
    )
    return pay, True, note, {
        "nakit_ve_benzerleri": stmt.caption("nakit_ve_nakit_benzerleri"),
        "finansal_yatirimlar": stmt.caption("finansal_yatirimlar"),
    }


# --------------------------------------------------------------------------- #
# denominators
# --------------------------------------------------------------------------- #
def _denominator(
    stmt: ParsedStatement, screen: Screen, market_cap: MarketCap | None
) -> tuple[Decimal, dict[str, Any]]:
    if screen.denominator_kind == "total_income":
        den = toplam_gelir(stmt)
        info: dict[str, Any] = {"kaynak": "4E = Hasılat + 4C kalemleri"}
    elif screen.denominator_kind == "total_assets":
        den = stmt.caption("toplam_varliklar")
        info = {"kaynak": "5H Toplam Varlıklar"}
    elif screen.denominator_kind == "market_cap":
        if market_cap is None:
            raise MarketCapError(
                f"screen {screen.id!r} ({stmt.ticker}) piyasa değeri paydası ister; "
                "kaynaklı market_cap girdisi verilmedi — hesap yapılmadı"
            )
        if market_cap.unit != stmt.unit:
            raise MarketCapError(
                f"unit mismatch: statement {stmt.unit!r} vs market cap "
                f"{market_cap.unit!r} — aynı birim şart"
            )
        den = market_cap.value
        info = {"kaynak": "piyasa değeri", "dayanak": market_cap.basis_note,
                "pd_kaynak": market_cap.source}
    else:  # pragma: no cover — loader guarantees membership
        raise MarketCapError(f"unknown denominator kind {screen.denominator_kind!r}")
    if den <= 0:
        raise ZeroDenominatorError(
            f"{stmt.ticker} {stmt.label} screen {screen.id!r}: payda "
            f"({screen.denominator_kind}) = {den} — oran tanımsız; dürüst hata, "
            "sayı üretilmedi"
        )
    return den, info


_NUMERATORS = {
    ("gelir", "total_income"): _numerator_gelir,
    ("varlik", "total_assets"): _numerator_varlik_tkbb,
    ("borc", "total_assets"): _numerator_borc_tkbb,
    ("varlik", "market_cap"): _numerator_varlik_mcap,
    ("borc", "market_cap"): _numerator_borc_mcap,
}


def _decide(value_pct: Decimal, screen: Screen, ruleset: Ruleset) -> tuple[str, str]:
    thr = screen.threshold_pct
    passes = value_pct <= thr if screen.comparator == "<=" else value_pct < thr
    grace_limit = ruleset.grace_limit_pct(screen)
    if passes:
        near = value_pct > thr * _NEAR_BAND
        return ("yakin", "yaklasiyor") if near else ("uygun", "uygun")
    if grace_limit is not None:
        if value_pct <= grace_limit:
            return ("yakin", "asim_bant_ici")
        return ("degil", "asim_bant_ustu")
    return ("degil", "asim")


def compute_screen(
    stmt: ParsedStatement,
    ruleset: Ruleset,
    kind: str,
    market_cap: MarketCap | None = None,
) -> ScreenResult:
    screen = ruleset.screens[kind]
    key = (kind, screen.denominator_kind)
    if key not in _NUMERATORS:  # pragma: no cover — loader constrains kinds
        raise MarketCapError(f"no numerator rule for {key}")
    pay, bounded, note, comps = _NUMERATORS[key](stmt)
    den, den_info = _denominator(stmt, screen, market_cap)
    value_pct = round_pct(pay, den)
    status, band_state = _decide(value_pct, screen, ruleset)
    grace_limit = ruleset.grace_limit_pct(screen)
    if band_state == "asim_bant_ici":
        # gösterim: sondaki sıfırlar atılır (36.3000 → "36,3"), üs biçimi engellenir
        limit_tr = format(grace_limit.normalize(), "f").replace(".", ",")
        note += (
            f" Eşik aşıldı ancak bant içinde (≤ %{limit_tr}): bir sonraki "
            "dönemsel değerlemeye kadar beklenir (Standart 3.5 / Kural Seti 6.8.f)."
        )
    comps = dict(comps)
    comps["payda"] = den_info
    return ScreenResult(
        screen_id=screen.id,
        kind=kind,
        numerator=pay,
        denominator=den,
        denominator_kind=screen.denominator_kind,
        ratio=ratio_4dp(pay, den),
        value_pct=value_pct,
        threshold_pct=screen.threshold_pct,
        grace_limit_pct=grace_limit,
        comparator=screen.comparator,
        status=status,
        band_state=band_state,
        bounded=bounded,
        numerator_note=note,
        components=comps,
        tl_multiplier=stmt.tl_multiplier,
    )


def compute_olcum(
    stmt: ParsedStatement,
    ruleset: Ruleset,
    market_cap: MarketCap | None = None,
) -> OlcumResult:
    screens = {
        kind: compute_screen(stmt, ruleset, kind, market_cap)
        for kind in ("gelir", "varlik", "borc")
    }
    status = max((s.status for s in screens.values()), key=STATUS_ORDER.__getitem__)
    failing = tuple(s.screen_id for s in screens.values() if s.status == "degil")
    notes: list[str] = []
    if any(s.band_state == "asim_bant_ustu" for s in screens.values()):
        notes.append(
            "Aşım bandın da üstünde — bekleme süresi işlemez, uygunluk derhal "
            "kaybedilir (Standart 3.5 Gerekçe; Kural Seti 6.8.f)."
        )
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
    )


def apply_grace_history(previous_breached: bool, current: OlcumResult) -> str:
    """Cross-period grace semantics (Standart 3.5 + Kural Seti 6.8.f).

    ``previous_breached``: did the PREVIOUS dönemsel değerleme carry a breach on
    any screen (band-içi dahil)? If yes and the CURRENT valuation breaches any
    screen by ANY amount, compliance is lost — the one-period wait is over.
    Single-period verdicts alone cannot express this; feed it from the PIT store.
    """
    current_breached = any(s.breached for s in current.screens.values())
    if previous_breached and current_breached:
        return "degil"
    return current.status
