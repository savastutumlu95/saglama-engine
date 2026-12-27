"""Adversarial publication-gate fixtures; no live archive or network required."""

from __future__ import annotations
import hashlib
import json
import subprocess
import sys
from copy import deepcopy
from datetime import datetime
from pathlib import Path
import pytest
import yaml
from saglama_engine.engine.publication import audit_publication, main
from saglama_engine.engine.rulesets import parse_ruleset
from saglama_engine.engine.screens import compute_olcum
from saglama_engine.engine.statements import REQUIRED_CAPTIONS, parse_statement


def _write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


@pytest.fixture
def archive(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    document = raw / "statement.pdf"
    document.write_bytes(b"synthetic fixture statement evidence, not a real financial report")
    source = {
        "file": str(document),
        "sha256": hashlib.sha256(document.read_bytes()).hexdigest(),
        "url": "https://example.invalid/statement.pdf",
        "fetched_at": "2026-07-17T12:34:56Z",
    }
    parsed = {
        "ticker": "TEST", "period_end": "2026-06-30", "unit": "TL",
        "captions": dict.fromkeys(REQUIRED_CAPTIONS, 0) | {"hasilat": 1000, "toplam_varliklar": 1000},
        "adjustments": {"B": {"total": 0, "exhaustive": True}},
        "sources": [source],
    }
    rules = {
        "ruleset_id": "test_rules", "version": "v1", "status": "active",
        "sources": {"primary": deepcopy(source)},
        "screens": [
            {"id": sid, "name": sid, "threshold": threshold, "comparator": "<=",
             "denominator": {"definition": denominator},
             "quote": {"text": "Synthetic primary quotation fixture.", "source": "primary",
                       "clause": "fixture 1", "pdf_page": 1}}
            for sid, threshold, denominator in (
                ("mahzurlu_gelir", 0.05, "toplam gelir"),
                ("faizli_varliklar", 0.33, "toplam varlıklar"),
                ("faizli_borclar", 0.33, "toplam varlıklar"),
            )
        ],
    }
    expected = compute_olcum(parse_statement(parsed), parse_ruleset(rules, tmp_path / "rules/test_rules.yaml"))
    row = {"ticker": "TEST", "olcum": expected.to_contract_olcum()}
    row["olcum"]["computed_at"] = "2026-07-18T12:00:00Z"
    config = {"parsed_dir": tmp_path / "parsed", "site_dir": tmp_path / "site",
              "rulesets_dir": tmp_path / "rules", "raw_dirs": [raw], "repo_root": tmp_path,
              "decision_at": "2026-09-05T00:00:00Z"}
    paths = {
        "parsed": config["parsed_dir"] / "TEST.json",
        "universe": config["site_dir"] / "universe.json",
        "detail": config["site_dir"] / "hisse/TEST.json",
        "rules": config["rulesets_dir"] / "test_rules.yaml",
        "document": document,
    }
    _write(paths["parsed"], parsed)
    _write(paths["universe"], {"companies": [row]})
    _write(paths["detail"], row)
    _write(config["site_dir"] / "meta.json", {
        "generated_at": "2026-07-18T12:00:00Z",
        "counts": {"companies": 1, "olcum": 1, "hisse_pages": 1},
    })
    _write(config["site_dir"] / "funds.json", {"funds": []})
    paths["rules"].parent.mkdir()
    paths["rules"].write_text(yaml.safe_dump(rules), encoding="utf-8")
    return config, paths, parsed, row, rules


def _codes(archive):
    return {finding.code for finding in audit_publication(**archive[0]).findings}


def _row(archive, row):
    _write(archive[1]["universe"], {"companies": [row]})
    _write(archive[1]["detail"], row)


def test_passes_zero_unknown_deductions_with_upper_bound_and_auditable_counts(archive):
    report = audit_publication(**archive[0])
    assert report.findings == []
    assert report.blocked is False
    assert report.counts["parsed_input_files"] == 1
    assert report.counts["site_company_rows"] == 1
    assert report.counts["site_measured_rows"] == 1
    assert report.counts["site_json_files"] == 4
    assert report.counts["executable_rules"] == 3
    assert report.to_dict()["evidence_status"] == "VERIFIED"
    assert all(len(record["sha256"]) == 64 for record in report.files)


@pytest.mark.parametrize("b", [None, {"total": 0, "exhaustive": False},
                               {"total": 90, "exhaustive": False},
                               {"total": 0, "exhaustive": "true"},
                               {"total": "NaN", "exhaustive": True},
                               {"total": -1, "exhaustive": True}])
def test_unknown_or_non_exhaustive_positive_b_blocks_even_when_bounded(archive, b):
    _, paths, parsed, _, _ = archive
    parsed["adjustments"] = {} if b is None else {"B": b}
    _write(paths["parsed"], parsed)
    report = audit_publication(**archive[0])
    finding = next(f for f in report.findings if f.code == "POSITIVE_NUMERATOR_B_UNPROVEN")
    # 2026-09-05 owner policy: a known 4B limit is DISCLOSED,
    # not a release blocker; --strict restores the research behaviour.
    assert finding.severity == "POLICY"
    assert finding.ticker == "TEST" and finding.period == "2026-06-30"
    assert finding.sha256 == hashlib.sha256(paths["parsed"].read_bytes()).hexdigest()
    assert finding in report.policy_findings
    assert audit_publication(**archive[0], strict=True).blocked is True


@pytest.mark.parametrize("code,kind", [("D", "gelir"), ("G", "varlik"), ("J", "borc")])
def test_unknown_deduction_requires_bound_label(archive, code, kind):
    _, paths, parsed, row, _ = archive
    parsed["adjustments"][code] = {"total": 0, "exhaustive": False}
    _write(paths["parsed"], parsed)
    row["olcum"]["ratios"][kind]["bounded"] = False
    _row(archive, row)
    assert "DEDUCTION_BOUND_UNLABELED" in _codes(archive)


@pytest.mark.parametrize("stamp", [None, "2026-06-30", "2026-07-17T12:34:56",
                                   "2026-07-17T12:34Z", "not a timestamp"])
def test_export_date_or_manifest_never_substitutes_for_exact_fetch(archive, stamp):
    config, _, _, row, _ = archive
    src = row["olcum"]["sources"][0]
    _write(config["raw_dirs"][0] / "manifest.json", {"entries": [deepcopy(src)]})
    src["date"] = "2026-06-30"
    if stamp is None:
        src.pop("fetched_at")
    else:
        src["fetched_at"] = stamp
    _row(archive, row)
    assert "TIMESTAMP_MISSING_OR_INVALID" in _codes(archive)


@pytest.mark.parametrize("field,value", [
    ("fetched_at", "2026-07-18T12:00:01Z"),
    ("published_at", "2026-07-19T12:00:00Z"),
])
def test_source_known_after_measurement_is_rejected_despite_later_release(archive, field, value):
    row = archive[3]
    row["olcum"]["sources"][0][field] = value
    _row(archive, row)
    assert "KNOWN_AT_TIME_VIOLATION" in _codes(archive)


def test_current_fetch_cannot_backdate_historical_decision(archive):
    config = dict(archive[0], decision_at="2024-07-01T00:00:00Z")
    report = audit_publication(**config)
    assert report.blocked
    assert any(f.code == "KNOWN_AT_TIME_VIOLATION" for f in report.findings)


def test_document_tampering_and_wrong_hash_fail_closed(archive):
    archive[1]["document"].write_bytes(b"modified bytes")
    assert "SOURCE_HASH_MISMATCH" in _codes(archive)


def test_source_hash_resolves_relocated_archive_by_manifest_not_url(archive):
    config, paths, parsed, row, rules = archive
    original = paths["document"]
    moved = original.parent / "different-name.pdf"
    original.rename(moved)
    source = parsed["sources"][0]
    source.pop("file")
    row["olcum"]["sources"] = [deepcopy(source)]
    rules["sources"]["primary"] = dict(source, file=str(moved))
    _write(original.parent / "manifest.json", {"documents": [dict(source, file=moved.name)]})
    _write(paths["parsed"], parsed)
    _row(archive, row)
    paths["rules"].write_text(yaml.safe_dump(rules), encoding="utf-8")
    assert audit_publication(**config).findings == []
    source["sha256"] = "f" * 64
    _write(paths["parsed"], parsed)
    assert "SOURCE_FILE_UNRESOLVED" in _codes(archive)


def test_hash_lookup_without_manifest_uses_actual_file_bytes(archive):
    _, paths, parsed, row, rules = archive
    for source in (parsed["sources"][0], row["olcum"]["sources"][0]):
        source.pop("file")
    _write(paths["parsed"], parsed)
    _row(archive, row)
    paths["rules"].write_text(yaml.safe_dump(rules), encoding="utf-8")
    assert _codes(archive) == set()


@pytest.mark.parametrize("mode,code", [
    ("reported", "RULE_QUOTE_REPORTED"),
    ("missing", "RULE_PRIMARY_QUOTE_MISSING"),
    ("empty_text", "RULE_PRIMARY_QUOTE_MISSING"),
    ("missing_source", "RULE_PRIMARY_SOURCE_MISSING"),
    ("secondary_source", "RULE_PRIMARY_SOURCE_UNVERIFIED"),
])
def test_rule_requires_primary_quoted_local_evidence(archive, mode, code):
    _, paths, _, _, rules = archive
    screen = rules["screens"][0]
    if mode == "reported":
        screen["quote_reported"] = screen.pop("quote")
    elif mode == "missing":
        screen.pop("quote")
    elif mode == "empty_text":
        screen["quote"]["text"] = "  "
    elif mode == "missing_source":
        screen["quote"]["source"] = "absent"
    else:
        rules["sources"]["primary"]["evidence_status"] = "REPORTED"
    paths["rules"].write_text(yaml.safe_dump(rules), encoding="utf-8")
    assert code in _codes(archive)


def test_executable_grace_band_needs_its_own_quote(archive):
    rules = archive[4]
    rules["grace_band"] = {"exceedance_tolerance": 0.10}
    archive[1]["rules"].write_text(yaml.safe_dump(rules), encoding="utf-8")
    assert "RULE_PRIMARY_QUOTE_MISSING" in _codes(archive)


def test_statement_source_hash_must_match_published_measurement(archive):
    row = archive[3]
    row["olcum"]["sources"][0]["sha256"] = "a" * 64
    _row(archive, row)
    assert "PUBLISHED_INPUT_UNRESOLVED" in _codes(archive)


def test_conflicting_duplicate_input_cannot_silently_select_first(archive):
    config, _, parsed, _, _ = archive
    _write(config["parsed_dir"] / "TEST_duplicate.json", dict(parsed, captions={"hasilat": 999}))
    assert "PUBLISHED_INPUT_UNRESOLVED" in _codes(archive)


def test_special_fiscal_label_must_be_preserved(archive):
    _, paths, parsed, row, _ = archive
    parsed["period_label"] = "2026/06"
    _write(paths["parsed"], parsed)
    assert "PUBLISHED_INPUT_UNRESOLVED" in _codes(archive)
    row["olcum"]["period"] = "2026/06"
    _row(archive, row)
    assert _codes(archive) == set()


def test_excluded_partial_parser_is_inventory_only_but_cannot_be_published(archive):
    config = archive[0]
    partial = {"ticker": "OTHER", "line_items": {}, "parse_confidence": "partial",
               "statement_date": "2026-06-30"}
    _write(config["parsed_dir"] / "OTHER.json", partial)
    report = audit_publication(**config)
    assert not report.blocked
    assert report.counts["parsed_rejected"] == 1
    partial["ticker"] = "TEST"
    _write(archive[1]["parsed"], partial)
    assert "PUBLISHED_INPUT_UNRESOLVED" in _codes(archive)


@pytest.mark.parametrize("mode,code", [
    ("stale", "SITE_MEASUREMENT_MISMATCH"),
    ("missing", "HISSE_PAGE_MISSING"),
    ("different", "SITE_MEASUREMENT_MISMATCH"),
    ("duplicate", "DUPLICATE_TICKER"),
])
def test_site_inventory_and_measurements_are_consistent(archive, mode, code):
    config, paths, _, row, _ = archive
    if mode == "stale":
        _write(config["site_dir"] / "hisse/OLD.json", {"ticker": "OLD", "olcum": None})
    elif mode == "missing":
        paths["detail"].unlink()
    elif mode == "different":
        _write(paths["detail"], dict(row, olcum=None))
    else:
        _write(paths["universe"], {"companies": [row, row]})
    assert code in _codes(archive)


def test_missing_directories_and_malformed_files_block(archive):
    archive[1]["parsed"].write_text("{broken", encoding="utf-8")
    archive[1]["rules"].unlink()
    (archive[0]["site_dir"] / "funds.json").unlink()
    codes = _codes(archive)
    assert {"FILE_UNREADABLE", "RULESETS_MISSING", "SITE_ARTIFACT_MISSING"} <= codes


def test_audit_is_read_only_and_does_not_open_network_or_database(archive, monkeypatch):
    import socket
    import sqlite3

    def forbidden(*args, **kwargs):
        raise AssertionError("network/database access forbidden")

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(sqlite3, "connect", forbidden)
    root = archive[0]["repo_root"]
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file()}
    assert not audit_publication(**archive[0]).blocked
    after = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file()}
    assert before == after


@pytest.mark.parametrize("decision", ["2026-09-05", datetime(2026, 9, 5), "2026-09-05T00:00:00"])
def test_decision_clock_cannot_be_date_only_or_naive(archive, decision):
    with pytest.raises(ValueError, match="timezone-aware"):
        audit_publication(**dict(archive[0], decision_at=decision))


def _cli_args(config):
    return ["--parsed-dir", str(config["parsed_dir"]), "--site-dir", str(config["site_dir"]),
            "--rulesets-dir", str(config["rulesets_dir"]), "--raw-dir", str(config["raw_dirs"][0]),
            "--repo-root", str(config["repo_root"]), "--decision-at", config["decision_at"]]


def test_cli_machine_readable_nonzero_on_blocked(archive, capsys):
    assert main(_cli_args(archive[0])) == 0
    assert json.loads(capsys.readouterr().out)["blocked"] is False
    archive[1]["document"].write_bytes(b"tampered")
    assert main(_cli_args(archive[0])) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["blocked"] is True
    assert report["findings"][0]["severity"] == "STOP-SHIP"


def test_python_module_entry_point(archive):
    result = subprocess.run([sys.executable, "-m", "saglama_engine.engine.publication",
                             *_cli_args(archive[0])], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["counts"]["site_measured_rows"] == 1


@pytest.mark.parametrize("value", [-1000000, float("nan"), float("inf"), None, "unknown"])
def test_impossible_published_ratios_are_blocked_even_with_exhaustive_inputs(archive, value):
    _, paths, parsed, row, _ = archive
    for code in ("D", "G", "J"):
        parsed["adjustments"][code] = {"total": 0, "exhaustive": True}
    _write(paths["parsed"], parsed)
    row["olcum"]["ratios"]["gelir"]["value_pct"] = value
    _row(archive, row)
    assert "PUBLISHED_RATIO_INVALID" in _codes(archive)


@pytest.mark.parametrize("field,value", [("value_pct", 12), ("threshold_pct", 99), ("bounded", False)])
def test_positive_fabricated_ratio_cannot_pass_native_recomputation(archive, field, value):
    row = archive[3]
    row["olcum"]["ratios"]["gelir"][field] = value
    _row(archive, row)
    assert "MEASUREMENT_RECOMPUTATION_MISMATCH" in _codes(archive)


def test_fabricated_status_is_recomputed(archive):
    row = archive[3]
    row["olcum"]["status"] = "degil"
    _row(archive, row)
    assert "MEASUREMENT_RECOMPUTATION_MISMATCH" in _codes(archive)


def test_omitted_secondary_late_source_cannot_make_export_known_earlier(archive):
    config, paths, parsed, row, _ = archive
    extra = config["raw_dirs"][0] / "secondary.pdf"
    extra.write_bytes(b"synthetic second source")
    parsed["sources"].append({"file": str(extra), "sha256": hashlib.sha256(extra.read_bytes()).hexdigest(),
                              "fetched_at": "2026-07-19T00:00:00Z"})
    _write(paths["parsed"], parsed)
    assert "PUBLISHED_INPUT_UNRESOLVED" in _codes(archive)
    row["olcum"]["sources"] = deepcopy(parsed["sources"])
    row["olcum"]["sources"][1]["fetched_at"] = "2026-07-17T00:00:00Z"
    _row(archive, row)
    # A fabricated export clock cannot override the actual parsed-source clock.
    assert "KNOWN_AT_TIME_VIOLATION" in _codes(archive)


def test_manifest_exact_fetch_identity_blocks_invented_earlier_clock(archive):
    config, _, parsed, _, _ = archive
    source = dict(parsed["sources"][0], fetched_at="2026-07-19T00:00:00Z")
    _write(config["raw_dirs"][0] / "manifest.json", {"entries": [source]})
    assert "SOURCE_FETCH_MANIFEST_MISMATCH" in _codes(archive)


def test_old_full_parser_cache_requires_current_parser_reparse(archive):
    paths = archive[1]
    _write(paths["parsed"], {"ticker": "TEST", "line_items": {}, "parse_confidence": "full",
                              "parser_version": "obsolete-fixture-version", "statement_date": "2026-06-30"})
    assert "PARSER_CACHE_STALE" in _codes(archive)


def test_a_reading_without_the_section_check_stops_the_release(archive):
    """24.12.2026 (an outside review): a statement that lost its largest loan line was measured as complete."""
    from saglama_engine.ir.parse import PARSER_VERSION

    paths = archive[1]
    bare = {"ticker": "TEST", "line_items": {}, "parse_confidence": "full", "parser_version": PARSER_VERSION, "statement_date": "2026-06-30"}
    _write(paths["parsed"], bare)
    codes = _codes(archive)
    assert "SECTION_CHECK_MISSING" in codes and "PARSER_CACHE_STALE" not in codes
    _write(paths["parsed"], {**bare, "bolumler": {"surum": "1"}})
    assert "SECTION_CHECK_MISSING" not in _codes(archive)


def test_gutted_but_valid_json_export_objects_do_not_pass(archive):
    config, paths, _, _, _ = archive
    _write(paths["universe"], {})
    _write(config["site_dir"] / "meta.json", {})
    _write(config["site_dir"] / "funds.json", {})
    assert {"UNIVERSE_INVALID", "TIMESTAMP_MISSING_OR_INVALID", "SITE_COUNTS_INVALID",
            "FUNDS_CONTRACT_INVALID"} <= _codes(archive)


@pytest.mark.parametrize("field,value", [("method_version", []), ("ratios", []), ("status", [])])
def test_malformed_measurement_field_types_report_instead_of_crash(archive, field, value):
    row = archive[3]
    row["olcum"][field] = value
    _row(archive, row)
    assert audit_publication(**archive[0]).blocked


def test_malformed_meta_counts_report_instead_of_crash(archive):
    config = archive[0]
    _write(config["site_dir"] / "meta.json", {"generated_at": "2026-07-18T12:00:00Z", "counts": ["bad"]})
    assert "SITE_COUNTS_INVALID" in _codes(archive)


def test_missing_ratio_values_cannot_pass(archive):
    row = archive[3]
    row["olcum"]["ratios"] = {kind: {"bounded": True} for kind in ("gelir", "varlik", "borc")}
    _row(archive, row)
    assert "PUBLISHED_RATIO_INVALID" in _codes(archive)


def test_purification_numeric_dividend_claim_is_explicitly_blocked(archive):
    row = archive[3]
    row["arindirma"] = {"oran_pct": 0, "method": "temettu", "note": "test fixture"}
    _write(archive[1]["detail"], row)
    assert "PURIFICATION_METHOD_UNSUPPORTED" in _codes(archive)


def test_rule_source_observed_after_computation_cannot_be_backdated_by_release(archive):
    _, paths, _, _, rules = archive
    # Measurement source remains available on July17; only the rule evidence is later.
    rules["sources"]["primary"]["fetched_at"] = "2026-07-19T00:00:00Z"
    paths["rules"].write_text(yaml.safe_dump(rules), encoding="utf-8")
    report = audit_publication(**archive[0])
    assert report.blocked
    assert any(f.code == "KNOWN_AT_TIME_VIOLATION" and f.path == str(paths["rules"])
               and f.ticker == "TEST" for f in report.findings)


def test_bare_list_curated_manifest_format_resolves_successful_fetches(archive):
    config, paths, parsed, row, _ = archive
    source = parsed["sources"][0]
    manifest = config["raw_dirs"][0] / "curated_sources" / "manifest.json"
    manifest.parent.mkdir()
    source_file = paths["document"]
    relocated = manifest.parent / source_file.name
    relocated.write_bytes(source_file.read_bytes())
    records = [
        {"file": "failed.html", "url": "https://example.invalid/failed", "saved": False,
         "error": "Synthetic failed-fetch fixture", "fetched_at": "2026-07-17T12:00:00Z"},
        dict(source, file=relocated.name, saved=True, http_status=200),
    ]
    manifest.write_text(json.dumps(records), encoding="utf-8")
    # Parser/export sources may resolve the archived bytes by hash, without a filename.
    source.pop("file")
    row["olcum"]["sources"][0].pop("file")
    _write(paths["parsed"], parsed)
    _row(archive, row)
    report = audit_publication(**config)
    assert report.findings == []
    assert report.counts["raw_manifest_files"] == 1


def _recompute_fixture(archive):
    _, paths, parsed, row, rules = archive
    row["olcum"] = compute_olcum(parse_statement(parsed), parse_ruleset(rules, paths["rules"])).to_contract_olcum()
    row["olcum"]["computed_at"] = "2026-07-18T12:00:00Z"
    _write(paths["parsed"], parsed)
    _row(archive, row)
    return row


@pytest.mark.parametrize("unit,multiplier", [("TL", 1), ("bin TL", 1000), ("milyon TL", 1000000)])
def test_valid_native_amounts_preserve_full_tl_scale_and_denominator_kind(archive, unit, multiplier):
    parsed = archive[2]
    parsed["unit"] = unit
    parsed["captions"].update({"finansman_gelirleri": 12, "nakit_ve_nakit_benzerleri": 33,
                               "kisa_vadeli_borclanmalar": 55})
    row = _recompute_fixture(archive)
    ratios = row["olcum"]["ratios"]
    assert ratios["gelir"]["numerator_try"] == 12 * multiplier
    assert ratios["gelir"]["denominator_try"] == 1012 * multiplier
    assert ratios["gelir"]["denominator_kind"] == "total_income"
    assert ratios["varlik"]["numerator_try"] == 33 * multiplier
    assert ratios["borc"]["numerator_try"] == 55 * multiplier
    for kind in ("varlik", "borc"):
        assert ratios[kind]["denominator_try"] == 1000 * multiplier
        assert ratios[kind]["denominator_kind"] == "total_assets"
    assert _codes(archive) == set()


@pytest.mark.parametrize("unit,conflict", [("belirtilmemiş", False), ("bin USD", False), ("bin TL", True)])
def test_null_amounts_match_native_but_conflicting_source_still_blocks(archive, unit, conflict):
    archive[2].update(unit=unit, unit_conflict=conflict)
    row = _recompute_fixture(archive)
    for ratio in row["olcum"]["ratios"].values():
        assert ratio["numerator_try"] is None
        assert ratio["denominator_try"] is None
    codes = _codes(archive)
    assert codes == ({"SOURCE_UNIT_CONFLICT"} if conflict else set())


@pytest.mark.parametrize("field", ["numerator_try", "denominator_try", "denominator_kind"])
@pytest.mark.parametrize("unit", ["TL", "belirtilmemiş"])
def test_additive_amount_fields_are_required_even_when_native_amount_is_null(archive, field, unit):
    archive[2]["unit"] = unit
    row = _recompute_fixture(archive)
    row["olcum"]["ratios"]["gelir"].pop(field)
    _row(archive, row)
    codes = _codes(archive)
    expected_code = "PUBLISHED_DENOMINATOR_KIND_INVALID" if field == "denominator_kind" else "PUBLISHED_AMOUNT_MISSING"
    assert expected_code in codes
    assert "MEASUREMENT_RECOMPUTATION_MISMATCH" in codes


@pytest.mark.parametrize("kind", ["gelir", "varlik", "borc"])
@pytest.mark.parametrize("field,forged", [("numerator_try", 123), ("denominator_try", 999),
                                        ("denominator_kind", "market_cap")])
def test_forged_amount_or_plausible_wrong_denominator_kind_fails_exact_recomputation(archive, kind, field, forged):
    row = archive[3]
    row["olcum"]["ratios"][kind][field] = forged
    _row(archive, row)
    report = audit_publication(**archive[0])
    assert any(f.code == "MEASUREMENT_RECOMPUTATION_MISMATCH" and f"ratios.{kind}.{field}" in f.detail
               for f in report.findings)


@pytest.mark.parametrize("field", ["numerator_try", "denominator_try"])
@pytest.mark.parametrize("forged", [True, False, "0", [], {}, -1, float("nan"), float("inf")])
def test_amounts_reject_non_numeric_nonfinite_negative_and_boolean_values(archive, field, forged):
    row = archive[3]
    row["olcum"]["ratios"]["gelir"][field] = forged
    _row(archive, row)
    assert "PUBLISHED_AMOUNT_INVALID" in _codes(archive)


@pytest.mark.parametrize("field", ["numerator_try", "denominator_try"])
def test_known_unit_cannot_suppress_proven_amount_with_null(archive, field):
    row = archive[3]
    row["olcum"]["ratios"]["gelir"][field] = None
    _row(archive, row)
    assert "MEASUREMENT_RECOMPUTATION_MISMATCH" in _codes(archive)


@pytest.mark.parametrize("field", ["numerator_try", "denominator_try"])
def test_unknown_unit_cannot_publish_invented_numeric_tl_amount(archive, field):
    archive[2]["unit"] = "belirtilmemiş"
    row = _recompute_fixture(archive)
    row["olcum"]["ratios"]["gelir"][field] = 1000
    _row(archive, row)
    assert "MEASUREMENT_RECOMPUTATION_MISMATCH" in _codes(archive)


@pytest.mark.parametrize("forged", [None, [], {}, False, "total_equity"])
def test_denominator_kind_must_be_explicit_and_valid(archive, forged):
    row = archive[3]
    row["olcum"]["ratios"]["gelir"]["denominator_kind"] = forged
    _row(archive, row)
    assert "PUBLISHED_DENOMINATOR_KIND_INVALID" in _codes(archive)


def test_zero_denominator_amount_is_invalid_even_with_valid_ratio(archive):
    row = archive[3]
    row["olcum"]["ratios"]["gelir"]["denominator_try"] = 0
    _row(archive, row)
    assert "PUBLISHED_AMOUNT_INVALID" in _codes(archive)


def test_positive_exact_try_amount_cannot_underflow_to_exported_zero(archive):
    archive[2]["captions"]["nakit_ve_nakit_benzerleri"] = "1e-324"
    row = _recompute_fixture(archive)
    assert row["olcum"]["ratios"]["varlik"]["numerator_try"] == 0
    assert "NATIVE_AMOUNT_UNREPRESENTABLE" in _codes(archive)


def test_try_scale_overflow_reports_instead_of_crashing(archive):
    _, paths, parsed, _, _ = archive
    parsed["unit"] = "milyon TL"
    parsed["captions"].update(hasilat="1e999999", toplam_varliklar="1e999999")
    _write(paths["parsed"], parsed)
    assert "MEASUREMENT_ENGINE_REJECTED" in _codes(archive)


def test_native_float_overflow_is_not_an_exportable_amount(archive):
    archive[2]["captions"].update(hasilat="1e309", toplam_varliklar="1e309")
    _recompute_fixture(archive)
    assert "NATIVE_AMOUNT_UNREPRESENTABLE" in _codes(archive)


@pytest.mark.parametrize("conflict", ["false", 1, []])
def test_conflict_null_exception_cannot_be_enabled_by_non_boolean_flag(archive, conflict):
    archive[2]["unit_conflict"] = conflict
    _recompute_fixture(archive)
    assert "STATEMENT_SHAPE_INVALID" in _codes(archive)


def test_ir_conflicting_unit_warning_blocks_without_explicit_conflict_flag(archive):
    from saglama_engine.ir.parse import PARSER_VERSION

    _, paths, parsed, _, _ = archive
    _write(paths["parsed"], {
        "ticker": "TEST", "statement_date": "2026-06-30", "unit": "bin TL",
        "line_items": {
            "toplam_varliklar": {"value": 1000}, "hasilat": {"value": 1000},
            "toplam_kv_yukumlulukler": {"value": 500}, "toplam_uv_yukumlulukler": {"value": 100},
        },
        "source": parsed["sources"][0], "parse_confidence": "full", "parser_version": PARSER_VERSION,
        "warnings": ["CONFLICTING unit declarations across statement pages: 'bin TL' and 'milyon TL'"],
    })
    report = audit_publication(**archive[0])
    finding = next(f for f in report.findings if f.code == "SOURCE_UNIT_CONFLICT")
    # unit conflict leaves TRY amounts null (ratios are within-statement) → disclosed, not blocking
    assert finding.severity == "POLICY"
    assert finding.ticker == "TEST"
    assert finding.period == "2026-06-30"
    assert finding.path == str(paths["parsed"])
    assert audit_publication(**archive[0], strict=True).blocked is True
    assert finding.sha256 == hashlib.sha256(paths["parsed"].read_bytes()).hexdigest()


def test_policy_findings_disclose_but_integrity_findings_block(archive):
    """The 2026-09-05 split: policy findings never block alone; any integrity
    finding (here: a source hash that matches no local bytes) blocks."""
    _, paths, parsed, row, _ = archive
    report = audit_publication(**archive[0])
    assert all(f.severity in ("POLICY", "STOP-SHIP") for f in report.findings)
    if report.findings and all(not f.blocking for f in report.findings):
        assert report.blocked is False
        assert report.to_dict()["policy_finding_count"] == len(report.findings)
        assert report.to_dict()["integrity_finding_count"] == 0
    row["olcum"]["sources"][0]["sha256"] = "0" * 64
    _row(archive, row)
    broken = audit_publication(**archive[0])
    assert broken.blocked is True
    assert any(f.blocking for f in broken.findings)


# --------------------------------------------------------------------------- #
# official index changes (site/donemler.json) and the new record fields
# --------------------------------------------------------------------------- #
ANNOUNCEMENT = b"%PDF-1.4 synthetic periodic-change announcement"
ANNOUNCEMENT_SHA = hashlib.sha256(ANNOUNCEMENT).hexdigest()


def _period_site(archive, *, event: bool = True) -> dict:
    """An archived announcement PDF with its manifest, a period naming TEST, and
    (by default) the matching dated event on TEST's record."""
    config, paths, _, row, _ = archive
    rules = config["raw_dirs"][0] / "rules"
    rules.mkdir()
    (rules / "duyuru.pdf").write_bytes(ANNOUNCEMENT)
    _write(rules / "manifest.json", {"documents": [{
        "file": "duyuru.pdf", "url": "https://www.borsaistanbul.com/files/duyuru.pdf",
        "fetched_at": "2026-07-17T12:00:00Z", "http_status": 200, "sha256": ANNOUNCEMENT_SHA}]})
    period = {
        "donem_kodu": "2026-05",
        "donem": {"ad": "Mayıs – Eylül 2026", "baslangic": "2026-05-01", "bitis": "2026-09-30"},
        "ilan": {"tarih": "2026-04-27", "kap_bildirim": "1", "kap_url": "https://www.kap.org.tr/tr/Bildirim/1"},
        "kaynak": {"label": "Borsa İstanbul duyurusu", "url": "https://www.borsaistanbul.com/files/duyuru.pdf",
                   "file": "data/raw/rules/duyuru.pdf", "sha256": ANNOUNCEMENT_SHA,
                   "fetched_at": "2026-07-17T12:00:00Z"},
        "endeksler": {"XKTUM": {"alinan": ["TEST"], "cikarilan": [], "yedek": []}},
        "donem_ici": [{"etkin_tarih": "2026-06-01", "kod": "TEST", "olay": "endekse_alindi",
                       "endeksler": ["XK100"], "neden": None, "aciklama": "Örnek.",
                       "kaynak": {"label": "KAP bildirimi 2", "url": "https://www.kap.org.tr/tr/Bildirim/2",
                                  "date": "2026-05-29"}}],
    }
    _write(config["site_dir"] / "donemler.json", {"guncel": "2026-05", "donemler": [period]})
    detail = dict(row)
    if event:
        detail["timeline"] = [{"date": "2026-05-01", "event": "endekse_alindi", "detail": "BIST Katılım Tüm",
                               "source": {"label": "Borsa İstanbul duyurusu",
                                          "url": "https://www.borsaistanbul.com/files/duyuru.pdf"}}]
    _write(paths["detail"], detail)
    return period


def _rewrite_period(archive, period: dict) -> None:
    _write(archive[0]["site_dir"] / "donemler.json", {"guncel": period["donem_kodu"], "donemler": [period]})


def test_period_file_with_archived_announcement_passes(archive):
    _period_site(archive)
    report = audit_publication(**archive[0])
    assert report.findings == []
    assert report.counts["donem_periods"] == 1
    assert report.counts["site_json_files"] == 5


def test_period_file_announcement_must_match_its_archived_bytes_and_fetch(archive):
    period = _period_site(archive)
    period["kaynak"]["fetched_at"] = "2026-07-17T12:00:01Z"
    _rewrite_period(archive, period)
    assert "SOURCE_FETCH_MANIFEST_MISMATCH" in _codes(archive)
    period["kaynak"]["fetched_at"] = "2026-07-17T12:00:00Z"
    period["kaynak"]["sha256"] = "1" * 64
    _rewrite_period(archive, period)
    report = audit_publication(**archive[0])
    assert report.blocked and {"SOURCE_FILE_UNRESOLVED", "SOURCE_HASH_MISMATCH"} & {f.code for f in report.findings}


def test_period_names_must_have_records_and_events(archive):
    period = _period_site(archive, event=False)
    assert "OFFICIAL_EVENT_MISSING" in _codes(archive)
    period["endeksler"]["XKTUM"]["cikarilan"] = ["GONE"]
    _rewrite_period(archive, period)
    report = audit_publication(**archive[0])
    missing = [f for f in report.findings if f.code == "DONEM_TICKER_MISSING"]
    assert [f.ticker for f in missing] == ["GONE"] and missing[0].severity == "STOP-SHIP"


def test_intra_period_rows_need_a_dated_https_source(archive):
    period = _period_site(archive)
    period["donem_ici"][0]["kaynak"] = {"label": "KAP bildirimi 2", "url": "http://kap.org.tr/2"}
    _rewrite_period(archive, period)
    assert "DONEM_ROW_SOURCE_MISSING" in _codes(archive)
    _write(archive[0]["site_dir"] / "donemler.json", {"donemler": "2026-05"})
    assert "DONEMLER_INVALID" in _codes(archive)


def test_kap_unvan_must_match_between_universe_and_record(archive):
    _, paths, _, row, _ = archive
    _row(archive, {**row, "kap_unvan": "TEST SANAYİ A.Ş."})
    assert audit_publication(**archive[0]).findings == []
    _write(paths["detail"], {**row, "kap_unvan": "BAŞKA A.Ş."})
    assert "SITE_MEASUREMENT_MISMATCH" in _codes(archive)
