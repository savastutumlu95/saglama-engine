"""Engine side of NOTES_CONTRACT v0.2: rate-priced borrowing rows, balance-sheet
sub-rows as a fallback, specific Turkish refusal reasons, statement caption
names in every Turkish sentence (no internal keys, no "Dipnot ?"). Synthetic
fixtures only; no network."""

from __future__ import annotations
from decimal import Decimal
import pytest
from saglama_engine.engine import dipnot as D
from saglama_engine.engine import build_evidence, compute_olcum, load_all, load_lexicon, parse_statement
from saglama_engine.engine.dipnot import RATE_RULE_ID, caption_tr, clean_note_ref, line_tr, parse_notes
from saglama_engine.engine.statements import REQUIRED_CAPTIONS, TR_CAPTIONS, _IR_PARSER_MAP

SHA = "cd" * 32


@pytest.fixture(scope="module")
def tkbb():
    return load_all()["tkbb_current"]


@pytest.fixture(scope="module")
def lexicon():
    return load_lexicon()


def _stmt(ticker: str = "TEST", **captions_overrides) -> dict:
    captions = {k: 0 for k in REQUIRED_CAPTIONS}
    captions.update({"hasilat": 10000, "toplam_varliklar": 10000})
    captions.update(captions_overrides)
    return {
        "ticker": ticker, "name": f"{ticker} A.Ş.", "period_end": "2025-12-31",
        "unit": "TL", "captions": captions,
        "sources": [{"label": "t", "url": "https://example.com/t.pdf", "sha256": SHA,
                     "date": "2025-12-31", "fetched_at": "2026-01-10T00:00:00Z"}],
    }


def _note(rows, *, ref="7", statement_value=None, reconciles=True, warnings=(), pages=(12,), **extra) -> dict:
    total = sum(v for _, v, *_ in rows)
    return {
        "dipnot_ref": ref, "pages": list(pages), "heading": f"DİPNOT {ref}" if ref else "",
        "statement_value": total if statement_value is None else statement_value,
        "rows": [{"label": lab, "value": val, "raw": [str(val)], "footnote": None,
                  "rate": (rest[0] if rest else None)} for lab, val, *rest in rows],
        "total_row": total, "reconciles": reconciles, "warnings": list(warnings), **extra,
    }


def _doc(ticker: str, notes: dict, bilanco: dict | None = None, condensed: bool = False) -> dict:
    return {"ticker": ticker, "period_end": "2025-12-31", "source": {"file": "t.pdf", "sha256": SHA},
            "extractor_version": "0.2.0", "extracted_at": "2026-01-11T00:00:00Z",
            "notes": notes, "bilanco": bilanco or {}, "condensed": condensed}


def _olcum(tkbb, lexicon, stmt_data: dict, doc: dict):
    stmt = parse_statement(stmt_data)
    return compute_olcum(stmt, tkbb, dipnot=build_evidence(stmt, parse_notes(doc), lexicon))


# --------------------------------------------------------------------------- #
# 1. rate-priced borrowing rows (Rehber 6.1)
# --------------------------------------------------------------------------- #
def test_rate_priced_loan_row_is_proven_impure_on_the_debt_screen(tkbb, lexicon):
    doc = _doc("TEST", {"kv_borclanmalar": _note([
        ("Kısa vadeli banka kredileri / TL", 3000, "%19- %52"),
        ("Kısa vadeli banka kredileri / Avro", 1000, "%4- %9"),
        ("Kısa vadeli kiralama yükümlülükleri", 1000),
    ])})
    s = _olcum(tkbb, lexicon, _stmt(kisa_vadeli_borclanmalar=5000), doc).screens["borc"]
    rows = s.dipnot["captions"]["kisa_vadeli_borclanmalar"]["rows"]
    assert [(r["category"], r["rule_id"], r["basis_clause"], r["rate"]) for r in rows] == [
        ("faiz", RATE_RULE_ID, "6.1", "%19- %52"), ("faiz", RATE_RULE_ID, "6.1", "%4- %9"),
        ("uygun", "kiralama_borcu", "6.2", None)]
    assert "faiz oranıyla fiyatlıyor (%19- %52)" in rows[0]["note"]
    assert s.value_pct == Decimal("40.00") and s.lower_pct == Decimal("40.00")
    assert s.status == "degil" and s.certainty == "kesin"


def test_rate_does_not_override_a_permissible_or_impure_lexicon_verdict(tkbb, lexicon):
    doc = _doc("TEST", {"kv_borclanmalar": _note([
        ("Kiralama yükümlülükleri / TL", 2000, "%25"),            # lease: Rehber 6.2 stands
        ("Albaraka Türk kredisi / TL", 2000, "%30"),                # participation bank: stands
        ("Faiz tahakkuku", 500, "%30"),                            # already faiz by the lexicon
        ("Kâr payı esaslı finansman / TL", 500, "%20"),           # claims a profit share: undecided
    ])})
    s = _olcum(tkbb, lexicon, _stmt(kisa_vadeli_borclanmalar=5000), doc).screens["borc"]
    rows = s.dipnot["captions"]["kisa_vadeli_borclanmalar"]["rows"]
    assert [(r["category"], r["rule_id"]) for r in rows] == [
        ("uygun", "kiralama_borcu"), ("uygun", "katilim_bankasi"),
        ("faiz", "faiz_gelirleri"), ("belirsiz", None)]
    assert "çelişiyor, karar verilmedi" in rows[3]["note"]
    assert s.lower_pct == Decimal("5.00") and s.value_pct == Decimal("10.00")


def test_rate_is_ignored_outside_the_debt_screen(tkbb, lexicon):
    doc = _doc("TEST", {"finansman_gelirleri": _note([("Banka kredisi kur farkı / TL", 400, "%19")])})
    s = _olcum(tkbb, lexicon, _stmt(finansman_gelirleri=400), doc).screens["gelir"]
    row = s.dipnot["captions"]["finansman_gelirleri"]["rows"][0]
    assert row["category"] == "uygun" and row["rule_id"] == "kur_farki" and row["rate"] == "%19"


# --------------------------------------------------------------------------- #
# 2. balance-sheet sub-rows: a fallback, never a second source
# --------------------------------------------------------------------------- #
FACE_KV = _note([("- Banka Kredileri", 826), ("- Kiralama İşlemlerinden Borçlar", 13315)],
                ref=None, pages=(4,), origin="bilanco",
                warnings=["bilanco_rows: 2 sub-rows of the statement caption sum exactly to it"])


def test_failed_note_falls_back_to_the_balance_sheet_rows(tkbb, lexicon):
    failed = _note([("Toplam borçlanmalar", 57248)], ref="6", statement_value=14141, reconciles=False,
                   warnings=["table_choice: first of 3 tables", "sum_mismatch: rows sum 57248 differs"])
    doc = _doc("TEST", {"kv_borclanmalar": failed}, {"kv_borclanmalar": FACE_KV})
    s = _olcum(tkbb, lexicon, _stmt(kisa_vadeli_borclanmalar=14141), doc).screens["borc"]
    cap = s.dipnot["captions"]["kisa_vadeli_borclanmalar"]
    assert cap["usable"] is True and cap["origin"] == "bilanco"
    assert cap["label"] == "Bilanço alt satırları (sayfa 4)"   # the source actually used
    assert cap["dipnot_ref"] == "" and cap["pages"] == [4]
    assert [r["category"] for r in cap["rows"]] == ["belirsiz", "uygun"]
    assert cap["warnings"] == [
        "Kısa Vadeli Borçlanmalar: dipnot yerine bilanço alt satırları kullanıldı (sayfa 4).",
    ]
    assert s.value_pct == Decimal("8.26") and s.lower_pct == Decimal("0.00")
    assert "Bilanço alt satırları (sayfa 4): - Banka Kredileri 826 TL etiketten karar verilemedi; " \
           "- Kiralama İşlemlerinden Borçlar 13.315 TL ispatlı uygun." in s.numerator_note


def test_reconciled_note_wins_and_the_face_rows_are_never_added_on_top(tkbb, lexicon):
    good = _note([("Kiralama işlemlerinden kaynaklanan yükümlülükler", 14141)], ref="6")
    face = _note([("- Kiralama İşlemlerinden Borçlar", 14141)], ref=None, pages=(4,), origin="bilanco")
    doc = _doc("TEST", {"kv_borclanmalar": good}, {"kv_borclanmalar": face})
    s = _olcum(tkbb, lexicon, _stmt(kisa_vadeli_borclanmalar=14141), doc).screens["borc"]
    cap = s.dipnot["captions"]["kisa_vadeli_borclanmalar"]
    assert cap["origin"] == "dipnot" and cap["label"] == "Dipnot 6"
    assert cap["proven_clean"] == 14141.0 and len(cap["rows"]) == 1
    assert s.value_pct == Decimal("0.00")
    assert "Bilanço alt satırları" not in s.numerator_note


def test_face_rows_are_gated_like_a_note(tkbb, lexicon):
    face = _note([("- Banka Kredileri", 826)], ref=None, pages=(4,), origin="bilanco", statement_value=900)
    failed = _note([], ref="6", statement_value=900, reconciles=False, warnings=["no_table: none"])
    doc = _doc("TEST", {"kv_borclanmalar": failed}, {"kv_borclanmalar": face})
    s = _olcum(tkbb, lexicon, _stmt(kisa_vadeli_borclanmalar=900), doc).screens["borc"]
    cap = s.dipnot["captions"]["kisa_vadeli_borclanmalar"]
    assert cap["usable"] is False
    # one sentence, whatever kept the note out (24.12.2026): «dipnotta tablo bulunamadı» was untrue beside a printed table
    assert cap["warnings"] == ["Kısa Vadeli Borçlanmalar (900 TL): Dipnot 6 bu hesapta kullanılmadı; tutarın tamamı üst sınırda sayıldı."]


def test_malformed_bilanco_block_is_refused():
    with pytest.raises(Exception, match="bilanco must be a mapping"):
        parse_notes(dict(_doc("TEST", {}), bilanco=[]))
    with pytest.raises(Exception, match="condensed must be a boolean"):
        parse_notes(dict(_doc("TEST", {}), condensed="yes"))
    with pytest.raises(Exception, match="rate must be a string"):
        parse_notes(_doc("TEST", {"kv_borclanmalar": _note([("A", 1, 19)])}))


def test_caption_names_and_note_references_render_in_turkish():
    assert caption_tr("kv_borclanmalar") == "Kısa Vadeli Borçlanmalar"
    assert caption_tr("kisa_vadeli_borclanmalar") == "Kısa Vadeli Borçlanmalar"
    assert caption_tr("yatirim_faaliyetlerinden_gelirler") == "Yatırım Faaliyetlerinden Gelirler"
    assert caption_tr("finansal_yatirimlar_donen") == TR_CAPTIONS["finansal_yatirimlar"]
    assert caption_tr("bilinmeyen_anahtar") == "sözlük dışı kalem"
    assert clean_note_ref("not.5") == "5" and clean_note_ref("Not 10") == "10"
    assert clean_note_ref("22,1") == "22.1" and clean_note_ref("9,33") == "9, 33"
    assert clean_note_ref("3, 16") == "3, 16" and clean_note_ref(None) == "" and clean_note_ref("") == ""
    assert clean_note_ref("4-9") == "4, 9" and clean_note_ref("25-c") == "25-c"        # BINBN p4; ESEN p5
    assert line_tr("finansal_yatirimlar_duran") == "Finansal Yatırımlar, duran varlıklar" and line_tr("diger_borclar_kv") == "Diğer Borçlar, kısa vadeli"
    assert line_tr("kv_borclanmalar") == "Kısa Vadeli Borçlanmalar" and line_tr("diger_borclar") == "Diğer Borçlar"


def test_no_internal_identifier_or_question_mark_reaches_the_turkish_text(tkbb, lexicon):
    missing = {key: _note([], ref=None, statement_value=100, reconciles=False,
                          warnings=["heading_not_found: statement carries no reference"])
               for key in ("esas_faaliyetlerden_diger_gelirler", "finansman_gelirleri",
                           "yatirim_faaliyetlerinden_gelirler", "kv_borclanmalar", "diger_borclar_kv")}
    doc = _doc("TEST", missing, condensed=True)
    o = _olcum(tkbb, lexicon, _stmt(esas_faaliyet_diger_gelirler=100, finansman_gelirleri=100,
                                    yatirim_faaliyet_gelirleri=100, kisa_vadeli_borclanmalar=100,
                                    diger_borclar=100), doc)
    texts = [s.numerator_note for s in o.screens.values()] + list(o.notes)
    for s in o.screens.values():
        for cap in s.dipnot["captions"].values():
            texts.extend(cap["warnings"])
            texts.append(cap["label"])
    blob = " ".join(texts)
    assert "Dipnot ?" not in blob and "?" not in blob
    for key in list(TR_CAPTIONS) + [c for codes in _IR_PARSER_MAP.values() for c in codes]:
        assert key not in blob, key
    g = o.screens["gelir"]
    assert "Dipnotu kullanılmayan kalemler: " in g.numerator_note
    assert ("Finansman Gelirleri (100 TL): bu satırın dipnot numarası yok; tutarın tamamı üst sınırda "
            "sayıldı.") in g.numerator_note
    assert "bulunamadı" not in blob
    cap = o.screens["borc"].dipnot["captions"]["kisa_vadeli_borclanmalar"]
    assert cap["dipnot_ref"] == "" and cap["label"] == "Dipnot (numarası okunamadı)"


@pytest.mark.parametrize("ref,lines,said", [
    # ALKLC 30.09.2026 p4: the caption names no note, its first sub-line names Not 3
    (None, [(250_381_618, "3"), (7_290_691, None)], "Dipnot 3 bu hesapta kullanılmadı, 7.290.691 TL tutarındaki bölümün "
                                                    "dipnot numarası yok; tutarın tamamı üst sınırda sayıldı."),
    # MOBTL p4: every sub-line names one; SISE p4 «9,33» are two notes
    (None, [(257_672_309, "4")], "Dipnot 4 bu hesapta kullanılmadı; tutarın tamamı üst sınırda sayıldı."),
    ("9, 33", [], "Dipnot 9 ve 33 bu hesapta kullanılmadı; tutarın tamamı üst sınırda sayıldı."),
    # BAKAB p5: no number anywhere on the line
    (None, [], "bu satırın dipnot numarası yok; tutarın tamamı üst sınırda sayıldı."),
    (None, [(257_672_309, None)], "bu satırın dipnot numarası yok; tutarın tamamı üst sınırda sayıldı."),
])
def test_a_caption_without_a_read_note_says_its_amount_and_whether_it_names_a_note(tkbb, lexicon, ref, lines, said):
    note = _note([], ref=ref, statement_value=257_672_309, reconciles=False, warnings=["heading_not_found: no heading"])
    note["alt_satirlar"] = [{"etiket": "x", "tutar": v, "dipnot_ref": r} for v, r in lines]
    doc = _doc("TEST", {"diger_borclar_kv": note})
    s = _olcum(tkbb, lexicon, _stmt(diger_borclar=257_672_309), doc).screens["borc"]
    assert f"Diğer Borçlar, kısa vadeli (257.672.309 TL): {said}" in s.numerator_note
    assert "bulunamadı" not in s.numerator_note


def test_an_empty_line_says_nothing(tkbb, lexicon):
    """PATEK 30.09.2026 p5 «Finansman gelirleri -»: no note is missing."""
    note = _note([], ref=None, statement_value=0, reconciles=False, warnings=["heading_not_found: no heading"])
    s = _olcum(tkbb, lexicon, _stmt(), _doc("TEST", {"finansman_gelirleri": note})).screens["gelir"]
    assert "Finansman Gelirleri" not in s.numerator_note


def test_several_note_numbers_are_named_once_and_in_order():
    assert D.join_note_refs(["9", "9, 33", "", "4"]) == "4, 9, 33"
    assert D.note_refs_tr("4, 9, 33") == "4, 9 ve 33" and D.note_refs_tr("8.3") == "8.3"
    assert D.note_label_tr(D.ORIGIN_NOTE, "9, 33") == "Dipnot 9 ve 33"


def test_note_number_prefixes_are_normalised_in_sentences(tkbb, lexicon):
    doc = _doc("TEST", {"kv_borclanmalar": _note([("Banka kredileri", 500)], ref="not.5")})
    s = _olcum(tkbb, lexicon, _stmt(kisa_vadeli_borclanmalar=500), doc).screens["borc"]
    cap = s.dipnot["captions"]["kisa_vadeli_borclanmalar"]
    assert cap["dipnot_ref"] == "5" and cap["label"] == "Dipnot 5"
    assert "Dipnot 5: Banka kredileri 500 TL etiketten karar verilemedi." in s.numerator_note
    assert "not.5" not in s.numerator_note


def test_usable_note_without_rows_prints_no_empty_sentence(tkbb, lexicon):
    doc = _doc("TEST", {"diger_borclar_uv": _note([], ref="2.09.06", statement_value=0),
                        "diger_borclar_kv": _note([("İlişkili olmayan taraflara diğer borçlar", 300)], ref="8")})
    s = _olcum(tkbb, lexicon, _stmt(diger_borclar=300), doc).screens["borc"]
    assert "Dipnot 2.09.06:" not in s.numerator_note and ": ." not in s.numerator_note
    assert s.dipnot["captions"]["diger_borclar"]["label"] == "Dipnot 8"


def test_joint_captions_pass_through_the_contract(tkbb, lexicon):
    joint = ["kv_borclanmalar", "uv_borclanmalar"]
    doc = _doc("TEST", {
        "kv_borclanmalar": _note([("Kısa vadeli banka kredileri", 700)], ref="11", joint_captions=joint,
                                 total_row=None, joint_total=1000),
        "uv_borclanmalar": _note([("Uzun vadeli kiralama yükümlülükleri", 300)], ref="11",
                                 joint_captions=joint, total_row=None, joint_total=1000),
    })
    o = _olcum(tkbb, lexicon, _stmt(kisa_vadeli_borclanmalar=700, uzun_vadeli_borclanmalar=300), doc)
    caps = o.screens["borc"].dipnot["captions"]
    assert caps["kisa_vadeli_borclanmalar"]["joint_captions"] == joint
    assert caps["uzun_vadeli_borclanmalar"]["usable"] and caps["uzun_vadeli_borclanmalar"]["proven_clean"] == 300.0
    assert o.screens["borc"].value_pct == Decimal("7.00")
