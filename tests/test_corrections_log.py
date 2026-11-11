"""Adversarial correction admission with explicitly SYNTHETIC file bytes."""

from __future__ import annotations
import copy
import hashlib
import json
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import pytest
from saglama_engine.engine.duzeltmeler import (
    CorrectionIntegrityError, contract_block, load_corrections, notes_by_ticker, retraction_reasons,
)


@pytest.fixture
def case(tmp_path: Path):
    root = tmp_path / "repository"
    pipeline = root / "saglama/pipeline"
    source = pipeline / "data/raw/SYNTHETIC.txt"
    source.parent.mkdir(parents=True)
    content = b"SYNTHETIC testing document; no real issuer claim.\n"
    source.write_bytes(content)
    curated = pipeline / "data/curated"
    curated.mkdir()
    entry = {"ticker": "TEST", "date": "2020-01-02", "action": "olcum_geri_cekildi",
             "status": "acik", "ozet": "SYNTHETIC summary", "gerekce": "SYNTHETIC explanation",
             "kanit": {"file": "data/raw/SYNTHETIC.txt", "sha256": hashlib.sha256(content).hexdigest(),
                       "pages": [1]}}
    return root, curated, source, entry


def _save(case, entries=None):
    _, curated, _, entry = case
    path = curated / "duzeltmeler.json"
    path.write_text(json.dumps({"dataset": "duzeltmeler", "entries": [entry] if entries is None else entries}),
                    encoding="utf-8")
    return path


def _load(case, *, as_of=date(2020, 1, 2)):
    return load_corrections(case[1], repo_root=case[0], as_of=as_of)


def test_valid_entries_and_additive_fields_retained_without_mutation(case):
    entry = case[3]
    entry["extension"] = {"label": "SYNTHETIC", "n": 1}
    note = copy.deepcopy(entry)
    note["action"] = "not"
    _save(case, [entry, note])
    before = (case[1] / "duzeltmeler.json").read_bytes()
    result = _load(case)
    assert result == [entry, note]
    assert (case[1] / "duzeltmeler.json").read_bytes() == before
    assert contract_block(result, "2020-01-02") == {"built_at": "2020-01-02", "entries": result}
    assert notes_by_ticker(result) == {"TEST": result}
    assert "geri çekildi" in retraction_reasons(result)["TEST"]


@pytest.mark.parametrize("field", ["ticker", "date", "action", "status", "ozet", "gerekce", "kanit"])
def test_each_required_field_missing_fails_closed(case, field):
    del case[3][field]
    _save(case)
    with pytest.raises(CorrectionIntegrityError):
        _load(case)


@pytest.mark.parametrize("field", ["ticker", "action", "status", "ozet", "gerekce"])
@pytest.mark.parametrize("invalid", ["", " \t", None, True, 12, [], {}])
def test_required_text_rejects_blank_or_wrong_shape(case, field, invalid):
    case[3][field] = invalid
    _save(case)
    with pytest.raises(CorrectionIntegrityError):
        _load(case)


@pytest.mark.parametrize("ticker", ["test", " TEST", "TEST ", "T/EST", "TEST\n", "İŞCTR"])
def test_noncanonical_ticker_cannot_bypass_retraction_match(case, ticker):
    case[3]["ticker"] = ticker
    _save(case)
    with pytest.raises(CorrectionIntegrityError):
        _load(case)


@pytest.mark.parametrize("stamp", ["20200102", "2020-W01-4", "2020-1-2", "2020-02-30", "2020-01-02T00:00:00Z",
                                   "2020-01-02 ", "2020-01-02\n", 20200102, None, True])
def test_noncanonical_or_invalid_dates_fail_closed(case, stamp):
    case[3]["date"] = stamp
    _save(case)
    with pytest.raises(CorrectionIntegrityError):
        _load(case)


@pytest.mark.parametrize("digest", ["truthy", "ab" * 31, "ab" * 33, "z" * 64, 1, True, None, [], "a" * 64 + "\n"])
def test_hash_must_be_complete_hex(case, digest):
    case[3]["kanit"]["sha256"] = digest
    _save(case)
    with pytest.raises(CorrectionIntegrityError):
        _load(case)


def test_uppercase_digest_allowed_but_not_rewritten(case):
    case[3]["kanit"]["sha256"] = case[3]["kanit"]["sha256"].upper()
    _save(case)
    assert _load(case)[0] == case[3]


@pytest.mark.parametrize("damage", ["missing", "changed", "empty", "directory"])
def test_evidence_bytes_must_exist_and_match(case, damage):
    source = case[2]
    if damage == "missing":
        source.unlink()
    elif damage == "changed":
        source.write_bytes(b"SYNTHETIC tampered bytes\n")
    elif damage == "empty":
        source.write_bytes(b"")
        case[3]["kanit"]["sha256"] = hashlib.sha256(b"").hexdigest()
    else:
        source.unlink()
        source.mkdir()
    _save(case)
    with pytest.raises(CorrectionIntegrityError):
        _load(case)


@pytest.mark.parametrize("filename", ["/tmp/source.pdf", "../source.pdf", "data/../source.pdf", "data//raw/SYNTHETIC.txt",
                                       "./data/raw/SYNTHETIC.txt", "data\\raw\\source.pdf", "C:/source.pdf",
                                       "file:///tmp/source.pdf", "data/raw/\x00source", "data/raw/./SYNTHETIC.txt"])
def test_noncanonical_or_escaping_paths_fail_closed(case, filename):
    case[3]["kanit"]["file"] = filename
    _save(case)
    with pytest.raises(CorrectionIntegrityError):
        _load(case)


def test_symlink_escape_rejected_even_with_matching_hash(case):
    root, _, source, _ = case
    outside = root.parent / "SYNTHETIC-outside.txt"
    outside.write_bytes(source.read_bytes())
    source.unlink()
    source.symlink_to(outside)
    _save(case)
    with pytest.raises(CorrectionIntegrityError, match="escapes"):
        _load(case)


def test_pipeline_symlink_escape_rejected_even_with_matching_hash(case):
    root, _, source, entry = case
    outside = root.parent / "outside"
    outside.mkdir()
    evidence = outside / "source.txt"
    evidence.write_bytes(source.read_bytes())
    link = source.parent / "linked"
    link.symlink_to(outside, target_is_directory=True)
    entry["kanit"]["file"] = "data/raw/linked/source.txt"
    _save(case)
    with pytest.raises(CorrectionIntegrityError, match="escapes"):
        _load(case)


@pytest.mark.parametrize("pages", [[], [0], [-1], [True], [1.0], ["1"], [1, 1], None, {}, "1"])
def test_invalid_page_shapes_fail_closed(case, pages):
    case[3]["kanit"]["pages"] = pages
    _save(case)
    with pytest.raises(CorrectionIntegrityError):
        _load(case)


@pytest.mark.parametrize("raw", ["{", "[]", "null", "true", "42", '{"dataset":"duzeltmeler"}',
                                  '{"dataset":"wrong","entries":[]}',
                                  '{"dataset":"duzeltmeler","entries":null}',
                                  '{"dataset":"duzeltmeler","entries":{}}',
                                  '{"dataset":"duzeltmeler","entries":[null]}',
                                  '{"dataset":"duzeltmeler","entries":[[]]}',
                                  '{"dataset":"duzeltmeler","entries":[true]}',
                                  '{"dataset":"duzeltmeler","entries":[],"built_at":"2020-02-30"}',
                                  '{"dataset":"duzeltmeler","entries":[],"x":NaN}',
                                  '{"dataset":"duzeltmeler","entries":[],"x":Infinity}',
                                  '{"dataset":"duzeltmeler","entries":[],"x":-Infinity}',
                                  '{"dataset":"duzeltmeler","entries":[1],"entries":[]}'])
def test_invalid_present_dataset_never_silently_becomes_empty(case, raw):
    (case[1] / "duzeltmeler.json").write_text(raw, encoding="utf-8")
    with pytest.raises(CorrectionIntegrityError):
        _load(case)


def test_duplicate_nested_action_cannot_turn_retraction_into_note(case):
    path = _save(case)
    raw = path.read_text()
    path.write_text(raw.replace('"action": "olcum_geri_cekildi"', '"action": "olcum_geri_cekildi", "action": "not"'))
    with pytest.raises(CorrectionIntegrityError, match="duplicate"):
        _load(case)


@pytest.mark.parametrize("location", ["summary", "additive_value", "additive_key"])
def test_lone_surrogates_rejected_before_utf8_export(case, location):
    bad = "SYNTHETIC bad\ud800text"
    if location == "summary":
        case[3]["ozet"] = bad
    elif location == "additive_value":
        case[3]["extension"] = bad
    else:
        case[3][bad] = "SYNTHETIC"
    _save(case)
    with pytest.raises(CorrectionIntegrityError, match="UTF-8 JSON"):
        _load(case)


def test_numeric_overflow_cannot_publish_nonstandard_infinity(case):
    path = _save(case)
    path.write_text(path.read_text().replace('"entries":', '"overflow": 1e10000, "entries":'))
    with pytest.raises(CorrectionIntegrityError, match="UTF-8 JSON"):
        _load(case)


@pytest.mark.parametrize("damage", ["directory", "dangling_symlink", "invalid_utf8"])
def test_present_unreadable_log_is_not_missing_legacy_dataset(case, damage):
    path = case[1] / "duzeltmeler.json"
    if damage == "directory":
        path.mkdir()
    elif damage == "dangling_symlink":
        path.symlink_to(case[1] / "missing.json")
    else:
        path.write_bytes(b"\xff")
    with pytest.raises(CorrectionIntegrityError):
        _load(case)


def test_missing_log_and_explicit_empty_log_preserve_legacy_contract(case):
    assert _load(case) == []
    _save(case, [])
    assert _load(case) == []


def test_nonregular_dataset_is_rejected_without_opening_it(case, monkeypatch):
    path = case[1] / "duzeltmeler.json"
    os.mkfifo(path)

    def forbidden_read(*args, **kwargs):
        raise AssertionError("must reject FIFO before reading")

    monkeypatch.setattr(Path, "read_text", forbidden_read)
    with pytest.raises(CorrectionIntegrityError, match="regular file"):
        _load(case)


def test_curated_directory_cannot_be_a_file(case):
    case[1].rmdir()
    case[1].write_text("SYNTHETIC invalid configuration", encoding="utf-8")
    with pytest.raises(CorrectionIntegrityError, match="inaccessible"):
        _load(case)


def test_date_cutoff_excludes_future_valid_records_in_every_contract_surface(case):
    future = copy.deepcopy(case[3])
    future["ticker"] = "NEXT"
    future["date"] = "2020-01-03"
    _save(case, [case[3], future])
    entries = _load(case)
    assert [entry["ticker"] for entry in entries] == ["TEST"]
    assert set(retraction_reasons(entries)) == {"TEST"}
    assert set(notes_by_ticker(entries)) == {"TEST"}
    assert contract_block(entries, "2020-01-02")["entries"] == [case[3]]
    assert _load(case, as_of=date(2020, 1, 1)) == []


def test_future_requested_date_is_clamped_to_current_utc_day(case):
    tomorrow = datetime.now(timezone.utc).date() + timedelta(days=1)
    case[3]["date"] = tomorrow.isoformat()
    _save(case)
    assert _load(case, as_of=tomorrow) == []
    assert load_corrections(case[1], repo_root=case[0]) == []


def test_future_invalid_entry_still_fails_integrity(case):
    case[3]["date"] = "2099-01-01"
    case[3]["kanit"]["sha256"] = "truthy"
    _save(case)
    with pytest.raises(CorrectionIntegrityError):
        _load(case)


def test_valid_prefix_not_returned_when_later_row_invalid(case):
    bad = copy.deepcopy(case[3])
    del bad["ozet"]
    _save(case, [case[3], bad])
    with pytest.raises(CorrectionIntegrityError):
        _load(case)


@pytest.mark.parametrize("as_of", ["2020-01-02", datetime(2020, 1, 2), True])
def test_cutoff_rejects_ambiguous_types(case, as_of):
    _save(case)
    with pytest.raises(CorrectionIntegrityError, match="as_of"):
        _load(case, as_of=as_of)


def test_reversed_retraction_is_listed_but_does_not_retract(case):
    """status «geri_alindi»: satır günlükte kalır (geçmiş silinmez) ama ölçümü geri çekmez."""
    root, curated, _, entry = case
    reversed_entry = dict(entry, status="geri_alindi")
    _save(case, [reversed_entry])
    entries = load_corrections(curated, as_of=date(2020, 1, 2), repo_root=root)
    assert [e["status"] for e in entries] == ["geri_alindi"]
    assert retraction_reasons(entries) == {}
    assert list(notes_by_ticker(entries)) == ["TEST"]


def test_closed_retraction_does_not_retract_either(case):
    """status «kapandi»: sorun yeni ölçümle giderildi; satır günlükte kalır, geri çekme uygulanmaz."""
    root, curated, _, entry = case
    _save(case, [dict(entry, status="kapandi")])
    entries = load_corrections(curated, as_of=date(2020, 1, 2), repo_root=root)
    assert retraction_reasons(entries) == {}


def test_note_heading_is_a_closed_list_and_only_for_notes(case):
    """Release 1o (11.11.2026): ``baslik`` names the first sentence of a note's timeline row (engine/export.py), for a
    note that corrects nothing. Unknown values, non-strings and a heading on a retraction stop the export."""
    from saglama_engine.engine.duzeltmeler import NOT_BASLIKLARI, not_basi
    note = copy.deepcopy(case[3])
    note["action"] = "not"
    plain = copy.deepcopy(note)
    note["baslik"] = "kayit_notu"
    _save(case, [plain, note])
    assert _load(case) == [plain, note]
    assert [not_basi(e) for e in (case[3], plain, note)] == [
        "Ölçüm ihtiyaten geri çekildi.", "Düzeltme notu.", "Kayıt notu."]
    assert NOT_BASLIKLARI == {"kayit_notu": "Kayıt notu."}
    for bad in ("bilinmeyen", "", None, 1, ["kayit_notu"], {"k": 1}):
        _save(case, [dict(note, baslik=bad)])
        with pytest.raises(CorrectionIntegrityError, match="baslik"):
            _load(case)
    _save(case, [dict(case[3], baslik="kayit_notu")])
    with pytest.raises(CorrectionIntegrityError, match="baslik"):
        _load(case)
