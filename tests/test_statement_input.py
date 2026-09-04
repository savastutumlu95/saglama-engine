"""[VARSAYIM] synthetic adversarial statement fixtures; no issuer measurements.

These tests verify refusal of evidence that could understate a ratio, and
lossless transport of recorded source metadata. Fixture figures and timestamps
are assumptions used only to exercise the input contract.
"""

from copy import deepcopy
from decimal import Decimal, localcontext
import json
import pytest
from saglama_engine.engine import MarketCap, MarketCapError, StatementError, parse_statement
from saglama_engine.engine.statements import (
    BORC_SUSPECTS,
    REQUIRED_CAPTIONS,
    _IR_PARSER_MAP,
    adapt_ir_parser_output,
    derive_period_label,
    scan_parsed_dir,
)


def _statement(**overrides):
    result = {
        "ticker": "SYNTHETIC",
        "name": "[VARSAYIM] synthetic test fixture",
        "period_end": "2026-03-31",
        "unit": "bin TL",
        "captions": {key: 0 for key in REQUIRED_CAPTIONS},
    }
    result["captions"].update(hasilat=1000, toplam_varliklar=10000)
    result.update(overrides)
    return result


def _ir_statement():
    return {
        "ticker": "SYNTHETIC",
        "statement_date": "2026-03-31",
        "unit": "bin TL",
        "parse_confidence": "full",
        "confidence_basis": "[VARSAYIM] synthetic test fixture",
        "line_items": {
            "hasilat": {"value": 1000, "page": 3},
            "toplam_varliklar": {"value": 10000, "page": 1},
            "nakit_ve_nakit_benzerleri": {"value": 100, "page": 1},
            "toplam_kv_yukumlulukler": {"value": 1000, "page": 2},
            "toplam_uv_yukumlulukler": {"value": 2000, "page": 2},
        },
        "source": {"label": "[VARSAYIM] synthetic source"},
    }


@pytest.mark.parametrize("bad", ["NaN", "sNaN", "Infinity", "-Infinity", float("nan"),
                                 float("inf"), float("-inf")])
@pytest.mark.parametrize("location", ["caption", "signed_caption", "adjustment", "item",
                                      "breakdown"])
def test_nonfinite_amounts_refused_at_every_input_path(bad, location):
    data = _statement()
    if location == "caption":
        data["captions"]["kisa_vadeli_borclanmalar"] = {"value": bad}
    elif location == "signed_caption":
        data["captions"]["ozkaynak_yontemi_kar_zarar"] = bad
    elif location == "adjustment":
        data["adjustments"] = {"J": {"total": bad}}
    elif location == "item":
        data["adjustments"] = {"J": {"items": [{"value": bad}]}}
    else:
        data["breakdowns"] = {"borclanmalar": {"banka_kredileri": bad}}
    with pytest.raises(StatementError, match="finite"):
        parse_statement(data)


@pytest.mark.parametrize("caption", [key for key in REQUIRED_CAPTIONS
                                      if key != "ozkaynak_yontemi_kar_zarar"])
def test_negative_required_amounts_cannot_reduce_ratios(caption):
    data = _statement()
    data["captions"][caption] = -1
    with pytest.raises(StatementError, match=f"{caption}.*negative"):
        parse_statement(data)


@pytest.mark.parametrize("location", ["adjustment", "item", "breakdown"])
def test_negative_adjustment_or_breakdown_refused(location):
    data = _statement()
    if location == "adjustment":
        data["adjustments"] = {"J": {"total": -1}}
    elif location == "item":
        data["adjustments"] = {"J": {"total": 5, "items": [{"value": 10}, {"value": -5}]}}
    else:
        data["breakdowns"] = {"borclanmalar": {"banka_kredileri": -1}}
    with pytest.raises(StatementError, match="negative"):
        parse_statement(data)


def test_signed_equity_loss_and_decimal_precision_survive_both_shapes():
    data = _statement()
    data["captions"]["ozkaynak_yontemi_kar_zarar"] = {"value": "-12.25"}
    assert parse_statement(data).caption("ozkaynak_yontemi_kar_zarar") == Decimal("-12.25")

    ir = _ir_statement()
    ir["line_items"].update({
        "ozkaynak_yontemi_kz_paylari": {"value": "-12.25"},
        "finansal_yatirimlar_donen": {"value": "0.1"},
        "finansal_yatirimlar_duran": {"value": "0.2"},
    })
    result = parse_statement(ir)
    assert result.caption("ozkaynak_yontemi_kar_zarar") == Decimal("-12.25")
    assert result.caption("finansal_yatirimlar") == Decimal("0.3")


@pytest.mark.parametrize("bad", [-20, "NaN", "Infinity", True, None, "unknown"])
def test_ir_split_components_are_validated_before_summing(bad):
    data = _ir_statement()
    data["line_items"].update({"diger_borclar_kv": {"value": 30},
                               "diger_borclar_uv": {"value": bad}})
    with pytest.raises(StatementError, match="diger_borclar_uv"):
        parse_statement(data)


@pytest.mark.parametrize("bad", [None, {}, {"value": None}, {"value": True},
                                 {"value": "NaN"}, {"value": -1}])
def test_ir_null_or_invalid_subtotal_is_not_evidence_for_zero(bad):
    data = _ir_statement()
    data["line_items"]["toplam_kv_yukumlulukler"] = bad
    with pytest.raises(StatementError, match="liability-side scan evidence"):
        parse_statement(data)


def test_missing_half_of_split_debt_requires_liability_scan_evidence():
    data = _ir_statement()
    del data["line_items"]["toplam_kv_yukumlulukler"]
    del data["line_items"]["toplam_uv_yukumlulukler"]
    # Every engine caption has a raw member, but the other KV/UV member is
    # unknown. The previous aggregate-presence check allowed the missing half.
    for key in BORC_SUSPECTS:
        data["line_items"][_IR_PARSER_MAP[key][0]] = {"value": 30}
    with pytest.raises(StatementError, match="absence is not zero"):
        parse_statement(data)


def test_readable_zero_subtotals_remain_valid_evidence():
    data = _ir_statement()
    for key in ("toplam_kv_yukumlulukler", "toplam_uv_yukumlulukler"):
        data["line_items"][key]["value"] = 0
    result = parse_statement(data)
    assert all(result.caption(key) == 0 for key in BORC_SUSPECTS)
    assert "kanıtlı gerçek sıfır" in result.note


def test_explicit_zero_debt_does_not_claim_unrecorded_subtotal_evidence():
    data = _ir_statement()
    del data["line_items"]["toplam_kv_yukumlulukler"]
    del data["line_items"]["toplam_uv_yukumlulukler"]
    for key in BORC_SUSPECTS:
        for code in _IR_PARSER_MAP[key]:
            data["line_items"][code] = {"value": 0}
    result = parse_statement(data)
    assert all(result.caption(key) == 0 for key in BORC_SUSPECTS)
    assert "KV/UV ara toplamları okundu" not in result.note


@pytest.mark.parametrize("bad", ["2025-02-29", "2026-02-30", "2026-04-31", "2026-00-10",
                                 "0000-01-01", "2026-13-01", "2026-3-31", "20260331",
                                 "2026-03-31T00:00:00Z", 20260331])
@pytest.mark.parametrize("shape", ["canonical", "ir", "label"])
def test_period_must_be_an_actual_iso_date_even_with_explicit_label(bad, shape):
    with pytest.raises(StatementError, match="period_end"):
        if shape == "canonical":
            parse_statement(_statement(period_end=bad, period_label="2026/3A"))
        elif shape == "ir":
            data = _ir_statement()
            data["statement_date"] = bad
            adapt_ir_parser_output(data)
        else:
            derive_period_label(bad)


def test_valid_leap_day_and_special_fiscal_label_are_preserved():
    assert parse_statement(_statement(period_end="2024-02-29")).label == "2024/02"
    data = _ir_statement()
    data.update(period="2026/03", fiscal_note="[VARSAYIM] special fiscal year")
    assert parse_statement(data).label == "2026/03"


def test_ir_source_metadata_preserved_without_mutation_or_inferred_dates(tmp_path):
    data = _ir_statement()
    data["source"].update({
        "file": str(tmp_path / "synthetic.pdf"), "local_path": "legacy/synthetic.pdf",
        "fetched_at": "2026-04-02T13:45:00+03:00", "published_at": "2026-04-01T10:00:00Z",
        "date": "2026-04-01", "legacy_source_id": "[VARSAYIM] source-1",
    })
    original = deepcopy(data)
    source = parse_statement(data).sources[0]
    assert source.items() >= original["source"].items()
    assert data == original
    assert source["sha256"] is None  # missing hash is never invented
    assert "date_basis" not in source  # an existing source date is not relabeled


def test_ir_missing_fetch_and_publication_times_are_not_inferred_from_period_or_parse():
    data = _ir_statement()
    data["parsed_at"] = "2026-04-02T10:00:00Z"
    source = parse_statement(data).sources[0]
    assert source["date"] == "2026-03-31"  # frozen legacy field
    assert source["date_basis"] == "statement_period"
    assert "fetched_at" not in source
    assert "published_at" not in source


@pytest.mark.parametrize("exhaustive", ["false", "true", 0, 1, None, [], {}])
def test_adjustment_exhaustiveness_requires_a_real_boolean(exhaustive):
    data = _statement(adjustments={"J": {"total": 0, "exhaustive": exhaustive}})
    with pytest.raises(StatementError, match="exhaustive must be a boolean"):
        parse_statement(data)


@pytest.mark.parametrize("block", [{}, {"exhaustive": True}, {"items": []},
                                   {"total": None}, {"items": None}, {"items": [5]}])
def test_adjustment_without_readable_amount_is_not_an_exact_zero(block):
    with pytest.raises(StatementError, match="adjustment J"):
        parse_statement(_statement(adjustments={"J": block}))


def test_adjustments_allow_explicit_zero_or_reproducible_items():
    result = parse_statement(_statement(adjustments={
        "J": {"total": 0, "exhaustive": True},
        "G": {"items": [{"label": "[VARSAYIM] item", "value": "0.1"}, {"value": "0.2"}]},
    }))
    assert result.adjustments["J"].total == 0
    assert result.adjustments["J"].exhaustive is True
    assert result.adjustments["G"].total == Decimal("0.3")
    assert result.adjustments["G"].exhaustive is False


@pytest.mark.parametrize("bad", ["NaN", "sNaN", "Infinity", "-Infinity"])
def test_nonfinite_market_cap_is_a_typed_failure(bad):
    with pytest.raises(MarketCapError):
        MarketCap(value=Decimal(bad), unit="bin TL", basis_note="[VARSAYIM] fixture")


@pytest.mark.parametrize("overrides", [
    {"breakdowns": "bad"}, {"breakdowns": {"nakit": [1]}},
    {"breakdowns": {"borclanmalar": False}}, {"sources": ["bad"]},
    {"sources": {}}, {"sources": False}, {"adjustments": []}, {"adjustments": False},
])
def test_malformed_optional_evidence_is_a_collected_statement_failure(tmp_path, overrides):
    path = tmp_path / "SYNTHETIC.json"
    path.write_text(json.dumps(_statement(**overrides)), encoding="utf-8")
    ok, failed = scan_parsed_dir(tmp_path)
    assert ok == []
    assert len(failed) == 1
    assert failed[0][0] == path


def test_ir_malformed_source_is_a_typed_failure():
    data = _ir_statement()
    data["source"] = "unreadable"
    with pytest.raises(StatementError, match="source.*mapping"):
        parse_statement(data)


@pytest.mark.parametrize("canonical,alias", [(100, 0), (0, 100), (None, 0), (0, None)])
@pytest.mark.parametrize("reverse", [False, True])
def test_conflicting_caption_aliases_are_refused_in_either_order(canonical, alias, reverse):
    data = _statement()
    data["captions"].pop("finansal_yatirimlar")
    entries = [("finansal_yatirimlar", canonical), ("finansal_yatirimlar_toplam", alias)]
    data["captions"].update(reversed(entries) if reverse else entries)
    with pytest.raises(StatementError, match="conflicting canonical/alias.*finansal_yatirimlar"):
        parse_statement(data)


def test_equivalent_caption_alias_amounts_remain_accepted():
    data = _statement()
    data["captions"].update(finansal_yatirimlar=25,
                            finansal_yatirimlar_toplam={"value": "25.00", "page": 1})
    assert parse_statement(data).caption("finansal_yatirimlar") == Decimal(25)


def test_two_unknown_aliases_remain_missing():
    data = _statement()
    data["captions"].update(finansal_yatirimlar=None, finansal_yatirimlar_toplam=None)
    with pytest.raises(StatementError, match="missing captions.*finansal_yatirimlar"):
        parse_statement(data)


@pytest.mark.parametrize("warnings", [
    "kv_borclanmalar: WITHOUT amounts", {"detail": "kv_borclanmalar: WITHOUT amounts"},
    1, False, None, {}, [None], [{"detail": "WITHOUT amounts"}],
])
def test_malformed_ir_warning_evidence_cannot_bypass_unreadable_caption_refusal(warnings):
    data = _ir_statement()
    data["warnings"] = warnings
    with pytest.raises(StatementError, match="warnings.*list of strings"):
        parse_statement(data)


def test_ir_warning_strings_preserved_and_unreadable_warning_refused():
    data = _ir_statement()
    data["warnings"] = ["[VARSAYIM] harmless source warning"]
    assert data["warnings"][0] in parse_statement(data).note
    data["warnings"].append("kv_borclanmalar: caption present WITHOUT amounts")
    with pytest.raises(StatementError, match="WITHOUT amounts"):
        parse_statement(data)


@pytest.mark.parametrize("amount", ["1e1000000", "1e-1000027",
                                    "1.00000000000000000000000000001",
                                    "123456789012345678901234567890123456789"])
@pytest.mark.parametrize("shape", ["canonical", "ir", "adjustment"])
def test_finite_unrepresentable_amounts_are_typed_failures_not_rounded(amount, shape):
    data = _ir_statement() if shape == "ir" else _statement()
    if shape == "canonical":
        data["captions"]["finansal_yatirimlar"] = amount
    elif shape == "ir":
        data["line_items"]["finansal_yatirimlar_donen"] = {"value": amount}
    else:
        data["adjustments"] = {"J": {"items": [{"value": amount}]}}
    with pytest.raises(StatementError, match="arithmetic cannot be represented exactly"):
        parse_statement(data)


@pytest.mark.parametrize("shape", ["ir", "adjustment_inferred", "adjustment_explicit"])
def test_individually_exact_amounts_cannot_be_silently_rounded_in_aggregation(shape):
    data = _ir_statement() if shape == "ir" else _statement()
    if shape == "ir":
        data["line_items"].update(finansal_yatirimlar_donen={"value": 1000},
                                  finansal_yatirimlar_duran={"value": "0.01"})
    else:
        data["adjustments"] = {"J": {"items": [{"value": 1000}, {"value": "0.01"}]}}
        if shape == "adjustment_explicit":
            data["adjustments"]["J"]["total"] = 1000
    # Use the active Decimal context instead of imposing an arbitrary amount
    # ceiling. Each component fits; their sum would lose the positive tail.
    with localcontext() as arithmetic:
        arithmetic.prec = 4
        with pytest.raises(StatementError, match="arithmetic cannot be represented exactly"):
            parse_statement(data)


def test_exact_decimal_guards_do_not_mutate_callers_context():
    with localcontext() as arithmetic:
        initial_traps = dict(arithmetic.traps)
        initial_flags = dict(arithmetic.flags)
        data = _ir_statement()
        data["line_items"]["finansal_yatirimlar_donen"] = {"value": "1e-1000027"}
        with pytest.raises(StatementError):
            parse_statement(data)
        assert dict(arithmetic.traps) == initial_traps
        assert dict(arithmetic.flags) == initial_flags


def test_huge_finite_amount_failure_is_collected_by_directory_scan(tmp_path):
    data = _ir_statement()
    data["line_items"]["finansal_yatirimlar_donen"] = {"value": "1e1000000"}
    path = tmp_path / "SYNTHETIC_overflow.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    accepted, refused = scan_parsed_dir(tmp_path)
    assert accepted == []
    assert len(refused) == 1
    assert refused[0][0] == path
    assert "arithmetic cannot be represented exactly" in refused[0][1]
