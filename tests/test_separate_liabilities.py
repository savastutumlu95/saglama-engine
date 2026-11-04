"""[VARSAYIM] synthetic extra-liability amounts; VERIFIED rule-PDF pins.

No coverage hand answers or company-specific measurements are used here.
"""

from copy import deepcopy
from decimal import Decimal
from hashlib import sha256
import json
import pytest
from saglama_engine.engine import MarketCap, StatementError, compute_olcum, load_all, parse_statement
from saglama_engine.engine.screens import borc_i_sum
from saglama_engine.engine.statements import (
    BASE_BORC_SUSPECTS,
    EXTRA_LIABILITY_CAPTIONS,
    _IR_PARSER_MAP,
    adapt_ir_parser_output,
)


@pytest.fixture
def ir_extra(tmp_path):
    document = tmp_path / "SYNTHETIC_statement.txt"
    document.write_text(
        "[VARSAYIM] synthetic statement: 2026-03-31; bin TL; assets 10000; "
        "income 1000; current liabilities 1000 = bank debt 100 + lease 250 + trade 650; "
        "noncurrent liabilities 2000. No issuer facts.", encoding="utf-8")
    source = {"file": str(document), "sha256": sha256(document.read_bytes()).hexdigest(),
              "fetched_at": "2026-04-02T10:00:00Z", "label": "[VARSAYIM] synthetic"}
    siblings = [
        {"row_index": 10, "caption_text": "Kısa vadeli borçlanmalar", "value": 100,
         "raw_values": ["100", "90"], "dipnot_ref": None, "x0": 40.0,
         "retained_code": "kv_borclanmalar"},
        {"row_index": 11, "caption_text": "Kiralama işlemlerinden borçlar", "value": 250,
         "raw_values": ["250", "200"], "dipnot_ref": None, "x0": 40.0,
         "retained_code": "ek_kiralama_borclari_kv"},
        {"row_index": 12, "caption_text": "Ticari borçlar", "value": 650,
         "raw_values": ["650", "600"], "dipnot_ref": None, "x0": 40.0,
         "retained_code": None},
    ]
    def item(row):
        return {k: v for k, v in row.items() if k not in ("row_index", "x0")} | {
            "page": 2, "section": "kv", "currency": None}
    extra = item(siblings[1])
    extra["liability_component"] = {
        "schema_version": "1", "component_id": "p2:kv:r11", "category": "kiralama_borclari",
        "treatment": "standalone_addition", "classification_basis": "conservative_gross_unadjusted",
        "source_sha256": source["sha256"], "statement_date": "2026-03-31", "unit": "bin TL",
        "overlap_basis": "same_level_siblings_reconcile_section_total",
        "section_reconciliation": {
            "anchor_code": "toplam_kv_yukumlulukler", "anchor_value": 1000,
            "sibling_rows": siblings, "sum": 1000, "difference": 0,
            "current_amount_index": 0,
        },
    }
    return {
        "ticker": "SYNTHETIC", "statement_date": "2026-03-31", "unit": "bin TL",
        "parse_confidence": "full", "source": source, "warnings": [],
        "line_items": {
            "hasilat": {"value": 1000}, "toplam_varliklar": {"value": 10000},
            "nakit_ve_nakit_benzerleri": {"value": 100},
            "toplam_kv_yukumlulukler": {"value": 1000, "page": 2, "section": "kv"},
            "toplam_uv_yukumlulukler": {"value": 2000, "page": 2, "section": "uv"},
            "kv_borclanmalar": item(siblings[0]), "ek_kiralama_borclari_kv": extra,
        },
    }


@pytest.fixture(scope="module")
def rulesets():
    return load_all()


def _extra(data):
    return data["line_items"]["ek_kiralama_borclari_kv"]


@pytest.mark.parametrize("key", EXTRA_LIABILITY_CAPTIONS)
@pytest.mark.parametrize("section", ["kv", "uv"])
def test_six_extra_codes_add_once_without_rewriting_base_captions(ir_extra, key, section):
    extra = ir_extra["line_items"].pop("ek_kiralama_borclari_kv")
    proof = extra["liability_component"]
    proof["category"] = key.removeprefix("ek_")
    caption = {"ek_finansal_borclanmalar": "Finansal borçlanmalar",
               "ek_kiralama_borclari": "Kiralama işlemlerinden borçlar",
               "ek_diger_finansal_yukumlulukler": "Diğer finansal yükümlülükler",
               "ek_finansal_kiralama_borclari": "Finansal kiralama işlemlerinden borçlar"}[key]
    extra["caption_text"] = caption
    proof["section_reconciliation"]["sibling_rows"][1].update(
        caption_text=caption, retained_code=f"{key}_{section}")
    if section == "uv":
        extra["section"] = "uv"
        proof["component_id"] = "p2:uv:r11"
        recon = proof["section_reconciliation"]
        recon.update(anchor_code="toplam_uv_yukumlulukler", anchor_value=2000, sum=2000)
        recon["sibling_rows"][2].update(value=1650, raw_values=["1650", "1600"])
        recon["sibling_rows"][0].update(caption_text="Uzun vadeli borçlanmalar",
                                        retained_code="uv_borclanmalar")
        parent = ir_extra["line_items"].pop("kv_borclanmalar")
        parent.update(caption_text="Uzun vadeli borçlanmalar", section="uv")
        ir_extra["line_items"]["uv_borclanmalar"] = parent
    ir_extra["line_items"][f"{key}_{section}"] = extra
    result = parse_statement(ir_extra)
    assert result.caption(key) == 250
    assert result.caption("kisa_vadeli_borclanmalar" if section == "kv"
                          else "uzun_vadeli_borclanmalar") == 100
    assert borc_i_sum(result) == 350
    # a source without a URL cannot be tied to the company's site (ir/kaynak.py)
    assert result.sources[0] == ir_extra["source"] | {"url": None, "date": "2026-03-31",
                                                   "date_basis": "statement_period",
                                                   "kaynak_turu": "bilinmiyor"}
    assert result.liability_evidence["line_items"][f"{key}_{section}"] == extra


def test_lease_addition_stays_gross_and_bounded_even_with_exhaustive_j(ir_extra, rulesets):
    canonical = adapt_ir_parser_output(ir_extra)
    canonical["adjustments"] = {code: {"total": 0, "exhaustive": True} for code in "BDGJ"}
    statement = parse_statement(canonical)
    result = compute_olcum(statement, rulesets["tkbb_current"])
    debt = result.screens["borc"]
    assert debt.numerator == 350
    assert debt.denominator == 10000
    assert debt.components["I_ek_toplam"] == 250
    assert debt.components["J_toplam"] == 0
    assert debt.bounded and result.bounded
    # method version 3 (17.10.2026): a declared 6J block governs, so the balance-sheet lease row
    # is not deducted again; it stays gross, and the note says why in plain Turkish
    assert "tablodaki 6J bloğunun bunları kapsadığı gösterilmediği için ayrıca düşülmedi" in debt.numerator_note
    assert "[VARSAYIM]" not in debt.numerator_note
    assert "Ek kalemler kullanıldığı için oran mali tablodaki kalemlere göre üst sınırdır." in debt.numerator_note
    assert "bire bir hesaptır" not in debt.numerator_note
    assert debt.components["J_bilanco_kiralama"] == 0
    assert debt.to_contract_ratio()["numerator_try"] == 350000
    assert "J" not in parse_statement(ir_extra).adjustments


def test_valid_declared_j_remains_unchanged_but_does_not_make_extension_exact(ir_extra, rulesets):
    canonical = adapt_ir_parser_output(ir_extra)
    canonical["adjustments"] = {"J": {"total": 50, "basis": "[VARSAYIM] fixture proof",
                                       "exhaustive": True}}
    debt = compute_olcum(parse_statement(canonical), rulesets["tkbb_current"]).screens["borc"]
    assert debt.numerator == 300
    assert debt.components["J_toplam"] == 50
    assert debt.bounded


@pytest.mark.parametrize("ruleset", ["bmd_legacy", "aaoifi_ss21"])
def test_extra_liabilities_use_gross_bound_without_unproved_breakdown_overlap(ir_extra, rulesets, ruleset):
    canonical = adapt_ir_parser_output(ir_extra)
    canonical["breakdowns"] = {"borclanmalar": {"banka_kredileri": 100,
                                                "tahvil_ihraclari": 0, "kiralama_borclari": 250}}
    cap = MarketCap(Decimal(10000), "bin TL", "[VARSAYIM] synthetic cap")
    result = compute_olcum(parse_statement(canonical), rulesets[ruleset], cap).screens["borc"]
    assert result.numerator == 350
    assert result.bounded
    assert result.components["kiralama_dusuldu"] == 0


@pytest.mark.parametrize("amount", [None, -1, "NaN", "Infinity"])
def test_unknown_or_invalid_extra_never_becomes_zero(ir_extra, amount):
    _extra(ir_extra)["value"] = amount
    with pytest.raises(StatementError):
        parse_statement(ir_extra)


@pytest.mark.parametrize("amount", [None, 1, -1])
def test_canonical_extra_cannot_be_a_naked_override(ir_extra, amount):
    canonical = adapt_ir_parser_output(ir_extra)
    canonical.pop("liability_evidence")
    canonical["captions"]["ek_kiralama_borclari"] = amount
    with pytest.raises(StatementError):
        parse_statement(canonical)


def test_legacy_inputs_do_not_require_extension_and_explicit_zero_is_preserved(ir_extra):
    del ir_extra["line_items"]["ek_kiralama_borclari_kv"]
    canonical = adapt_ir_parser_output(ir_extra)
    for key in EXTRA_LIABILITY_CAPTIONS:
        canonical["captions"].pop(key)
    result = parse_statement(canonical)
    assert not result.has_liability_additions
    assert borc_i_sum(result) == 100
    canonical["captions"]["ek_kiralama_borclari"] = 0
    assert parse_statement(canonical).caption("ek_kiralama_borclari") == 0


@pytest.mark.parametrize("field,bad", [
    ("schema_version", "2"), ("category", "finansal_borclanmalar"),
    ("treatment", "deduction"), ("classification_basis", "verified_interest_bearing"),
    ("source_sha256", "0" * 64), ("statement_date", "2025-12-31"), ("unit", "TL"),
    ("component_id", "p2:uv:r11"), ("component_id", "p3:kv:r11"),
    ("overlap_basis", "caption_guess"),
])
def test_mismatched_component_proof_is_refused(ir_extra, field, bad):
    _extra(ir_extra)["liability_component"][field] = bad
    with pytest.raises(StatementError):
        parse_statement(ir_extra)


@pytest.mark.parametrize("field,bad", [
    ("sum", 999), ("difference", 1), ("anchor_value", 999),
    ("anchor_code", "toplam_uv_yukumlulukler"), ("sibling_rows", []),
])
def test_section_total_must_reconcile_exactly(ir_extra, field, bad):
    _extra(ir_extra)["liability_component"]["section_reconciliation"][field] = bad
    with pytest.raises(StatementError):
        parse_statement(ir_extra)


@pytest.mark.parametrize("field,bad", [
    ("row_index", 10), ("value", None), ("value", -1), ("caption_text", ""),
    ("raw_values", []), ("dipnot_ref", []), ("x0", "NaN"),
])
def test_unreadable_or_duplicate_sibling_cannot_prove_nonoverlap(ir_extra, field, bad):
    row = _extra(ir_extra)["liability_component"]["section_reconciliation"]["sibling_rows"][1]
    row[field] = bad
    with pytest.raises(StatementError):
        parse_statement(ir_extra)


def test_same_physical_component_cannot_be_added_under_another_category(ir_extra):
    copy = deepcopy(_extra(ir_extra))
    copy["liability_component"]["category"] = "finansal_borclanmalar"
    ir_extra["line_items"]["ek_finansal_borclanmalar_kv"] = copy
    with pytest.raises(StatementError):
        parse_statement(ir_extra)


def test_existing_mapped_parent_row_cannot_be_reused_as_extra(ir_extra):
    ir_extra["line_items"]["kv_borclanmalar"] = deepcopy(_extra(ir_extra))
    with pytest.raises(StatementError):
        parse_statement(ir_extra)


def test_canonical_parent_cannot_include_extra_and_count_it_again(ir_extra):
    canonical = adapt_ir_parser_output(ir_extra)
    canonical["captions"]["kisa_vadeli_borclanmalar"] += 250
    with pytest.raises(StatementError, match="evidence sum differs"):
        parse_statement(canonical)


@pytest.mark.parametrize("field", ["sha256", "file", "fetched_at"])
def test_complete_source_provenance_required_for_positive_extensions(ir_extra, field):
    ir_extra["source"].pop(field)
    with pytest.raises(StatementError, match="document path, SHA-256"):
        parse_statement(ir_extra)


@pytest.mark.parametrize("value", ["unknown", "2026-04-02T10:00:00"])
def test_fetch_timestamp_must_be_recorded_with_timezone(ir_extra, value):
    ir_extra["source"]["fetched_at"] = value
    with pytest.raises(StatementError):
        parse_statement(ir_extra)


def test_unit_conflict_refuses_presentation_normalization(ir_extra):
    ir_extra["warnings"] = ["CONFLICTING unit declarations"]
    with pytest.raises(StatementError, match="unambiguous statement unit"):
        parse_statement(ir_extra)


def test_retained_evidence_survives_canonical_json_roundtrip(ir_extra):
    canonical = adapt_ir_parser_output(ir_extra)
    encoded = json.dumps(canonical, default=str)
    statement = parse_statement(json.loads(encoded))
    assert borc_i_sum(statement) == 350
    for key in BASE_BORC_SUSPECTS:
        assert statement.caption(key) == sum(
            Decimal(str(ir_extra["line_items"][code]["value"]))
            for code in _IR_PARSER_MAP[key] if code in ir_extra["line_items"])


@pytest.mark.parametrize("remove", [True, False])
def test_known_reconciled_debt_cannot_disappear_from_mapped_amounts(ir_extra, remove):
    if remove:
        del ir_extra["line_items"]["kv_borclanmalar"]
    else:
        ir_extra["line_items"]["kv_borclanmalar"]["value"] = 0
    with pytest.raises(StatementError, match="known debt sibling"):
        parse_statement(ir_extra)


def test_arithmetic_reconciliation_cannot_override_the_raw_current_column(ir_extra):
    extra = _extra(ir_extra)
    extra["value"] = 1
    siblings = extra["liability_component"]["section_reconciliation"]["sibling_rows"]
    siblings[1]["value"] = 1
    siblings[2]["value"] = 899  # sum still 1000, original printed cells remain 250/650
    with pytest.raises(StatementError, match="raw current amount"):
        parse_statement(ir_extra)


@pytest.mark.parametrize("overrides", [
    {"banka_kredileri": 900, "tahvil_ihraclari": 0},
    {"banka_kredileri": 900}, {"tahvil_ihraclari": 900},
    {"banka_kredileri": 200, "tahvil_ihraclari": 200},
])
def test_contradictory_known_debt_breakdown_cannot_be_discarded(ir_extra, overrides):
    canonical = adapt_ir_parser_output(ir_extra)
    canonical["breakdowns"] = {"borclanmalar": overrides}
    with pytest.raises(StatementError, match="known bank/bond debt exceeds"):
        parse_statement(canonical)


def test_whitespace_change_cannot_hide_parent_and_extra_overlap(ir_extra):
    parent = deepcopy(_extra(ir_extra))
    parent["caption_text"] += " "
    ir_extra["line_items"]["kv_borclanmalar"] = parent
    with pytest.raises(StatementError):
        parse_statement(ir_extra)


@pytest.mark.parametrize("field,bad", [("page", 3), ("section", "uv")])
def test_anchor_must_be_on_the_component_section_and_page(ir_extra, field, bad):
    ir_extra["line_items"]["toplam_kv_yukumlulukler"][field] = bad
    with pytest.raises(StatementError, match="anchor physical"):
        parse_statement(ir_extra)


def test_child_indent_cannot_masquerade_as_standalone_sibling(ir_extra):
    _extra(ir_extra)["liability_component"]["section_reconciliation"]["sibling_rows"][1]["x0"] = 999
    with pytest.raises(StatementError, match="indentation"):
        parse_statement(ir_extra)


def test_recognized_borrowing_sibling_cannot_be_marked_nonsuspect(ir_extra):
    _extra(ir_extra)["liability_component"]["section_reconciliation"]["sibling_rows"][0]["retained_code"] = None
    with pytest.raises(StatementError, match="retained code"):
        parse_statement(ir_extra)


def test_previous_period_cannot_be_selected_on_single_currency_page(ir_extra):
    _extra(ir_extra)["liability_component"]["section_reconciliation"]["current_amount_index"] = 1
    with pytest.raises(StatementError, match="current amount column"):
        parse_statement(ir_extra)


@pytest.mark.parametrize("ref,raw_prefix", [("4", ["[4]"]), ("10.2", ["10.2"]),
                                           ("3,16", ["3,", "16"])])
def test_explicit_source_note_reference_is_separated_without_guessing(ir_extra, ref, raw_prefix):
    extra = _extra(ir_extra)
    extra["raw_values"] = raw_prefix + ["250", "200"]
    extra["dipnot_ref"] = ref
    sibling = extra["liability_component"]["section_reconciliation"]["sibling_rows"][1]
    sibling.update(raw_values=extra["raw_values"], dipnot_ref=ref)
    assert borc_i_sum(parse_statement(ir_extra)) == 350


def test_multiple_proved_standalone_extras_are_counted_once(ir_extra):
    original = _extra(ir_extra)
    recon = original["liability_component"]["section_reconciliation"]
    row = {"row_index": 13, "caption_text": "Diğer finansal yükümlülükler", "value": 50,
           "raw_values": ["50", "40"], "dipnot_ref": None, "x0": 40.0,
           "retained_code": "ek_diger_finansal_yukumlulukler_kv"}
    recon["sibling_rows"][2].update(value=600, raw_values=["600", "550"])
    recon["sibling_rows"].append(row)
    second = {k: v for k, v in row.items() if k not in ("row_index", "x0", "retained_code")}
    second.update(page=2, section="kv", currency=None)
    second["liability_component"] = deepcopy(original["liability_component"])
    second["liability_component"].update(component_id="p2:kv:r13", category="diger_finansal_yukumlulukler")
    ir_extra["line_items"]["ek_diger_finansal_yukumlulukler_kv"] = second
    result = parse_statement(ir_extra)
    assert borc_i_sum(result) == 400
    assert result.caption("kisa_vadeli_borclanmalar") == 100
    assert result.caption("ek_kiralama_borclari") == 250
    assert result.caption("ek_diger_finansal_yukumlulukler") == 50


def test_explicit_nil_extra_sibling_needs_no_positive_optional_entry(ir_extra):
    recon = _extra(ir_extra)["liability_component"]["section_reconciliation"]
    recon["sibling_rows"].append({
        "row_index": 13, "caption_text": "Diğer finansal yükümlülükler", "value": 0,
        "raw_values": ["-", "-"], "dipnot_ref": None, "x0": 40.0,
        "retained_code": "ek_diger_finansal_yukumlulukler_kv"})
    assert borc_i_sum(parse_statement(ir_extra)) == 350


def test_unmapped_financial_sibling_cannot_claim_nonsuspect_code(ir_extra):
    sibling = _extra(ir_extra)["liability_component"]["section_reconciliation"]["sibling_rows"][2]
    sibling["caption_text"] = "Diğer finansal yükümlülükler ve benzerleri"
    with pytest.raises(StatementError, match="unmapped financial sibling"):
        parse_statement(ir_extra)


def test_current_column_proof_cannot_be_missing(ir_extra):
    _extra(ir_extra)["liability_component"]["section_reconciliation"].pop("current_amount_index")
    with pytest.raises(StatementError, match="current amount column"):
        parse_statement(ir_extra)


def test_unknown_currency_marker_cannot_enable_comparative_column_selection(ir_extra):
    _extra(ir_extra)["currency"] = False
    with pytest.raises(StatementError, match="currency-column proof"):
        parse_statement(ir_extra)
