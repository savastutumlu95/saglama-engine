"""Yayın bekletmesi (engine/bekletme.py; corrections release of 04.11.2026).

Three engine rules of the 04.11.2026 fix round apply to every record. On a few
published records they move a bound only part of the way to the value two blind
readers derived (or move a bound no reader checked), and the two-reader rule forbids
publishing such a figure. ``data/curated/yayin_bekletme.json`` names those
screens; for the named source document the named rule keeps its published
behaviour on the named screen, and on no other screen or document.

Synthetic tests pin each rule's hold; the curated file is checked against the
stored parses and the archived PDFs (skipped when the git-ignored data is absent).
"""

from __future__ import annotations
import json
from decimal import Decimal
from pathlib import Path
import pytest
from saglama_engine.engine import bekletme, compute_olcum, load_all
from saglama_engine.engine.dipnot import load_lexicon
from saglama_engine.engine.statements import adapt_ir_parser_output, parse_statement
from saglama_engine.ir import parse as parser

SHA0 = "0" * 64


@pytest.fixture
def hold_file(tmp_path, monkeypatch):
    """Write a hold file and point the engine at it; ``None`` removes it."""
    path = tmp_path / "yayin_bekletme.json"
    monkeypatch.setenv(bekletme.PATH_ENV, str(path))
    bekletme.clear_cache()

    def write(entries):
        if entries is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(json.dumps({"dataset": "yayin_bekletme", "entries": entries}), encoding="utf-8")
        bekletme.clear_cache()
    yield write
    bekletme.clear_cache()


def _hold(ekran, kural, ticker="SENTE", sha=SHA0):
    return {"ticker": ticker, "donem": "2026/6A", "kaynak_sha256": sha, "ekran": ekran, "kural": kural,
            "gerekce": "[VARSAYIM] sentetik bekletme"}


# --------------------------------------------------------------------------- #
# loader                                                                       #
# --------------------------------------------------------------------------- #
def test_missing_file_holds_nothing(hold_file):
    hold_file(None)
    assert bekletme.holds() == frozenset()
    assert not bekletme.held("SENTE", SHA0, "varlik", "turev_alt_sinir")


def test_a_hold_names_one_document_one_screen_and_one_rule(hold_file):
    hold_file([_hold("varlik", "turev_alt_sinir")])
    assert bekletme.held("SENTE", SHA0, "varlik", "turev_alt_sinir")
    assert bekletme.held("SENTE", SHA0.upper(), "varlik", "turev_alt_sinir")
    assert not bekletme.held("SENTE", SHA0, "borc", "turev_alt_sinir")         # another screen
    assert not bekletme.held("SENTE", "1" * 64, "varlik", "turev_alt_sinir")   # another document
    assert not bekletme.held("SENTE", SHA0, "varlik", "iki_kalem")             # another rule
    assert not bekletme.held("OTHER", SHA0, "varlik", "turev_alt_sinir")
    assert not bekletme.held("SENTE", None, "varlik", "turev_alt_sinir")


@pytest.mark.parametrize("bad", [
    {"kural": "faiz_orani"},                    # not one of the three rules
    {"ekran": "toplam"},
    {"kaynak_sha256": "abc"},
    {"ticker": "sente"},
    {"gerekce": ""},
    {"donem": None},
])
def test_an_invalid_entry_stops_the_run(hold_file, bad):
    hold_file([dict(_hold("varlik", "turev_alt_sinir"), **bad)])
    with pytest.raises(bekletme.HoldError):
        bekletme.holds()


def test_a_duplicate_or_a_foreign_dataset_stops_the_run(hold_file, tmp_path):
    hold_file([_hold("varlik", "turev_alt_sinir"), _hold("varlik", "turev_alt_sinir")])
    with pytest.raises(bekletme.HoldError):
        bekletme.holds()
    path = Path(bekletme._path())
    path.write_text(json.dumps({"dataset": "duzeltmeler", "entries": []}), encoding="utf-8")
    bekletme.clear_cache()
    with pytest.raises(bekletme.HoldError):
        bekletme.holds()
    with pytest.raises(bekletme.HoldError):
        bekletme.held("SENTE", SHA0, "varlik", "no_such_rule")


# --------------------------------------------------------------------------- #
# turev_alt_sinir (class U01)                                                  #
# --------------------------------------------------------------------------- #
def _statement(**captions):
    base = {
        "hasilat": 1000, "esas_faaliyet_diger_gelirler": 0, "finansman_gelirleri": 0,
        "yatirim_faaliyet_gelirleri": 0, "finans_sektoru_hasilati": 0, "ozkaynak_yontemi_kar_zarar": 0,
        "nakit_ve_nakit_benzerleri": 100, "finansal_yatirimlar": 0, "turev_araclar_varlik": 0,
        "finans_sektoru_alacaklar": 0, "ozkaynak_yontemi_yatirimlar": 0, "istirak_yatirimlari": 0,
        "toplam_varliklar": 1000, "kisa_vadeli_borclanmalar": 200, "uv_borclanmalarin_kv_kisimlari": 0,
        "uzun_vadeli_borclanmalar": 0, "turev_araclar_yukumluluk": 0, "finans_sektoru_borclar": 0,
        "diger_borclar": 0,
    }
    base.update(captions)
    return parse_statement({
        "ticker": "SENTE", "name": "[VARSAYIM] sentetik", "period_end": "2026-06-30", "unit": "TL",
        "captions": base, "adjustments": {},
        "sources": [{"label": "[VARSAYIM]", "sha256": SHA0, "date": "2026-06-30"}],
    })


def test_held_screen_keeps_its_published_lower_bound_the_other_screen_takes_the_rule(hold_file):
    stmt = _statement(turev_araclar_varlik=50, turev_araclar_yukumluluk=30)
    hold_file(None)
    free = compute_olcum(stmt, load_all()["tkbb_current"]).screens
    assert (free["varlik"].lower_numerator, free["borc"].lower_numerator) == (Decimal(50), Decimal(30))
    hold_file([_hold("varlik", "turev_alt_sinir")])
    held = compute_olcum(stmt, load_all()["tkbb_current"]).screens
    # the held screen: the published behaviour (derivatives in the upper bound only)
    assert (held["varlik"].numerator, held["varlik"].lower_numerator) == (Decimal(150), Decimal(0))
    assert "türev araçlar satırı" not in held["varlik"].numerator_note
    # the other screen of the same record: the new rule
    assert (held["borc"].numerator, held["borc"].lower_numerator) == (Decimal(230), Decimal(30))
    assert held["varlik"].components["alt_sinir_turev_bilanco"] == Decimal(0)


# --------------------------------------------------------------------------- #
# kiralama_alt_satir (class U02)                                               #
# --------------------------------------------------------------------------- #
def _ir_doc():
    # [VARSAYIM] INGRM's layout: an amount-less caption over «- Diğer …» and
    # «- Kiralama işlemlerinden borçlar» (the decomposition-leaf test's input)
    parent = {
        "value": 300, "page": 5, "section": "kv",
        "caption_text": ("Uzun vadeli borçlanmaların kısa vadeli kısımları (alt kalemlerden: "
                         "- Diğer uzun vadeli borçlanmaların kısa vadeli kısımları + - Kiralama işlemlerinden borçlar)"),
        "raw_values": ["4", "200", "150", "4", "100", "90"],
        "decomposition": [
            {"caption": "- Diğer uzun vadeli borçlanmaların kısa vadeli kısımları", "value": 200,
             "raw_values": ["4", "200", "150"], "dipnot_ref": "4"},
            {"caption": "- Kiralama işlemlerinden borçlar", "value": 100,
             "raw_values": ["4", "100", "90"], "dipnot_ref": "4"},
        ],
    }
    items = {
        "hasilat": {"value": 1000, "page": 6}, "nakit_ve_nakit_benzerleri": {"value": 100, "page": 4},
        "toplam_varliklar": {"value": 1000, "page": 4}, "toplam_kaynaklar": {"value": 1000, "page": 5},
        "toplam_kv_yukumlulukler": {"value": 300, "page": 5, "section": "kv"},
        "toplam_uv_yukumlulukler": {"value": 0, "page": 5, "section": "uv"},
        "uv_borclanmalarin_kv_kisimlari": parent,
    }
    return {"ticker": "SENTE", "statement_date": "2026-06-30", "parse_confidence": "full", "unit": "TL",
            "line_items": items, "warnings": [], "parser_version": parser.PARSER_VERSION,
            "source": {"sha256": SHA0, "file": "sentetik.pdf", "fetched_at": "2026-08-20T10:00:00+00:00"}}


def test_held_borc_screen_reads_lease_sub_rows_with_the_published_rule(hold_file):
    hold_file(None)
    assert [r["basis"] for r in adapt_ir_parser_output(_ir_doc())["covered_leases"]] == ["decomposition_leaf"]
    free = compute_olcum(parse_statement(_ir_doc()), load_all()["tkbb_current"]).screens["borc"]
    assert (free.numerator, free.value_pct) == (Decimal(200), Decimal("20.00"))
    hold_file([_hold("borc", "kiralama_alt_satir")])
    assert adapt_ir_parser_output(_ir_doc())["covered_leases"] == []
    held = compute_olcum(parse_statement(_ir_doc()), load_all()["tkbb_current"]).screens["borc"]
    assert (held.numerator, held.value_pct) == (Decimal(300), Decimal("30.00"))
    # a hold on another document leaves the rule on
    hold_file([_hold("borc", "kiralama_alt_satir", sha="1" * 64)])
    assert len(adapt_ir_parser_output(_ir_doc())["covered_leases"]) == 1


# --------------------------------------------------------------------------- #
# iki_kalem (gelir_kalemleri v3 joined labels)                                 #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("label,screen", [
    ("Banka vadeli mevduatları faiz ve kur farkı gelirleri", "gelir"),      # OSTIM 2026/6A Dipnot 17
    ("Vadeli Mevduatlar ve Yatırım Fon Hesapları (**)", "varlik"),          # YIGIT 2026/6A
])
def test_joined_label_rule_off_on_a_held_screen_only(label, screen):
    import dataclasses

    lexicon = load_lexicon()
    assert lexicon.classify(label, None, screen).category == "belirsiz"
    off = dataclasses.replace(lexicon, joined_rule_off=frozenset({screen}))
    assert off.classify(label, None, screen).category == "faiz"
    other = next(s for s in ("gelir", "varlik", "borc") if s != screen)
    assert dataclasses.replace(lexicon, joined_rule_off=frozenset({other})).classify(
        label, None, screen).category == "belirsiz"
