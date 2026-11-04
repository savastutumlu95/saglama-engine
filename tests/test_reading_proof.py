"""Is a screen's statement read proven complete? (17.10.2026, engine/okuma.py)

The varlık and borç notes say «Oran bu nedenle mali tablodaki kalemlere göre
üst sınırdır» after «… kamuya açık tablodan tam alındı»; the gelir note says
the same of 4C. Tonight's censuses found published reads that leave out rows
the statement prints (older readers, wordings outside the reader's families,
missed asset captions). Those claims are printed only where the read is
proven complete; elsewhere the note says the ratio rests on the items read
and the statement will be read again, with no direction. Nothing else of the
measurement changes.

Synthetic statements are synthetic transports, never issuer facts. The data
test reads the curated list and the stored parses of the data folder and
skips when they are absent.
"""

from copy import deepcopy
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import pytest
from saglama_engine.engine import compute_olcum, load_all, parse_statement
from saglama_engine.engine.beyan_siniri import line_gaps, note_declaration_above_bound
from saglama_engine.engine.okuma import (
    MIN_READER_VERSION,
    OKUMA_EKSIKLERI_FILE,
    OkumaError,
    load_okuma_eksikleri,
    okuma_durumu,
    unmatched,
)
from saglama_engine.engine.screens import (
    BOUND_SENTENCE,
    EXTENSION_BOUND_SENTENCE,
    READ_PENDING_SENTENCE,
)

DATA = Path(__file__).resolve().parents[1] / "data"
TAM = ("Şüpheli gelir kalemleri (4C) kamuya açık tablodan tam alındı.",
       "Şüpheli varlık kalemleri (5F) kamuya açık tablodan tam alındı.",
       "Şüpheli borç kalemleri (6I) kamuya açık tablodan tam alındı.")
CLAIMS = (BOUND_SENTENCE, EXTENSION_BOUND_SENTENCE, "4C tarafı için oran üst sınırdır.", *TAM)


@pytest.fixture(scope="module")
def tkbb():
    return load_all()["tkbb_current"]


def _ir(tmp_path, *, version="0.4.17", total_sources=10000, lease=False):
    """[VARSAYIM] a synthetic IR read: bin TL, assets 10000, KV 1000, UV 2000."""
    document = tmp_path / "SYNTHETIC_statement.txt"
    document.write_text("[VARSAYIM] synthetic statement, no issuer facts.", encoding="utf-8")
    source = {"file": document.name, "sha256": sha256(document.read_bytes()).hexdigest(),
              "fetched_at": "2026-07-02T10:00:00Z"}
    items = {
        "hasilat": {"value": 1000, "page": 4, "section": "gelir_tablosu"},
        "finansman_gelirleri": {"value": 30, "page": 4, "section": "gelir_tablosu"},
        "toplam_varliklar": {"value": 10000, "page": 2},
        "nakit_ve_nakit_benzerleri": {"value": 300, "page": 2, "section": "donen"},
        "toplam_kv_yukumlulukler": {"value": 1000, "page": 3, "section": "kv"},
        "toplam_uv_yukumlulukler": {"value": 2000, "page": 3, "section": "uv"},
        "kv_borclanmalar": {"value": 100, "page": 3, "section": "kv", "caption_text": "Kısa vadeli borçlanmalar",
                            "raw_values": ["100", "90"], "dipnot_ref": None, "currency": None},
        "uv_borclanmalar": {"value": 400, "page": 3, "section": "uv"},
    }
    if total_sources is not None:
        items["toplam_kaynaklar"] = {"value": total_sources, "page": 3}
    data = {
        "ticker": "SYNTHETIC", "statement_date": "2026-06-30", "unit": "bin TL",
        "parse_confidence": "full", "source": source, "warnings": [], "line_items": items,
    }
    if version is not None:
        data["parser_version"] = version
    if lease:
        siblings = [
            {"row_index": 10, "caption_text": "Kısa vadeli borçlanmalar", "value": 100,
             "raw_values": ["100", "90"], "dipnot_ref": None, "x0": 40.0, "retained_code": "kv_borclanmalar"},
            {"row_index": 11, "caption_text": "Kiralama işlemlerinden borçlar", "value": 250,
             "raw_values": ["250", "200"], "dipnot_ref": None, "x0": 40.0, "retained_code": "ek_kiralama_borclari_kv"},
            {"row_index": 12, "caption_text": "Ticari borçlar", "value": 650,
             "raw_values": ["650", "600"], "dipnot_ref": None, "x0": 40.0, "retained_code": None},
        ]
        extra = {k: v for k, v in siblings[1].items() if k not in ("row_index", "x0", "retained_code")} | {
            "page": 3, "section": "kv", "currency": None}
        extra["liability_component"] = {
            "schema_version": "1", "component_id": "p3:kv:r11", "category": "kiralama_borclari",
            "treatment": "standalone_addition", "classification_basis": "conservative_gross_unadjusted",
            "source_sha256": source["sha256"], "statement_date": "2026-06-30", "unit": "bin TL",
            "overlap_basis": "same_level_siblings_reconcile_section_total",
            "section_reconciliation": {"anchor_code": "toplam_kv_yukumlulukler", "anchor_value": 1000,
                                       "sibling_rows": siblings, "sum": 1000, "difference": 0,
                                       "current_amount_index": 0},
        }
        items["ek_kiralama_borclari_kv"] = extra
    return data


def _without_notes(olcum):
    contract = deepcopy(olcum.to_contract_olcum())
    for ratio in contract["ratios"].values():
        ratio.pop("numerator_note")
    contract.pop("computed_at", None)
    return contract


def _write_list(tmp_path, rows):
    curated = tmp_path / "curated"
    curated.mkdir(exist_ok=True)
    (curated / OKUMA_EKSIKLERI_FILE).write_text(
        json.dumps({"dataset": "okuma_eksikleri", "kayitlar": rows}, ensure_ascii=False), encoding="utf-8")
    return curated


def _row(sha, **overrides):
    row = {"ticker": "SYNTHETIC", "ekran": "varlik", "donem_sonu": "2026-06-30", "belge": "SYNTHETIC_statement.txt",
           "sha256": sha, "sayfa": [2],
           "satirlar": [{"etiket": "Özkaynak yöntemiyle değerlenen yatırımlar", "bolum": "duran",
                         "tutar": "500", "birim": "bin TL"}],
           "gerekce": "[VARSAYIM] synthetic caption the read left out.", "kaynak": "synthetic", "eklendi": "2026-10-17"}
    row.update(overrides)
    return row


def test_a_current_read_with_a_proven_balance_keeps_every_claim(tmp_path, tkbb):
    stmt = parse_statement(_ir(tmp_path))
    assert (stmt.parser_version, stmt.balance_identity, stmt.liability_subtotals) == ("0.4.17", True, True)
    durum = okuma_durumu(stmt)
    assert durum.okuma_tam == {"gelir": True, "varlik": True, "borc": True} and durum.to_report() == {}
    olcum = compute_olcum(stmt, tkbb, okuma_tam=durum.okuma_tam)
    assert olcum.to_contract_olcum() | {"computed_at": None} == \
        compute_olcum(stmt, tkbb).to_contract_olcum() | {"computed_at": None}
    for kind, tam in zip(("gelir", "varlik", "borc"), TAM):
        assert tam in olcum.screens[kind].numerator_note
        assert READ_PENDING_SENTENCE not in olcum.screens[kind].numerator_note
        assert "Okunan kalemlerle" not in olcum.screens[kind].numerator_note


@pytest.mark.parametrize("version", ["0.2", "0.4.15", "?"])
def test_an_older_read_states_no_claim_on_any_screen_and_changes_no_figure(tmp_path, tkbb, version):
    stmt = parse_statement(_ir(tmp_path, version=version))
    durum = okuma_durumu(stmt)
    assert durum.okuma_tam == {"gelir": False, "varlik": False, "borc": False}
    assert all(f"v{version}" in reasons[0] for reasons in durum.to_report().values())
    olcum = compute_olcum(stmt, tkbb, okuma_tam=durum.okuma_tam)
    for kind in ("gelir", "varlik", "borc"):
        note = olcum.screens[kind].numerator_note
        assert READ_PENDING_SENTENCE in note, note
        assert not [c for c in CLAIMS if c in note], note
        # one neutral sentence, no direction
        assert note.count(READ_PENDING_SENTENCE) == 1
        assert "yüksek" not in note and "düşük" not in note
        # the interval is that of the items read, not of every item the statement prints
        assert "Okunan kalemlerle " in note and not note.startswith("Okunan")
        assert "Oran aralığı" not in note and "Alt ve üst sınır aynıdır" not in note
        # no certainty either (owner's decision 17.10.2026): neither the interval clause nor «kesin»
        assert "aynı sonucu verir" not in note and "kesin" not in note
        assert olcum.screens[kind].certainty != "kesin" and olcum.screens[kind].okuma_tam is False
    # the figures, statuses, bands and bounded flags are those of the proven read; only the
    # certainty (kesin -> okuma_bekliyor) and the read flag differ
    pending, proven = _without_notes(olcum), _without_notes(compute_olcum(stmt, tkbb))
    assert pending["certainty"] == "okuma_bekliyor" and pending["okuma_tam"] is False
    for contract in (pending, proven):
        contract.pop("certainty"), contract.pop("okuma_tam")
        for ratio in contract["ratios"].values():
            ratio.pop("certainty"), ratio.pop("okuma_tam")
    assert pending == proven


def test_the_minimum_reader_is_0_4_17(tmp_path):
    assert MIN_READER_VERSION == (0, 4, 17)
    assert okuma_durumu(parse_statement(_ir(tmp_path, version="0.4.18"))).okuma_tam["borc"]
    assert not okuma_durumu(parse_statement(_ir(tmp_path, version="0.4.16"))).okuma_tam["borc"]


@pytest.mark.parametrize("total_sources", [None, 9999])
def test_a_balance_identity_the_read_did_not_prove_withholds_the_balance_sheet_claims(tmp_path, tkbb, total_sources):
    stmt = parse_statement(_ir(tmp_path, total_sources=total_sources))
    assert stmt.balance_identity is False
    durum = okuma_durumu(stmt)
    assert durum.okuma_tam == {"gelir": True, "varlik": False, "borc": False}
    olcum = compute_olcum(stmt, tkbb, okuma_tam=durum.okuma_tam)
    assert TAM[0] in olcum.screens["gelir"].numerator_note
    for kind in ("varlik", "borc"):
        note = olcum.screens[kind].numerator_note
        assert READ_PENDING_SENTENCE in note and BOUND_SENTENCE not in note and "tam alındı" not in note


def test_missing_liability_subtotals_withhold_the_borc_claims(tmp_path):
    data = _ir(tmp_path)
    # the adapter refuses an absent debt caption without the subtotals, so every
    # debt caption is read here (an explicit nil each) and only a subtotal is missing
    for code in ("uv_borclanmalarin_kv_kisimlari", "turev_araclar_yukumluluk_kv", "turev_araclar_yukumluluk_uv",
                 "finans_sektoru_borclar", "diger_borclar_kv", "diger_borclar_uv"):
        data["line_items"][code] = {"value": 0, "page": 3}
    del data["line_items"]["toplam_uv_yukumlulukler"]
    stmt = parse_statement(data)
    assert stmt.liability_subtotals is False
    assert okuma_durumu(stmt).okuma_tam == {"gelir": True, "varlik": True, "borc": False}


def test_a_hand_built_statement_is_outside_the_computed_checks(tkbb):
    data = {"ticker": "SYNTHETIC", "period_end": "2026-06-30", "unit": "bin TL",
            "captions": {"hasilat": 1000, "toplam_varliklar": 10000, "nakit_ve_nakit_benzerleri": 300}}
    from saglama_engine.engine.statements import REQUIRED_CAPTIONS
    data["captions"] = {key: 0 for key in REQUIRED_CAPTIONS} | data["captions"]
    stmt = parse_statement(data)
    assert (stmt.parser_version, stmt.balance_identity, stmt.liability_subtotals) == ("", None, None)
    assert okuma_durumu(stmt).to_report() == {}


def test_a_stored_proof_with_an_uncounted_lease_row_withholds_the_borc_claim(tmp_path, tkbb):
    data = _ir(tmp_path, lease=True)
    assert okuma_durumu(parse_statement(data)).okuma_tam["borc"]
    proof = data["line_items"]["ek_kiralama_borclari_kv"]["liability_component"]["section_reconciliation"]
    # a top-level row worded outside the reader's lease family (parser review F1:
    # «Faaliyet Kiralamasından Borçlar»; «Kısa Vadeli Kiralama Borçları» is mapped
    # since parser 0.4.20) beside the debt rows, not counted
    proof["sibling_rows"][2].update(caption_text="Faaliyet Kiralamasından Borçlar")
    durum = okuma_durumu(parse_statement(data))
    assert durum.okuma_tam == {"gelir": True, "varlik": True, "borc": False}
    assert "Faaliyet Kiralamasından Borçlar" in durum.to_report()["borc"][0]
    note = compute_olcum(parse_statement(data), tkbb, okuma_tam=durum.okuma_tam).screens["borc"].numerator_note
    # method version 3: the standalone lease row is deducted (Rehber 6.2); the note keeps
    # no bound claim and says once that the statement will be read again
    assert "Bilançodaki kiralama satırlarından 250 bin TL" in note
    assert EXTENSION_BOUND_SENTENCE not in note and BOUND_SENTENCE not in note
    assert note.count(READ_PENDING_SENTENCE) == 1


def test_a_curated_row_applies_to_its_own_read_and_screen_only(tmp_path, tkbb):
    data = _ir(tmp_path)
    stmt = parse_statement(data)
    sha = data["source"]["sha256"]
    rows = load_okuma_eksikleri(_write_list(tmp_path, [_row(sha), _row("0" * 64, ekran="borc")]))
    durum = okuma_durumu(stmt, rows)
    assert durum.okuma_tam == {"gelir": True, "varlik": False, "borc": True}
    assert "sayfa 2" in durum.to_report()["varlik"][0]
    olcum = compute_olcum(stmt, tkbb, okuma_tam=durum.okuma_tam)
    assert READ_PENDING_SENTENCE in olcum.screens["varlik"].numerator_note
    assert BOUND_SENTENCE in olcum.screens["borc"].numerator_note
    # the row for another read is reported, never applied
    assert unmatched(rows, [stmt]) == [{"ticker": "SYNTHETIC", "ekran": "borc", "sha256": "0" * 64,
                                        "belge": "SYNTHETIC_statement.txt"}]


def test_a_declaration_above_an_unproven_read_is_not_named_in_the_note(tmp_path, tkbb):
    # fix round 17.10.2026: the record's declaration line sets the two figures side by side;
    # the note of a pending screen names no declaration (a missed caption can be the whole gap)
    data = _ir(tmp_path, version="0.4.15")
    stmt = parse_statement(data)
    olcum = compute_olcum(stmt, tkbb, okuma_tam=okuma_durumu(stmt).okuma_tam)
    form = {"ticker": "SYNTHETIC", "period": "2026/6A", "konsolide": "Konsolide", "unit": "1.000 TL",
            "gelir_pct": 0.0, "varlik_pct": 3.0, "borc_pct": 9.0, "tables": {}}
    noted = note_declaration_above_bound(olcum, form, line_gaps(stmt, form))
    note = noted.screens["borc"].numerator_note
    assert READ_PENDING_SENTENCE in note and note == olcum.screens["borc"].numerator_note
    assert "KAFİF beyanındaki oran" not in note and "bu sınırın üstündedir" not in note


@pytest.mark.parametrize("change, message", [
    ({"ekran": "toplam"}, "ekran"),
    ({"sha256": "ABC"}, "sha256"),
    ({"sayfa": []}, "sayfa"),
    ({"satirlar": []}, "satirlar"),
    ({"gerekce": "bir — iki"}, "em dash"),
    ({"eklendi": "17.10.2026"}, "ISO date"),
])
def test_the_curated_list_rejects_an_incomplete_row(tmp_path, change, message):
    curated = _write_list(tmp_path, [_row("a" * 64, **change)])
    with pytest.raises(OkumaError, match=message):
        load_okuma_eksikleri(curated)


def test_the_curated_list_rejects_a_duplicate_row_and_an_absent_file_is_empty(tmp_path):
    with pytest.raises(OkumaError, match="duplicate"):
        load_okuma_eksikleri(_write_list(tmp_path, [_row("a" * 64), _row("a" * 64)]))
    assert load_okuma_eksikleri(tmp_path / "nowhere") == []


def test_every_curated_row_names_a_stored_read_and_its_printed_rows():
    path = DATA / "curated" / OKUMA_EKSIKLERI_FILE
    if not path.is_file() or not (DATA / "parsed" / "ir").is_dir():
        pytest.skip("data folder not present")
    rows = load_okuma_eksikleri(DATA / "curated")
    assert {(r.ticker, r.ekran) for r in rows} >= {
        ("MEGMT", "borc"), ("DOFRB", "borc"), ("YATAS", "borc"), ("GRSEL", "borc"), ("BINBN", "borc"),
        ("EYGYO", "borc"), ("ENJSA", "borc"), ("SRVGY", "borc"), ("EGPRO", "borc"),
        ("BUCIM", "varlik"), ("BASGZ", "varlik"), ("BASGZ", "gelir"), ("DOFER", "varlik"), ("KARSN", "varlik")}
    for row in rows:
        stored = DATA / "parsed" / "ir" / f"{row.ticker}.json"
        if not stored.is_file():
            pytest.skip(f"{row.ticker}: stored read not present")
        parse = json.loads(stored.read_text(encoding="utf-8"))
        # the row binds the very read the site publishes
        assert parse["source"]["sha256"] == row.sha256 and parse["source"]["file"] == row.belge, row.ticker
        assert parse["statement_date"] == row.donem_sonu, row.ticker
        for line in row.satirlar:
            assert Decimal(line["tutar"].replace(".", "")) > 0
            assert line["birim"] == parse.get("unit"), row.ticker
