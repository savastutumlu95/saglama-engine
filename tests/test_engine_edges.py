"""Engine edge tests: 6.8.b conservatism, grace boundaries, zero denominators,
inconsistent adjustments, the bounded default, grace history, market-cap guards,
and statement-schema validation."""

from __future__ import annotations
from decimal import Decimal
import pytest
from saglama_engine.engine import (
    InconsistentAdjustmentError,
    MarketCap,
    MarketCapError,
    StatementError,
    ZeroDenominatorError,
    apply_grace_history,
    compute_olcum,
    conservative_missing_verdict,
    load_all,
    parse_statement,
)
from saglama_engine.engine.errors import EngineError
from saglama_engine.engine.statements import REQUIRED_CAPTIONS


@pytest.fixture(scope="module")
def rulesets():
    return load_all()


def mk_stmt(captions_overrides: dict | None = None, **kw) -> dict:
    """Minimal valid statement dict: everything 0 except overrides."""
    captions = {k: 0 for k in REQUIRED_CAPTIONS}
    captions.update({"hasilat": 10000, "toplam_varliklar": 10000})
    captions.update(captions_overrides or {})
    d = {
        "ticker": "TEST",
        "name": "Test A.Ş.",
        "period_end": "2025-12-31",
        "unit": "bin TL",
        "captions": captions,
        "sources": [{"label": "test", "url": "https://example.com", "sha256": "0" * 64,
                     "date": "2025-12-31"}],
    }
    d.update(kw)
    return d


EXACT_ADJUSTMENTS = {
    # exhaustive (empty) declarations: every screen is exact, lower == upper, so
    # the band arithmetic below is judged on a single certain value
    code: {"total": 0, "basis": "beyan", "exhaustive": True} for code in ("B", "D", "G", "J")
}


def mk_exact(captions_overrides: dict | None = None, **kw) -> dict:
    """``mk_stmt`` + exhaustive B/D/G/J = 0 (certain ratios, no interval)."""
    return mk_stmt(captions_overrides, adjustments=EXACT_ADJUSTMENTS, **kw)


# --------------------------------------------------------------------------- #
# missing KAFİF -> conservative degil (Kural Seti 6.8.b)
# --------------------------------------------------------------------------- #
def test_missing_kafif_is_conservative_degil(rulesets):
    v = conservative_missing_verdict(rulesets["tkbb_current"], "xyz", "2025/Yıllık")
    assert v.status == "degil"
    assert v.rule == "kural_seti 6.8.b"
    assert v.ticker == "XYZ"
    assert "muhafazakâr" in v.quote            # the primary text travels with it
    assert "hesaplanmadı" in v.note            # no fabricated ratios
    assert v.method_version == "tkbb_current@2025-08.v3"


# --------------------------------------------------------------------------- #
# grace boundary (Standart 3.5: %36,30 bekler, %36,31 derhal; Gerekçe s.17-18)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "borc_suspect, expected_pct, expected_status, expected_state",
    [
        (2970, "29.70", "uygun", "uygun"),          # tam %90 — bandın DIŞI (kesin büyüktür)
        (2971, "29.71", "yakin", "yaklasiyor"),     # %90'ın hemen üstü
        (3300, "33.00", "yakin", "yaklasiyor"),     # eşiğe eşit — "aşmamalıdır": geçer
        (3301, "33.01", "yakin", "asim_bant_ici"),  # aşım, bant içi → bekleme
        (3630, "36.30", "yakin", "asim_bant_ici"),  # bandın tam sınırı → hâlâ bekleme
        (3631, "36.31", "degil", "asim_bant_ustu"), # bandı aştı → derhal
    ],
)
def test_grace_boundary_tkbb(rulesets, borc_suspect, expected_pct, expected_status, expected_state):
    # exhaustive declarations: the ratio is exact, so the band is judged on one value
    stmt = parse_statement(mk_exact({"kisa_vadeli_borclanmalar": borc_suspect}))
    s = compute_olcum(stmt, rulesets["tkbb_current"]).screens["borc"]
    assert s.value_pct == Decimal(expected_pct)
    assert s.lower_pct == s.value_pct and s.certainty == "kesin"
    assert s.status == expected_status
    assert s.band_state == expected_state


@pytest.mark.parametrize(
    "borc_suspect, expected_pct, expected_status, expected_state",
    [
        (2970, "29.70", "uygun", "uygun"),           # upper bound passes -> certain pass
        (3300, "33.00", "yakin", "yaklasiyor"),      # upper bound at the threshold -> certain
        (3301, "33.01", "beyana_bagli", "beyana_bagli"),  # [0, 33.01] straddles the threshold
        (3631, "36.31", "beyana_bagli", "beyana_bagli"),  # [0, 36.31]: even above the band, unproven
    ],
)
def test_unproven_breach_is_beyana_bagli(rulesets, borc_suspect, expected_pct, expected_status, expected_state):
    """Without a declaration or note evidence 6J is unknown: the lower bound is
    0 and any breach of the UPPER bound alone is 'beyana bağlı', never 'degil'."""
    stmt = parse_statement(mk_stmt({"kisa_vadeli_borclanmalar": borc_suspect}))
    s = compute_olcum(stmt, rulesets["tkbb_current"]).screens["borc"]
    assert s.value_pct == Decimal(expected_pct)
    assert s.lower_pct == Decimal("0.00")
    assert s.status == expected_status
    assert s.band_state == expected_state
    assert s.certainty == ("kesin" if expected_status in ("uygun", "yakin") else "beyana_bagli")


def test_grace_limit_is_exact_decimal_not_float(rulesets):
    # float 33*1.1 = 36.300000000000004 would misjudge the boundary
    rs = rulesets["tkbb_current"]
    assert rs.grace_limit_pct(rs.screens["borc"]) == Decimal("36.30")


def test_bmd_has_no_band_breach_is_immediate(rulesets):
    # dipnot borrowing breakdown -> exact faizli kredi numerator (lower == upper)
    stmt = parse_statement(mk_stmt(
        {"kisa_vadeli_borclanmalar": 3000},
        breakdowns={"borclanmalar": {"banka_kredileri": 3000, "tahvil_ihraclari": 0,
                                     "kiralama_borclari": 0}},
    ))
    mcap = MarketCap(value=Decimal(10000), unit="bin TL", basis_note="test tek nokta")
    s = compute_olcum(stmt, rulesets["bmd_legacy"], market_cap=mcap).screens["borc"]
    # comparator '<': tam eşikte (%30,00) bile GEÇMEZ ve bant yok → derhal degil
    assert s.value_pct == Decimal("30.00") == s.lower_pct
    assert s.status == "degil"
    assert s.band_state == "asim"
    assert s.grace_limit_pct is None


def test_bmd_fallback_upper_bound_without_band_is_beyana_bagli(rulesets):
    # no breakdown: the mcap numerator is an honest upper bound (lower 0) and a
    # band-less regime answers 'beyana_bagli', not an immediate 'degil'
    stmt = parse_statement(mk_stmt({"kisa_vadeli_borclanmalar": 3000}))
    mcap = MarketCap(value=Decimal(10000), unit="bin TL", basis_note="test tek nokta")
    s = compute_olcum(stmt, rulesets["bmd_legacy"], market_cap=mcap).screens["borc"]
    assert s.value_pct == Decimal("30.00") and s.lower_pct == Decimal("0.00")
    assert s.bounded is True
    assert (s.status, s.band_state, s.certainty) == ("beyana_bagli", "beyana_bagli", "beyana_bagli")


# --------------------------------------------------------------------------- #
# zero denominators -> honest error
# --------------------------------------------------------------------------- #
def test_zero_total_assets_raises(rulesets):
    stmt = parse_statement(mk_stmt({"toplam_varliklar": 0}))
    with pytest.raises(ZeroDenominatorError, match="payda"):
        compute_olcum(stmt, rulesets["tkbb_current"])


def test_zero_total_income_raises(rulesets):
    stmt = parse_statement(mk_stmt({"hasilat": 0}))
    with pytest.raises(ZeroDenominatorError, match="oran tanımsız"):
        compute_olcum(stmt, rulesets["tkbb_current"])


# --------------------------------------------------------------------------- #
# inconsistent adjustments
# --------------------------------------------------------------------------- #
def test_adjustment_exceeding_captions_rejected(rulesets):
    d = mk_stmt({"finansman_gelirleri": 100})
    d["adjustments"] = {"D": {"total": 500, "basis": "test"}}
    stmt = parse_statement(d)
    with pytest.raises(InconsistentAdjustmentError, match="4D"):
        compute_olcum(stmt, rulesets["tkbb_current"])


def test_adjustment_items_must_sum_to_total():
    d = mk_stmt()
    d["adjustments"] = {"J": {"total": 100, "basis": "t",
                              "items": [{"label": "x", "value": 60}]}}
    with pytest.raises(StatementError, match="items sum"):
        parse_statement(d)


# --------------------------------------------------------------------------- #
# the BOUNDED default (unknown adjustments -> 0 -> upper bound)
# --------------------------------------------------------------------------- #
def test_defaulted_adjustments_bound_the_ratio(rulesets):
    stmt = parse_statement(mk_stmt({
        "finansman_gelirleri": 500,
        "nakit_ve_nakit_benzerleri": 1000,
        "kisa_vadeli_borclanmalar": 1000,
    }))
    o = compute_olcum(stmt, rulesets["tkbb_current"])
    assert o.bounded is True
    for kind, s in o.screens.items():
        assert s.bounded is True, kind
    # D=G=J=0: numerators are the untouched suspect sums (worst case)
    assert o.screens["gelir"].numerator == Decimal(500)
    assert o.screens["varlik"].numerator == Decimal(1000)
    assert o.screens["borc"].numerator == Decimal(1000)
    assert "üst sınır" in o.screens["varlik"].numerator_note
    assert "üst sınır" in o.screens["borc"].numerator_note
    assert "4B" in o.screens["gelir"].numerator_note   # direction caveat named


def test_exhaustive_adjustments_are_exact_not_bounded(rulesets):
    d = mk_stmt({"finansman_gelirleri": 500, "kisa_vadeli_borclanmalar": 1000})
    d["adjustments"] = {
        "B": {"total": 0, "basis": "beyan", "exhaustive": True},
        "D": {"total": 200, "basis": "beyan", "exhaustive": True},
        "G": {"total": 0, "basis": "beyan", "exhaustive": True},
        "J": {"total": 300, "basis": "beyan", "exhaustive": True},
    }
    o = compute_olcum(parse_statement(d), rulesets["tkbb_current"])
    assert o.bounded is False
    assert o.screens["gelir"].numerator == Decimal(300)   # 500 - 200
    assert o.screens["borc"].numerator == Decimal(700)    # 1000 - 300


# --------------------------------------------------------------------------- #
# özkaynak kuralı (Rehber 4.3): zarar -> 0, kâr -> dahil
# --------------------------------------------------------------------------- #
def test_equity_method_loss_zeroed_profit_counted(rulesets):
    loss = parse_statement(mk_stmt({"ozkaynak_yontemi_kar_zarar": -5000}))
    profit = parse_statement(mk_stmt({"ozkaynak_yontemi_kar_zarar": 5000}))
    s_loss = compute_olcum(loss, rulesets["tkbb_current"]).screens["gelir"]
    s_profit = compute_olcum(profit, rulesets["tkbb_current"]).screens["gelir"]
    assert s_loss.denominator == Decimal(10000)            # zarar toplam gelire girmez
    assert s_profit.denominator == Decimal(15000)
    assert s_profit.components["C_toplam"] == Decimal(5000)


# --------------------------------------------------------------------------- #
# grace history (one-period-wait semantics, Kural Seti 6.8.f)
# --------------------------------------------------------------------------- #
def test_second_consecutive_breach_loses_compliance(rulesets):
    stmt = parse_statement(mk_exact({"kisa_vadeli_borclanmalar": 3350}))  # %33,50 bant içi, kesin
    cur = compute_olcum(stmt, rulesets["tkbb_current"])
    assert cur.status == "yakin"                       # tek dönem: bekleme
    assert apply_grace_history(previous_breached=True, current=cur) == "degil"
    assert apply_grace_history(previous_breached=False, current=cur) == "yakin"


def test_grace_history_beyana_bagli_is_breach_not_established(rulesets):
    # [0, 33.50]: the breach is not established, so a previous breach does not
    # escalate it to 'degil'; the interval verdict stands
    stmt = parse_statement(mk_stmt({"kisa_vadeli_borclanmalar": 3350}))
    cur = compute_olcum(stmt, rulesets["tkbb_current"])
    assert cur.status == "beyana_bagli"
    assert not any(s.breached for s in cur.screens.values())
    assert apply_grace_history(previous_breached=True, current=cur) == "beyana_bagli"
    assert apply_grace_history(previous_breached=False, current=cur) == "beyana_bagli"


def test_grace_history_no_current_breach_keeps_status(rulesets):
    stmt = parse_statement(mk_stmt({"kisa_vadeli_borclanmalar": 1000}))  # %10
    cur = compute_olcum(stmt, rulesets["tkbb_current"])
    assert apply_grace_history(previous_breached=True, current=cur) == cur.status == "uygun"


# --------------------------------------------------------------------------- #
# market-cap guards
# --------------------------------------------------------------------------- #
def test_mcap_ruleset_without_mcap_raises(rulesets):
    stmt = parse_statement(mk_stmt())
    with pytest.raises(MarketCapError, match="piyasa değeri"):
        compute_olcum(stmt, rulesets["bmd_legacy"])


def test_mcap_unit_mismatch_raises(rulesets):
    stmt = parse_statement(mk_stmt())
    mcap = MarketCap(value=Decimal(1), unit="TL", basis_note="yanlış birim")
    with pytest.raises(MarketCapError, match="unit mismatch"):
        compute_olcum(stmt, rulesets["bmd_legacy"], market_cap=mcap)


def test_mcap_fallback_numerators_are_bounded(rulesets):
    """Without dipnot breakdowns the mcap screens fall back to honest bounds."""
    stmt = parse_statement(mk_stmt({
        "kisa_vadeli_borclanmalar": 1000,
        "turev_araclar_yukumluluk": 50,
        "nakit_ve_nakit_benzerleri": 800,
        "finansal_yatirimlar": 200,
    }))
    mcap = MarketCap(value=Decimal(100000), unit="bin TL", basis_note="test")
    o = compute_olcum(stmt, rulesets["aaoifi_ss21"], market_cap=mcap)
    assert o.screens["borc"].bounded is True
    assert o.screens["borc"].numerator == Decimal(1050)     # I-sum, kiralama bilinmiyor
    assert o.screens["varlik"].bounded is True
    assert o.screens["varlik"].numerator == Decimal(1000)   # nakit + fin. yatırımlar
    assert "üst sınır" in o.screens["borc"].numerator_note


# --------------------------------------------------------------------------- #
# statement-schema validation
# --------------------------------------------------------------------------- #
def test_missing_caption_named_never_zeroed():
    d = mk_stmt()
    del d["captions"]["diger_borclar"]
    with pytest.raises(StatementError, match="diger_borclar"):
        parse_statement(d)


def test_null_caption_is_unknown_not_zero():
    d = mk_stmt()
    d["captions"]["finansman_gelirleri"] = None
    with pytest.raises(StatementError, match="finansman_gelirleri"):
        parse_statement(d)


def test_caption_object_form_and_alias_accepted():
    d = mk_stmt()
    d["captions"]["finansman_gelirleri"] = {"value": 42, "page": 6}
    d["captions"]["yatirim_faaliyetlerinden_gelirler"] = d["captions"].pop(
        "yatirim_faaliyet_gelirleri")
    stmt = parse_statement(d)
    assert stmt.caption("finansman_gelirleri") == Decimal(42)
    assert stmt.caption("yatirim_faaliyet_gelirleri") == Decimal(0)


def test_donem_span_error_is_engine_error():
    assert issubclass(ZeroDenominatorError, EngineError)
    assert issubclass(StatementError, EngineError)


# --------------------------------------------------------------------------- #
# IR-parser output adapter (the reader's interchange)
# --------------------------------------------------------------------------- #
def _g_output(confidence: str = "full", **overrides) -> dict:
    d = {
        "ticker": "GTEST",
        "period": "2025/12",
        "statement_date": "2025-12-31",
        "konsolide": True,
        "unit": "TL",
        "line_items": {
            "nakit_ve_nakit_benzerleri": {"value": 500, "page": 4},
            "finansal_yatirimlar_donen": {"value": 100, "page": 4},
            "finansal_yatirimlar_duran": {"value": 40, "page": 5},
            "toplam_varliklar": {"value": 10000, "page": 5},
            "toplam_kaynaklar": {"value": 10000, "page": 6},
            "kv_borclanmalar": {"value": 1000, "page": 6},
            "diger_borclar_kv": {"value": 30, "page": 6},
            "diger_borclar_uv": {"value": 20, "page": 7},
            "hasilat": {"value": 9000, "page": 8},
            "finansman_gelirleri": {"value": 1000, "page": 8},
            "ozkaynak_yontemi_kz_paylari": {"value": -50, "page": 8},
            # liability-side scan evidence (parser >= 0.2): without these the
            # adapter refuses to treat absent 6I captions as zeros
            "toplam_kv_yukumlulukler": {"value": 4000, "page": 6},
            "toplam_uv_yukumlulukler": {"value": 2000, "page": 7},
        },
        "not_found": ["turev_araclar_varlik_donen"],
        "warnings": [],
        "parse_confidence": confidence,
        "confidence_basis": "test",
        "source": {"file": "x.pdf", "url": "https://example.com/x.pdf",
                   "sha256": "ab" * 32, "fetched_at": "2026-07-17T00:00:00Z"},
        "parser_version": "0.1.0",
    }
    d.update(overrides)
    return d


def test_ir_parser_full_output_adapts_and_computes(rulesets):
    stmt = parse_statement(_g_output(), origin="GTEST.json")
    assert stmt.ticker == "GTEST"
    assert stmt.period_end == "2025-12-31"
    assert stmt.caption("finansal_yatirimlar") == Decimal(140)   # dönen+duran summed
    assert stmt.caption("diger_borclar") == Decimal(50)          # KV+UV summed
    assert stmt.caption("turev_araclar_varlik") == Decimal(0)    # absent under FULL -> 0
    assert stmt.sources[0]["sha256"] == "ab" * 32
    o = compute_olcum(stmt, rulesets["tkbb_current"])
    assert o.bounded is True                                     # no adjustments known
    assert o.screens["gelir"].denominator == Decimal(10000)      # zarar -> 0 (Rehber 4.3)
    assert o.screens["borc"].numerator == Decimal(1050)
    assert o.period_label == "2025/Yıllık"


def test_ir_parser_partial_output_refused():
    with pytest.raises(StatementError, match="partial"):
        parse_statement(_g_output("partial"), origin="GTEST.json")


def test_ir_parser_failed_output_refused():
    with pytest.raises(StatementError, match="failed"):
        parse_statement(
            {"ticker": "NOPDF", "parse_confidence": "failed",
             "confidence_basis": "no PDF fetched", "line_items": {},
             "not_found": [], "warnings": []},
            origin="NOPDF.json")


def test_ir_parser_missing_unit_noted_not_fabricated(rulesets):
    stmt = parse_statement(_g_output(unit=None), origin="GTEST.json")
    assert stmt.unit == "belirtilmemiş"
    assert "birim raporda tespit edilemedi" in stmt.note


def test_ir_parser_all_borc_absent_WITH_evidence_is_a_factual_zero():
    # a true zero with evidence is publishable — the KV/UV
    # subtotals prove the liabilities pages were scanned, so absent 6I
    # captions are factual zeros carrying the evidence note (not the alarm)
    g = _g_output()
    del g["line_items"]["kv_borclanmalar"]
    del g["line_items"]["diger_borclar_kv"]
    del g["line_items"]["diger_borclar_uv"]
    stmt = parse_statement(g, origin="GTEST.json")
    assert stmt.caption("kisa_vadeli_borclanmalar") == Decimal(0)
    assert "kanıtlı gerçek sıfır" in stmt.note
    assert "DİKKAT" not in stmt.note
    # captions present -> no zero-evidence note at all
    assert "gerçek sıfır" not in parse_statement(_g_output(), origin="x").note


def test_ir_parser_borc_absent_WITHOUT_evidence_refused_never_zero_filled():
    # absence is not zero — a "full" parse lacking the KV/UV
    # scan evidence (pre-0.2 parser output) must be refused, not zero-filled
    g = _g_output()
    del g["line_items"]["kv_borclanmalar"]
    del g["line_items"]["diger_borclar_kv"]
    del g["line_items"]["diger_borclar_uv"]
    del g["line_items"]["toplam_kv_yukumlulukler"]
    del g["line_items"]["toplam_uv_yukumlulukler"]
    with pytest.raises(StatementError, match="absence is not zero"):
        parse_statement(g, origin="GTEST.json")


def test_ir_parser_caption_without_amounts_warning_refuses_the_olcum():
    # a caption the parser saw but could not read amounts for
    # (decomposed header, glyph damage) poisons the whole statement — the
    # engine refuses instead of publishing a bound built on a silent zero
    g = _g_output(warnings=[
        "kv_borclanmalar: caption present WITHOUT amounts on page 6 "
        "(decomposed into sub-lines?) — value not taken, never summed"])
    with pytest.raises(StatementError, match="WITHOUT amounts"):
        parse_statement(g, origin="GTEST.json")
