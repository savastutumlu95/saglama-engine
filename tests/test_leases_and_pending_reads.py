"""Method version 3 and pending reads (17.10.2026, owner's decisions 2 and 3).

* Decision 2: lease liabilities printed on the balance sheet, on a line of their
  own (``ek_kiralama_borclari``, ``ek_finansal_kiralama_borclari``) or as a
  sub-row of a borrowing caption (the reader's covered rows with a lease
  wording), are deducted under 6J like the leases the notes prove (TKBB Rehber
  6.2). A sub-row whose caption the notes already decompose is not deducted
  again, and a sub-row whose printed cell does not confirm its amount stays in.
* Decision 3: a screen whose read is not proven complete claims no certainty
  (``okuma_bekliyor``); the record's certainty follows, and the certain
  divergence classes take only certain measurements.
* The proof criterion of the liability subtotals: a subtotal smaller than the
  debt rows the read placed in its own section is not the printed total
  (PETKM 30.06.2026 p5).

Synthetic statements are synthetic transports, never issuer facts. The data
tests read the stored parses and notes of the data folder and skip when absent.
"""

from dataclasses import replace
from decimal import Decimal
from hashlib import sha256
import json
import pytest
from saglama_engine.engine import compute_olcum, load_all, parse_statement
from saglama_engine.engine.arindirma import arindirma_block
from saglama_engine.engine.dipnot import load_evidence, load_lexicon
from saglama_engine.engine.okuma import okuma_durumu
from saglama_engine.engine.screens import (
    BOUND_SENTENCE,
    CERTAINTY_BEYAN,
    CERTAINTY_KESIN,
    CERTAINTY_OKUMA,
    EXTENSION_ADDED_NOTE,
    OTHER_DECLARED_DEDUCTIONS_SENTENCE,
    PARTICIPATION_DEDUCTION_NOTE,
    PARTICIPATION_DEDUCTION_NOTE_AFTER_LEASES,
    READ_PENDING_SENTENCE,
    face_leases,
    rollup_certainty,
)
from saglama_engine.engine.statements import current_cell_confirms, is_lease_caption


@pytest.fixture(scope="module")
def tkbb():
    return load_all()["tkbb_current"]


def _ir(tmp_path, *, lease=None, other=None, sub_rows=(), kv_total=1000, parent_col=None):
    """[VARSAYIM] a synthetic 0.4.17 read: bin TL, assets 10000; KV section =
    «Kısa vadeli borçlanmalar» 300 (+ standalone rows) + trade payables."""
    document = tmp_path / "SYNTHETIC_statement.txt"
    document.write_text("[VARSAYIM] synthetic statement, no issuer facts.", encoding="utf-8")
    source = {"file": document.name, "sha256": sha256(document.read_bytes()).hexdigest(),
              "fetched_at": "2026-07-02T10:00:00Z"}
    kv_parent = {"value": 300, "page": 3, "section": "kv", "caption_text": "Kısa vadeli borçlanmalar",
                 "raw_values": ["300", "250"], "dipnot_ref": None, "currency": None}
    if parent_col is not None:
        kv_parent["period_column"] = parent_col
    if sub_rows:
        kv_parent["covered_financial_liabilities"] = [
            {"page": 3, "row_index": 20 + n, "caption_text": caption, "value": value, "raw_values": raw,
             "section": "kv", "parent_code": "kv_borclanmalar", "treatment": "included_in_retained_debt_parent"}
            for n, (caption, value, raw) in enumerate(sub_rows)]
    items = {
        "hasilat": {"value": 1000, "page": 4, "section": "gelir_tablosu"},
        "finansman_gelirleri": {"value": 30, "page": 4, "section": "gelir_tablosu"},
        "toplam_varliklar": {"value": 10000, "page": 2},
        "toplam_kaynaklar": {"value": 10000, "page": 3},
        "nakit_ve_nakit_benzerleri": {"value": 300, "page": 2, "section": "donen"},
        "toplam_kv_yukumlulukler": {"value": kv_total, "page": 3, "section": "kv"},
        "toplam_uv_yukumlulukler": {"value": 2000, "page": 3, "section": "uv"},
        "kv_borclanmalar": kv_parent,
        "uv_borclanmalar": {"value": 400, "page": 3, "section": "uv"},
    }
    standalone = [(code, caption, value) for code, caption, value in
                  (("ek_kiralama_borclari_kv", "Kiralama işlemlerinden borçlar", lease),
                   ("ek_diger_finansal_yukumlulukler_kv", "Diğer finansal yükümlülükler", other)) if value]
    if standalone:
        siblings = [{"row_index": 10, "caption_text": "Kısa vadeli borçlanmalar", "value": 300,
                     "raw_values": ["300", "250"], "dipnot_ref": None, "x0": 40.0, "retained_code": "kv_borclanmalar"}]
        for n, (code, caption, value) in enumerate(standalone):
            siblings.append({"row_index": 11 + n, "caption_text": caption, "value": value,
                             "raw_values": [str(value), "1"], "dipnot_ref": None, "x0": 40.0, "retained_code": code})
        trade = kv_total - 300 - sum(v for _c, _t, v in standalone)
        siblings.append({"row_index": 30, "caption_text": "Ticari borçlar", "value": trade,
                         "raw_values": [str(trade), "1"], "dipnot_ref": None, "x0": 40.0, "retained_code": None})
        for n, (code, caption, value) in enumerate(standalone):
            row = siblings[1 + n]
            items[code] = {"value": value, "page": 3, "caption_text": caption, "raw_values": row["raw_values"],
                           "dipnot_ref": None, "section": "kv", "currency": None,
                           "liability_component": {
                               "schema_version": "1", "component_id": f"p3:kv:r{11 + n}",
                               "category": code.removeprefix("ek_").removesuffix("_kv"),
                               "treatment": "standalone_addition",
                               "classification_basis": "conservative_gross_unadjusted",
                               "source_sha256": source["sha256"], "statement_date": "2026-06-30", "unit": "bin TL",
                               "overlap_basis": "same_level_siblings_reconcile_section_total",
                               "section_reconciliation": {"anchor_code": "toplam_kv_yukumlulukler",
                                                          "anchor_value": kv_total, "sibling_rows": siblings,
                                                          "sum": kv_total, "difference": 0,
                                                          "current_amount_index": 0}}}
    return {"ticker": "SYNTHETIC", "statement_date": "2026-06-30", "unit": "bin TL", "parser_version": "0.4.17",
            "parse_confidence": "full", "source": source, "warnings": [], "line_items": items}


def _evidence(tmp_path, stmt, notes):
    """[VARSAYIM] a synthetic notes document for the synthetic statement."""
    folder = tmp_path / "notes"
    folder.mkdir(exist_ok=True)
    doc = {"ticker": "SYNTHETIC", "period_end": "2026-06-30", "source": {"sha256": stmt.sources[0]["sha256"]},
           "notes": notes}
    (folder / "SYNTHETIC.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return load_evidence(stmt, folder, load_lexicon())


# --------------------------------------------------------------------------- #
# decision 2: balance-sheet leases deducted under 6J (Rehber 6.2)
# --------------------------------------------------------------------------- #
def test_a_standalone_lease_row_is_deducted_like_a_note_proven_lease(tmp_path, tkbb):
    stmt = parse_statement(_ir(tmp_path, lease=250))
    borc = compute_olcum(stmt, tkbb).screens["borc"]
    # 6I keeps the row (KAFİF table I), 6J deducts it: 300 + 400 + 250 - 250 = 700
    assert borc.components["I_toplam"] == 950 and borc.components["J_toplam"] == 250
    assert borc.components["J_bilanco_kiralama"] == 250 and borc.components["J_dayanak"] == "bilanço"
    assert borc.numerator == 700 and borc.value_pct == Decimal("7.00")
    note = borc.numerator_note
    assert ("Bilançodaki kiralama satırlarından 250 bin TL Rehber 6.2 gereği uygun borçtur ve "
            "borç payından düşüldü (6J; kaynak: bilanço, sayfa 3).") in note
    # no precautionary extension remains when every standalone row is a lease
    assert "ihtiyaten bir kez eklendi" not in note and "Bu bir varsayımdır" not in note
    assert OTHER_DECLARED_DEDUCTIONS_SENTENCE in note and PARTICIPATION_DEDUCTION_NOTE_AFTER_LEASES in note
    assert PARTICIPATION_DEDUCTION_NOTE not in note
    assert BOUND_SENTENCE in note and borc.bounded


def test_other_standalone_rows_stay_added_as_a_precaution(tmp_path, tkbb):
    borc = compute_olcum(parse_statement(_ir(tmp_path, lease=250, other=50)), tkbb).screens["borc"]
    assert borc.components["J_bilanco_kiralama"] == 250
    assert borc.numerator == 750                     # 300 + 400 + 50 (the other row stays) + 250 - 250
    note = borc.numerator_note
    assert note.index("Bilançodaki kiralama satırlarından") < note.index(EXTENSION_ADDED_NOTE.format(tutar="50 bin TL"))
    assert "Bu bir varsayımdır" not in note              # since 24.12.2026 the sentence names the amount itself
    assert "Rehber 6.2 kiralama borçlarını uygun borçlar arasında sayar; ancak" not in note


def test_a_lease_sub_row_of_a_borrowing_caption_is_deducted(tmp_path, tkbb):
    stmt = parse_statement(_ir(tmp_path, sub_rows=[("- Kiralama İşlemlerinden Borçlar", 120, ["8", "120", "90"])],
                               parent_col={"columns": 2, "index": 0}))
    [row] = stmt.covered_leases
    assert row["caption"] == "kisa_vadeli_borclanmalar" and row["confirmed"] is True
    borc = compute_olcum(stmt, tkbb).screens["borc"]
    assert borc.components["J_bilanco_kiralama"] == 120 and borc.numerator == 580   # 300 + 400 - 120
    assert "Bilançodaki kiralama satırlarından 120 bin TL" in borc.numerator_note


def test_a_sub_row_whose_cell_does_not_confirm_the_amount_stays_in(tmp_path, tkbb):
    # the stored value is the prior-period cell (90), not the current one (120)
    stmt = parse_statement(_ir(tmp_path, sub_rows=[("- Kiralama İşlemlerinden Borçlar", 90, ["120", "90"])]))
    assert stmt.covered_leases[0]["confirmed"] is False
    borc = compute_olcum(stmt, tkbb).screens["borc"]
    assert borc.components["J_bilanco_kiralama"] == 0 and borc.numerator == 700
    assert borc.components["J_bilanco_kiralama_dusulmeyen"][0]["neden"] == "hucre"
    assert "Bilançodaki kiralama satırlarından" not in borc.numerator_note
    # the row kept for its cell is named, so the note never calls a deducted part the whole
    assert ("Tutarı tablodaki hücreyle doğrulanamayan kiralama satırları (90 bin TL) ihtiyaten payda kaldı."
            in borc.numerator_note)


def test_a_sub_row_the_notes_already_decompose_is_not_deducted_twice(tmp_path, tkbb):
    stmt = parse_statement(_ir(tmp_path, sub_rows=[("- Kiralama İşlemlerinden Borçlar", 120, ["120", "90"])]))
    evidence = _evidence(tmp_path, stmt, {"kv_borclanmalar": {
        "dipnot_ref": "8", "pages": [20], "statement_value": 300, "reconciles": True,
        "rows": [{"label": "Banka kredileri", "value": 180}, {"label": "Kiralama işlemlerinden borçlar", "value": 120}]}})
    borc = compute_olcum(stmt, tkbb, dipnot=evidence).screens["borc"]
    # the note proves the 120 lease (Rehber 6.2) once; the face sub-row is kept out of the deduction
    assert borc.components["J_dipnot"] == 120 and borc.components["J_bilanco_kiralama"] == 0
    assert borc.components["J_bilanco_kiralama_dusulmeyen"][0]["neden"] == "dipnot"
    assert borc.numerator == 580
    face = face_leases(stmt, evidence.for_screen("borc"))
    assert face.total == 0 and len(face.kept) == 1


@pytest.mark.parametrize("caption, lease", [
    ("Kiralama İşlemlerinden Borçlar", True),
    ("- Kiralama İşlemlerimden Kaynaklanan Yükümlülükler", True),     # EFOR/EGEPO 30.06.2026 spelling
    ("Finansal Kiralama İşlemlerinden Borçlar", True),
    ("Operasyonel kiralama işlemlerinden borçlar", True),
    ("Kullanım hakkı yükümlülükleri", True),
    ("Diğer Finansal Yükümlülükler", False),
    ("Banka Kredileri", False),
    ("Kiralama gelirleri", False),
])
def test_lease_wordings(caption, lease):
    assert is_lease_caption(caption) is lease


@pytest.mark.parametrize("value, raw, column, ok", [
    (120, ["8", "120", "90"], {"columns": 2, "index": 0}, True),
    (120, ["120", "90"], None, True),
    (0, ["-", "2.806.374"], {"columns": 2, "index": 0}, True),
    (97717, ["8", "97.717", "108.091"], {"columns": 2, "index": 0}, True),
    (90, ["120", "90"], None, False),
    (120, ["120"], None, False),
])
def test_the_current_cell_confirms_the_amount(value, raw, column, ok):
    assert current_cell_confirms(value, raw, column) is ok


# --------------------------------------------------------------------------- #
# decision 3: no certainty on a pending read
# --------------------------------------------------------------------------- #
def test_a_pending_screen_is_never_certain_and_its_figures_stay(tmp_path, tkbb):
    stmt = parse_statement(_ir(tmp_path))
    proven = compute_olcum(stmt, tkbb)
    pending = compute_olcum(stmt, tkbb, okuma_tam={"gelir": True, "varlik": False, "borc": True})
    assert proven.screens["varlik"].certainty == CERTAINTY_KESIN
    assert pending.screens["varlik"].certainty == CERTAINTY_OKUMA
    assert pending.screens["varlik"].value_pct == proven.screens["varlik"].value_pct
    assert pending.screens["varlik"].status == proven.screens["varlik"].status
    assert pending.certainty == CERTAINTY_OKUMA and proven.certainty == CERTAINTY_KESIN
    contract = pending.to_contract_olcum()
    assert contract["okuma_tam"] is False and contract["ratios"]["varlik"]["okuma_tam"] is False
    assert contract["ratios"]["gelir"]["okuma_tam"] is True
    note = pending.screens["varlik"].numerator_note
    assert READ_PENDING_SENTENCE in note and "Okunan kalemlerle ölçülen" in note
    assert "aynı sonucu verir" not in note and "Alt ve üst sınır" not in note


def test_a_proven_breach_does_not_settle_the_record_beside_a_pending_screen(tmp_path, tkbb):
    data = _ir(tmp_path)
    data["line_items"]["uv_borclanmalar"]["value"] = 5000          # borç upper (300 + 5000) / 10000 = 53 %
    data["line_items"]["toplam_uv_yukumlulukler"]["value"] = 6000
    stmt = parse_statement(data)
    # [VARSAYIM] the note prices the whole UV borrowing with an interest rate: proven impure (Rehber 6.1)
    evidence = _evidence(tmp_path, stmt, {"uv_borclanmalar": {
        "dipnot_ref": "8", "pages": [20], "statement_value": 5000, "reconciles": True,
        "rows": [{"label": "Banka kredileri", "value": 5000, "rate": "%45"}]}})
    proven_breach = compute_olcum(stmt, tkbb, dipnot=evidence,
                                  okuma_tam={"gelir": False, "varlik": True, "borc": True})
    borc = proven_breach.screens["borc"]
    assert (borc.status, borc.band_state, borc.certainty) == ("degil", "asim_bant_ustu", CERTAINTY_KESIN)
    assert proven_breach.screens["gelir"].certainty == CERTAINTY_OKUMA
    # decision 3 read per record (fix round 17.10.2026, BINHO): the breach proven on the fully read
    # screen stays «kesin» on that screen, but the record is not certain while a screen waits
    assert proven_breach.status == "degil" and proven_breach.certainty == CERTAINTY_OKUMA
    every_read = compute_olcum(stmt, tkbb, dipnot=evidence)
    assert every_read.status == "degil" and every_read.certainty == CERTAINTY_KESIN
    pending_breach = compute_olcum(stmt, tkbb, dipnot=evidence,
                                   okuma_tam={"gelir": True, "varlik": True, "borc": False})
    assert pending_breach.status == "degil" and pending_breach.certainty == CERTAINTY_OKUMA
    note = pending_breach.screens["borc"].numerator_note
    assert "Okunan kalemlerle ölçülen aralık yüzde 50,00 ile 53,00 arasında." in note
    assert "İspatlı alt sınır eşiğin üstündedir" not in note and BOUND_SENTENCE not in note


def test_rollup_certainty_rules(tmp_path, tkbb):
    stmt = parse_statement(_ir(tmp_path))
    base = compute_olcum(stmt, tkbb).screens

    def screen(kind, status, certainty):
        return replace(base[kind], status=status, certainty=certainty)
    degil = {"gelir": screen("gelir", "degil", CERTAINTY_KESIN),
             "varlik": replace(screen("varlik", "uygun", CERTAINTY_OKUMA), okuma_tam=False),
             "borc": screen("borc", "uygun", CERTAINTY_KESIN)}
    # a pending read anywhere keeps the record uncertain (decision 3, read per record)
    assert rollup_certainty("degil", degil) == CERTAINTY_OKUMA
    every_read = {**degil, "varlik": screen("varlik", "uygun", CERTAINTY_KESIN)}
    assert rollup_certainty("degil", every_read) == CERTAINTY_KESIN
    pending_degil = {**degil, "gelir": screen("gelir", "degil", CERTAINTY_OKUMA)}
    assert rollup_certainty("degil", pending_degil) == CERTAINTY_OKUMA
    uygun = {k: screen(k, "uygun", CERTAINTY_KESIN) for k in base}
    assert rollup_certainty("uygun", uygun) == CERTAINTY_KESIN
    assert rollup_certainty("uygun", {**uygun, "borc": screen("borc", "uygun", CERTAINTY_OKUMA)}) == CERTAINTY_OKUMA
    assert rollup_certainty("beyana_bagli", uygun) == CERTAINTY_BEYAN


def test_the_purification_note_claims_no_bound_on_a_pending_income_read(tmp_path, tkbb):
    stmt = parse_statement(_ir(tmp_path))
    proven = arindirma_block(compute_olcum(stmt, tkbb))["note"]
    pending = arindirma_block(compute_olcum(stmt, tkbb, okuma_tam={"gelir": False, "varlik": True, "borc": True}))["note"]
    assert "arasında; farkı, rapordan niteliği anlaşılamayan gelir satırları yapıyor" in proven or "İhtiyatlı hesaptır" in proven and "üst sınır" in proven
    assert "Oran okunan kalemlere dayanır; tablo yeniden okunacağı için oran ve tutar değişebilir." in pending
    assert "gerçeğin üzerinde" not in pending and "arasında; farkı" not in pending and "üst sınırıdır" not in pending


# --------------------------------------------------------------------------- #
# the strict subtotal criterion
# --------------------------------------------------------------------------- #
def test_a_subtotal_smaller_than_its_own_debt_rows_is_not_the_printed_total(tmp_path, tkbb):
    stmt = parse_statement(_ir(tmp_path, kv_total=200))      # KV debt rows alone are 300
    assert stmt.section_debt["kv"] == 300 and stmt.section_subtotals["kv"] == 200
    durum = okuma_durumu(stmt)
    assert durum.okuma_tam == {"gelir": True, "varlik": True, "borc": False}
    assert "kısa vadeli yükümlülük ara toplamı (200)" in durum.to_report()["borc"][0]
    assert okuma_durumu(parse_statement(_ir(tmp_path))).okuma_tam["borc"] is True
