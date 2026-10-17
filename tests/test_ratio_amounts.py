"""The "sağlama" arithmetic fields of the per-ratio export block:
``numerator_try`` / ``denominator_try`` (full TL) / ``denominator_kind``.

Adversarial posture: amounts must be normalized by the statement unit, must
reproduce ``value_pct`` exactly, and must be NULL (never guessed) when the unit
is unknown or the parser flagged conflicting unit declarations.
"""

from __future__ import annotations
import json
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
import pytest
from saglama_engine.engine import MarketCap, compute_olcum, load_all, parse_statement
from saglama_engine.engine.statements import (
    REQUIRED_CAPTIONS,
    unit_tl_multiplier,
)

PIPELINE_ROOT = Path(__file__).resolve().parents[1]
EXEMPLAR = PIPELINE_ROOT / "tests" / "data" / "OTKAR_2024-06-30.json"
CONTRACT_RATIO_KEYS = {
    "value_pct", "threshold_pct", "grace_pct", "numerator_note", "bounded",   # frozen v0
    "numerator_try", "denominator_try", "denominator_kind",                  # additive
    "lower_pct", "upper_pct", "lower_numerator_try", "certainty",            # interval (v0.2)
    "status", "band_state", "dipnot",
    "okuma_tam",                                                             # read proven complete (17.10.2026)
}


@pytest.fixture(scope="module")
def rulesets():
    return load_all()


def _mk_stmt(unit: str, captions_overrides: dict | None = None, **kw) -> dict:
    captions = {k: 0 for k in REQUIRED_CAPTIONS}
    captions.update({"hasilat": 10000, "toplam_varliklar": 10000,
                     "kisa_vadeli_borclanmalar": 1234, "nakit_ve_nakit_benzerleri": 777,
                     "finansman_gelirleri": 321})
    captions.update(captions_overrides or {})
    d = {
        "ticker": "TEST", "name": "Test A.Ş.", "period_end": "2025-12-31",
        "unit": unit, "captions": captions,
        "sources": [{"label": "test", "url": "https://example.com", "sha256": "0" * 64,
                     "date": "2025-12-31"}],
    }
    d.update(kw)
    return d


def _pct_from_amounts(num: float, den: float) -> float:
    """The schoolbook check the web renders: numerator ÷ denominator × 100, 2 dp."""
    return float((Decimal(str(num)) / Decimal(str(den)) * 100)
                 .quantize(Decimal("0.01"), ROUND_HALF_UP))


# --------------------------------------------------------------------------- #
# unit vocabulary
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "unit, mult",
    [
        ("TL", 1), ("bin TL", 1_000), ("milyon TL", 1_000_000),
        ("Bin TL", 1_000), (" bin  tl ", 1_000),            # case/whitespace tolerant
        ("belirtilmemiş", None), ("", None), (None, None),  # unknown -> no guess
        ("USD", None), ("bin USD", None), ("milyar TL", None),
    ],
)
def test_unit_tl_multiplier_closed_vocabulary(unit, mult):
    got = unit_tl_multiplier(unit)
    assert got == (Decimal(mult) if mult is not None else None)


# --------------------------------------------------------------------------- #
# computed screen -> exported amounts reproduce value_pct (fixture statement)
# --------------------------------------------------------------------------- #
def test_exemplar_amounts_consistent_with_value_pct(rulesets):
    """OTKAR 2024/6A exemplar is in 'bin TL': amounts × 1000, and
    round(numerator_try / denominator_try × 100, 2) == value_pct on every screen."""
    stmt = parse_statement(json.loads(EXEMPLAR.read_text(encoding="utf-8")), "OTKAR")
    assert stmt.unit == "bin TL" and stmt.tl_multiplier == Decimal(1000)
    o = compute_olcum(stmt, rulesets["tkbb_current"])
    expected_kind = {"gelir": "total_income", "varlik": "total_assets", "borc": "total_assets"}
    for kind, s in o.screens.items():
        r = s.to_contract_ratio()
        assert set(r) == CONTRACT_RATIO_KEYS
        assert r["denominator_kind"] == expected_kind[kind]
        assert r["numerator_try"] == float(s.numerator * 1000)
        assert r["denominator_try"] == float(s.denominator * 1000)
        assert r["numerator_try"] >= 0 and r["denominator_try"] > 0
        assert round(r["numerator_try"] / r["denominator_try"] * 100, 2) == r["value_pct"]
        assert _pct_from_amounts(r["numerator_try"], r["denominator_try"]) == r["value_pct"]
    # the exemplar's own known 5H: 37.725.795 bin TL -> 37,725,795,000 TL
    assert o.screens["varlik"].to_contract_ratio()["denominator_try"] == 37_725_795_000.0
    # frozen v0 fields are untouched by the addition
    borc = o.screens["borc"].to_contract_ratio()
    assert borc["value_pct"] == 52.75 and borc["threshold_pct"] == 33.0
    assert borc["grace_pct"] == 36.3 and borc["bounded"] is True and borc["numerator_note"]


@pytest.mark.parametrize("unit, mult", [("TL", 1), ("bin TL", 1_000), ("milyon TL", 1_000_000)])
def test_amounts_scale_with_statement_unit(rulesets, unit, mult):
    stmt = parse_statement(_mk_stmt(unit))
    o = compute_olcum(stmt, rulesets["tkbb_current"])
    borc = o.screens["borc"].to_contract_ratio()
    assert borc["numerator_try"] == 1234 * mult
    assert borc["denominator_try"] == 10000 * mult
    assert borc["value_pct"] == 12.34
    assert round(borc["numerator_try"] / borc["denominator_try"] * 100, 2) == 12.34
    gelir = o.screens["gelir"].to_contract_ratio()
    assert gelir["denominator_kind"] == "total_income"
    assert gelir["numerator_try"] == 321 * mult
    assert gelir["denominator_try"] == (10000 + 321) * mult       # 4E = hasılat + 4C
    # the ratio itself is unit-independent
    assert gelir["value_pct"] == 3.11


def test_market_cap_denominator_amounts_share_statement_unit(rulesets):
    stmt = parse_statement(_mk_stmt("bin TL"))
    mcap = MarketCap(value=Decimal(50000), unit="bin TL", basis_note="test tek nokta")
    borc = compute_olcum(stmt, rulesets["bmd_legacy"], market_cap=mcap).screens["borc"]
    r = borc.to_contract_ratio()
    assert r["denominator_kind"] == "market_cap"
    assert r["denominator_try"] == 50_000_000.0
    assert r["numerator_try"] == float(borc.numerator * 1000)
    assert round(r["numerator_try"] / r["denominator_try"] * 100, 2) == r["value_pct"]


# --------------------------------------------------------------------------- #
# honesty: unknown or conflicting unit -> null amounts, ratio still published
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("unit", ["belirtilmemiş", "USD", "bin USD", "milyar TL"])
def test_unknown_unit_exports_null_amounts_not_a_guess(rulesets, unit):
    stmt = parse_statement(_mk_stmt(unit))
    assert stmt.tl_multiplier is None
    o = compute_olcum(stmt, rulesets["tkbb_current"])
    for s in o.screens.values():
        r = s.to_contract_ratio()
        assert r["numerator_try"] is None and r["denominator_try"] is None
        assert r["denominator_kind"] in ("total_income", "total_assets")
        assert isinstance(r["value_pct"], float)              # ratio is unit-free
    assert o.to_contract_olcum()["ratios"]["borc"]["value_pct"] == 12.34


def _ir_parser_output(**overrides) -> dict:
    d = {
        "ticker": "GTEST", "name": "G Test A.Ş.", "statement_date": "2025-12-31",
        "period": "2025/12", "konsolide": True, "unit": "milyon TL",
        "line_items": {
            "nakit_ve_nakit_benzerleri": {"value": 500, "page": 5},
            "toplam_varliklar": {"value": 10000, "page": 5},
            "toplam_kaynaklar": {"value": 10000, "page": 6},
            "kv_borclanmalar": {"value": 1000, "page": 6},
            "hasilat": {"value": 9000, "page": 8},
            "finansman_gelirleri": {"value": 1000, "page": 8},
            "toplam_kv_yukumlulukler": {"value": 4000, "page": 6},
            "toplam_uv_yukumlulukler": {"value": 2000, "page": 7},
        },
        "not_found": [], "warnings": [], "parse_confidence": "full",
        "confidence_basis": "test",
        "source": {"file": "x.pdf", "url": "https://example.com/x.pdf",
                   "sha256": "ab" * 32, "fetched_at": "2026-07-17T00:00:00Z"},
        "parser_version": "0.3.0",
    }
    d.update(overrides)
    return d


def test_ir_parser_conflicting_units_null_amounts(rulesets):
    """TOASO pattern: bilanço header says 'milyon', gelir header says 'bin'. The
    doc-level unit is a label, not a fact — amounts must be null, ratios kept."""
    warn = ("CONFLICTING unit declarations across statement pages: 'milyon TL' first "
            "on p3; 'bin TL' first on p5 — issuer-side header inconsistency; doc-level "
            "unit kept as 'milyon TL', verify before cross-statement amount use")
    stmt = parse_statement(_ir_parser_output(warnings=[warn]), origin="GTEST.json")
    assert stmt.unit == "milyon TL" and stmt.unit_conflict is True
    assert stmt.tl_multiplier is None
    o = compute_olcum(stmt, rulesets["tkbb_current"])
    borc = o.screens["borc"].to_contract_ratio()
    assert borc["numerator_try"] is None and borc["denominator_try"] is None
    assert borc["value_pct"] == 10.0
    # the conflict travels in the note too (parser uyarıları)
    assert "CONFLICTING unit" in stmt.note


def test_ir_parser_clean_unit_exports_amounts(rulesets):
    stmt = parse_statement(_ir_parser_output(), origin="GTEST.json")
    assert stmt.unit_conflict is False and stmt.tl_multiplier == Decimal(1_000_000)
    borc = compute_olcum(stmt, rulesets["tkbb_current"]).screens["borc"].to_contract_ratio()
    assert borc["numerator_try"] == 1_000_000_000.0
    assert borc["denominator_try"] == 10_000_000_000.0


def test_ir_parser_missing_unit_exports_null_amounts(rulesets):
    stmt = parse_statement(_ir_parser_output(unit=None), origin="GTEST.json")
    assert stmt.unit == "belirtilmemiş" and stmt.tl_multiplier is None
    r = compute_olcum(stmt, rulesets["tkbb_current"]).screens["varlik"].to_contract_ratio()
    assert r["numerator_try"] is None and r["denominator_try"] is None
    assert r["value_pct"] == 5.0
