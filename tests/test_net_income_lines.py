"""Review wave 3 (4 Nov 2026): a net-only
finance or investment line read through the gross income rows of its own note.

AMB-12 (rulesets/AMBIGUITIES.md): «Bazı şirketler finansman gelir ve giderini gelir
tablosunda tek bir net satırda sunar; brüt faiz geliri yalnız dipnotta görünür …
Ayrıştırıcının dipnottaki faiz gelirini okuması sonraki sürümün konusudur.» The
readers' template  takes the gross income lines of the footnote. When
the note the line cites does not print them, the line stays as it was (Policy A:
warned, nothing counted).

Each rule has a synthetic test ([VARSAYIM] transports, never issuer facts) and the
primary tests are pinned to the archived documents (file name + sha256 + PDF page +
the amount printed on that page, read by hand on 04.11.2026 with pdftotext -layout).
Documents are looked up in the git-ignored archive ``data/raw/ir/<T>/`` and the
staging folders ``data/work/*/raw/<batch>/<T>/``; the primary tests skip when the
file is absent.
"""

from __future__ import annotations
from decimal import Decimal
import pytest
from saglama_engine.engine.dipnot import build_evidence, load_lexicon, parse_notes
from saglama_engine.engine.rulesets import load_all
from saglama_engine.engine.screens import compute_olcum
from saglama_engine.engine.statements import REQUIRED_CAPTIONS, parse_statement

SHA = "ab" * 32


@pytest.fixture(scope="module")
def tkbb():
    return load_all()["tkbb_current"]


@pytest.fixture(scope="module")
def lexicon():
    return load_lexicon()


# --------------------------------------------------------------------------- #
# 3. engine: 4C/4E take the gross only through the whole chain (synthetic)    #
# --------------------------------------------------------------------------- #
def _stmt(value=130000, **overrides) -> dict:
    captions = {k: 0 for k in REQUIRED_CAPTIONS}
    captions.update({"hasilat": 1000000, "toplam_varliklar": 1000000})
    captions.update(overrides)
    return {
        "ticker": "TEST", "name": "TEST A.Ş.", "period_end": "2026-09-30", "unit": "TL", "captions": captions,
        "sources": [{"label": "t", "url": "https://example.com/t.pdf", "sha256": SHA,
                     "date": "2026-09-30", "fetched_at": "2026-10-10T00:00:00Z"}],
        "net_income_lines": [{"caption": "finansman_gelirleri", "parser_code": "finansman_gelirleri",
                              "presentation": "net_line", "page": 5,
                              "caption_text": "Finansman gelirleri / (Giderleri)", "value": value,
                              "dipnot_ref": "22"}],
    }


def _notes_doc(face_value=130000, gross=160000, other=-30000, rows=None, other_row=None) -> dict:
    rows = rows or [("Kur farkı geliri / (gideri)", 100000), ("Kar payı / faiz geliri / (gideri)", 60000)]
    note = {
        "dipnot_ref": "22", "pages": [53], "heading": "DİPNOT 22: FİNANSMAN GELİRLERİ VE GİDERLERİ",
        "statement_value": gross, "rows": [{"label": lab, "value": val, "raw": [str(val)], "footnote": None,
                                            "rate": None} for lab, val in rows],
        "total_row": gross, "reconciles": True, "warnings": ["net_presentation: test"],
        "net_sunum": {"presentation": "net_line", "face_caption": "Finansman gelirleri / (Giderleri)",
                      "face_page": 5, "face_value": face_value, "face_dipnot_ref": "22", "note_number": "22",
                      "note_total": face_value, "gross_income": gross,
                      "other_rows": [{"label": "Diğer finansman giderleri",
                                      "value": other if other_row is None else other_row}],
                      "other_rows_sum": other},
    }
    return {"ticker": "TEST", "period_end": "2026-09-30", "source": {"file": "t.pdf", "sha256": SHA},
            "extractor_version": "0.2.4.8.6", "extracted_at": "2026-11-04T00:00:00Z",
            "notes": {"finansman_gelirleri": note}, "bilanco": {}}


def test_engine_counts_the_gross_income_of_a_net_line_in_4c_and_4e(tkbb, lexicon):
    stmt = parse_statement(_stmt())
    evidence = build_evidence(stmt, parse_notes(_notes_doc()), lexicon)
    olcum = compute_olcum(stmt, tkbb, dipnot=evidence)
    g = olcum.screens["gelir"]
    assert g.denominator == Decimal(1160000)                  # 4E = Hasılat + the gross income
    assert g.components["C_toplam"] == Decimal(160000)        # 4C
    assert g.numerator == Decimal(60000)                      # the uygun kur farkı row is deducted (4D)
    assert "«Finansman gelirleri / (Giderleri)» kâr veya zarar tablosunda net sunuldu (sayfa 5)" \
        in g.numerator_note
    assert "160.000 TL" in g.numerator_note and "(30.000 TL) gelir sayılmadı" in g.numerator_note
    assert stmt.caption("finansman_gelirleri") == 0           # the statement itself is unchanged


@pytest.mark.parametrize("stmt_kwargs,doc_kwargs,why", [
    ({"value": 130001}, {}, "tablodaki net satırla eşleşmiyor"),
    ({"finansman_gelirleri": 5}, {}, "tablo bu kalemi ayrıca yazıyor"),
    ({}, {"gross": 160001}, "gelir satırları dipnot tutarına eşit değil"),
    ({}, {"other": -29999}, "gelir ve gider satırları tablodaki net tutara eşit değil"),
    ({}, {"other_row": 30000}, "ayrılan gider satırları tutarsız"),
    ({}, {"rows": [("Kur farkı geliri", 170000), ("Faiz gideri", -10000)]}, "gelir satırları"),
])
def test_engine_refuses_a_net_note_that_does_not_tie(tkbb, lexicon, stmt_kwargs, doc_kwargs, why):
    stmt = parse_statement(_stmt(**stmt_kwargs))
    evidence = build_evidence(stmt, parse_notes(_notes_doc(**doc_kwargs)), lexicon)
    assert evidence.net_gross == {}
    assert any(why in w for w in evidence.warnings), evidence.warnings
    olcum = compute_olcum(stmt, tkbb, dipnot=evidence)
    assert olcum.screens["gelir"].denominator == Decimal(1000000) + stmt.caption("finansman_gelirleri")


def test_engine_applies_nothing_when_the_notes_are_of_another_document(tkbb, lexicon):
    stmt = parse_statement(_stmt())
    doc = _notes_doc()
    doc["source"]["sha256"] = "cd" * 32
    evidence = build_evidence(stmt, parse_notes(doc), lexicon)
    assert evidence.usable is False and evidence.net_gross == {}
    assert compute_olcum(stmt, tkbb, dipnot=evidence).screens["gelir"].denominator == Decimal(1000000)


def test_statement_refuses_a_net_line_outside_the_income_captions():
    data = _stmt()
    data["net_income_lines"][0]["caption"] = "nakit_ve_nakit_benzerleri"
    with pytest.raises(Exception, match="not a 4C caption"):
        parse_statement(data)
