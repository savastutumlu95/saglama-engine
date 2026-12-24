"""Interval measurement (alt sınır / üst sınır) tests — lexicon, note gate,
every verdict branch, export contract, divergence split, alerts, purification,
PIT and the publication recomputation. Synthetic fixtures only; no network."""

from __future__ import annotations
import json
from decimal import Decimal
import pytest
import yaml
from saglama_engine.engine import (
    DipnotError,
    RulesetError,
    apply_grace_history,
    build_evidence,
    compute_olcum,
    load_all,
    load_evidence,
    load_lexicon,
    normalise_label,
    parse_statement,
)
from saglama_engine.engine.arindirma import arindirma_block
from saglama_engine.engine.dipnot import (
    LEXICON_FILENAME,
    format_amount_tr,
    parse_lexicon,
    parse_notes,
)
from saglama_engine.engine.pit import PitStore
from saglama_engine.engine.rulesets import DEFAULT_RULESETS_DIR
from saglama_engine.engine.statements import REQUIRED_CAPTIONS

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


def _notes(ticker: str, key: str, rows: list[tuple[str, int, str | None]], *,
           statement_value: int | None = None, reconciles: bool = True,
           period_end: str = "2025-12-31", sha: str = SHA, ref: str = "7") -> dict:
    total = sum(v for _, v, _ in rows)
    return {
        "ticker": ticker, "period_end": period_end,
        "source": {"file": "t.pdf", "sha256": sha},
        "extractor_version": "test", "extracted_at": "2026-01-11T00:00:00Z",
        "notes": {key: {
            "dipnot_ref": ref, "pages": [12], "heading": f"DİPNOT {ref}",
            "statement_value": total if statement_value is None else statement_value,
            "rows": [{"label": lab, "value": val, "raw": [str(val)], "footnote": foot}
                     for lab, val, foot in rows],
            "total_row": total, "reconciles": reconciles, "warnings": [],
        }},
    }


def _olcum(tkbb, lexicon, stmt_data: dict, notes_data: dict | None):
    stmt = parse_statement(stmt_data)
    ev = build_evidence(stmt, parse_notes(notes_data), lexicon) if notes_data else None
    return compute_olcum(stmt, tkbb, dipnot=ev)


# --------------------------------------------------------------------------- #
# 1. lexicon: normalisation, overrides, precedence, file integrity
# --------------------------------------------------------------------------- #
def test_normalise_label_is_turkish_aware():
    assert normalise_label("İSTANBUL  Iğdır") == "istanbul ığdır"
    assert normalise_label("KÂR PAYI GELİRLERİ") == "kâr payı gelirleri"   # diacritics kept
    assert normalise_label("FAİZ\nGELİRLERİ ") == "faiz gelirleri"
    assert normalise_label(None) == ""


@pytest.mark.parametrize("screen,label,footnote,category,rule_id", [
    ("gelir", "FAİZ GELİRLERİ", None, "faiz", "faiz_gelirleri"),
    ("gelir", "Vadeli mevduat faiz gelirleri", None, "faiz", "vadeli_mevduat"),
    ("gelir", "Kur farkı gelirleri", None, "uygun", "kur_farki"),
    ("gelir", "Faiz (Katılım hesapları) gelirleri", None, "uygun", "katilim_kar_payi"),
    ("gelir", "Banka faiz gelirleri (**)",
     "Faiz gelirleri, katılım bankalarından elde edilen kâr paylarından oluşmaktadır.",
     "uygun", "faiz_gelirleri"),                                     # footnote flips faiz -> uygun
    ("gelir", "Adat faiz gelirleri (*)",
     "Adat faiz gelirlerinin tamamı grup içi şirketlerden oluştuğundan dolayı "
     "Katılım Finans İlkeleri Tebliği'ne uyumludur.", "faiz", "adat"),   # claim is noted, never counted
    ("gelir", "Adat faiz gelirleri", None, "faiz", "adat"),
    ("gelir", "Likit fon satış kar ve değerleme farkları", None, "belirsiz", "likit_fon"),
    ("gelir", "Katılım fonu değerleme farkları", None, "uygun", "katilim_kar_payi"),
    ("gelir", "Yatırım fonu (katılım) değerleme farkları", None, "uygun", "likit_fon"),
    ("gelir", "Finansal yatırımlar değer düşüklüğü iptal kazançları", None, "belirsiz", "finansal_yatirim_deger"),
    ("gelir", "Konusu kalmayan karşılıklar", None, "uygun", "karsilik_iptali"),
    ("gelir", "Gecikme faizi gelirleri", None, "belirsiz", "gecikme_faizi"),
    ("gelir", "Gecikme cezası gelirleri", None, "uygun", "gecikme_cezasi"),
    ("gelir", "Temettü gelirleri", None, "belirsiz", "temettu"),
    ("gelir", "Kâr payı gelirleri", None, "belirsiz", "kar_payi"),
    ("gelir", "Katılım hesabı kâr payı gelirleri", None, "uygun", "katilim_kar_payi"),
    ("gelir", "Reeskont gelirleri", None, "belirsiz", "reeskont"),
    ("gelir", "Faizsiz işlemlerden reeskont gelirleri", None, "uygun", "faizsiz_reeskont"),
    ("gelir", "Faizli işlemlerden reeskont gelirleri", None, "faiz", "faizli_reeskont"),
    ("gelir", "Kur korumalı mevduat kur farkı gelirleri", None, "faiz", "kur_korumali_mevduat"),
    ("gelir", "Kur korumalı katılma hesabı gelirleri", None, "uygun", "kur_korumali_mevduat"),
    ("gelir", "Türev işlem kazançları", None, "faiz", "turev"),
    ("gelir", "Yatırım amaçlı gayrimenkuller gerçeğe uygun değer artışı", None, "uygun", "gayrimenkul_deger_artis"),
    ("gelir", "Hurda satış gelirleri", None, "uygun", "hurda_satis"),
    ("gelir", "Diğer", None, "belirsiz", "diger"),
    ("gelir", "Tamamen bilinmeyen bir satır", None, "belirsiz", None),
    ("varlik", "Kasa", None, "uygun", "kasa"),
    ("varlik", "Vadesiz mevduat", None, "uygun", "vadesiz_mevduat"),
    ("varlik", "Vadeli mevduat", None, "faiz", "vadeli_mevduat"),
    ("varlik", "Bankalar", None, "belirsiz", "banka_mevduati"),
    ("varlik", "Katılım bankaları katılma hesapları", None, "uygun", "katilim_kar_payi"),
    ("varlik", "Kira sertifikaları", None, "uygun", "kira_sertifikasi"),
    ("varlik", "Banka faiz tahakkukları", None, "faiz", "faiz_gelirleri"),
    ("varlik", "Devlet tahvilleri", None, "faiz", "tahvil_bono"),
    ("borc", "Banka kredileri", None, "belirsiz", "banka_kredisi"),        # lender type unknown
    ("borc", "Akbank T.A.Ş. kredileri", None, "faiz", "konvansiyonel_banka"),
    ("borc", "Albaraka Türk Katılım Bankası kredileri", None, "uygun", "katilim_bankasi"),
    ("borc", "Uzun vadeli kredilerin anapara taksitleri ve faizleri", None, "faiz", "faiz_gelirleri"),
    ("borc", "Ödenecek vergi ve fonlar", None, "uygun", "vergi_ve_personel_borclari"),
    ("gelir", "Satışlardan elimine edilen faiz", None, "belirsiz", "satis_finansman_bileseni"),
    ("gelir", "Konusu kalmayan şüpheli alacak karşılığı", None, "uygun", "karsilik_iptali"),
    ("borc", "Katılım bankası kredileri", None, "uygun", "katilim_kar_payi"),
    ("borc", "Kiralama işlemlerinden borçlar", None, "uygun", "kiralama_borcu"),
    ("borc", "İhraç edilen finansman bonoları", None, "faiz", "tahvil_bono"),
    ("borc", "İhraç edilen kira sertifikaları", None, "uygun", "kira_sertifikasi"),
    ("borc", "Ortaklara borçlar", None, "belirsiz", "ortaklara_borclar"),
    ("borc", "Kredi kartı borçları", None, "belirsiz", "kredi_karti_borc"),
])
def test_lexicon_classification(lexicon, screen, label, footnote, category, rule_id):
    c = lexicon.classify(label, footnote, screen)
    assert (c.category, c.rule_id) == (category, rule_id)
    if rule_id and rule_id != "karisik":
        assert c.basis_clause and c.note


def test_mixed_row_stays_undecided(lexicon):
    c = lexicon.classify("Faiz ve kur farkı gelirleri", None, "gelir")
    assert (c.category, c.rule_id) == ("belirsiz", "karisik")
    assert "karışık" in c.note
    assert "faiz_gelirleri" in c.matched and "kur_farki" in c.matched


def test_lexicon_file_is_plain_turkish_and_quoted():
    text = (DEFAULT_RULESETS_DIR / LEXICON_FILENAME).read_text(encoding="utf-8")
    assert "—" not in text and "–" not in text            # no em/en dashes
    raw = yaml.safe_load(text)
    assert raw["sozluk_id"] == "gelir_kalemleri"
    ids = [r["id"] for r in raw["rules"]]
    assert len(ids) == len(set(ids))
    for rule in raw["rules"]:
        bases = rule["basis"] if isinstance(rule["basis"], list) else [rule["basis"]]
        for b in bases:
            assert b["source"] == "rehber" and b["clause"] and b["quote"].strip()
    assert {r["category"] for r in raw["rules"]} == {"faiz", "uygun", "belirsiz"}


@pytest.mark.parametrize("mutate,match", [
    (lambda r: r["rules"][0].pop("basis"), "basis missing"),
    (lambda r: r["rules"][0].update(category="yasak"), "category"),
    (lambda r: r["rules"][0].update(screens=["temettu"]), "screens"),
    (lambda r: r["rules"][0].update(match=[]), "match"),
    (lambda r: r["rules"].append(dict(r["rules"][0])), "duplicate id"),
    (lambda r: r.pop("sources"), "sources"),
])
def test_lexicon_loader_refuses_malformed_rules(mutate, match, tmp_path):
    raw = yaml.safe_load((DEFAULT_RULESETS_DIR / LEXICON_FILENAME).read_text(encoding="utf-8"))
    mutate(raw)
    with pytest.raises(RulesetError, match=match):
        parse_lexicon(raw, tmp_path / "broken.yaml")


def test_format_amount_tr():
    assert format_amount_tr(Decimal(1790729), "TL") == "1.790.729 TL"
    assert format_amount_tr(Decimal(7419), "bin TL") == "7.419 bin TL"
    assert format_amount_tr(Decimal("12.5"), "belirtilmemiş") == "12,50 (birim belirtilmemiş)"


# --------------------------------------------------------------------------- #
# 2. every verdict branch (borç screen: T = 33, G = 36.3)
# --------------------------------------------------------------------------- #
BANKA, KIRALAMA, ORTAK = "Akbank T.A.Ş. kredileri", "Kiralama işlemlerinden borçlar", "Ortaklara borçlar"


@pytest.mark.parametrize("rows,expected", [
    # (a) proven-clean deduction pulls the UPPER bound under the threshold -> certain pass
    ([(BANKA, 1000, None), (KIRALAMA, 3000, None), (ORTAK, 1000, None)],
     ("uygun", "uygun", "kesin", "10.00", "20.00")),
    # (b) lower bound above the band -> certain breach, immediate
    ([(BANKA, 4000, None), (ORTAK, 1000, None)],
     ("degil", "asim_bant_ustu", "kesin", "40.00", "50.00")),
    # (c) both bounds inside the band -> certain breach, one-period wait
    ([(BANKA, 3400, None), (ORTAK, 100, None)],
     ("yakin", "asim_bant_ici", "kesin", "34.00", "35.00")),
    # (d) lower bound breaches inside the band, upper bound above it -> breach certain, band not
    ([(BANKA, 3400, None), (ORTAK, 1600, None)],
     ("beyana_bagli", "asim_kesin_bant_belirsiz", "beyana_bagli", "34.00", "50.00")),
    # (e) lower bound passes, upper bound breaches -> undecided
    ([(BANKA, 1000, None), (ORTAK, 4000, None)],
     ("beyana_bagli", "beyana_bagli", "beyana_bagli", "10.00", "50.00")),
])
def test_every_verdict_branch_on_the_borc_screen(tkbb, lexicon, rows, expected):
    total = sum(v for _, v, _ in rows)
    o = _olcum(tkbb, lexicon, _stmt(kisa_vadeli_borclanmalar=total),
               _notes("TEST", "kv_borclanmalar", rows))
    s = o.screens["borc"]
    status, band, certainty, lower, upper = expected
    assert (s.status, s.band_state, s.certainty) == (status, band, certainty)
    assert (s.lower_pct, s.value_pct) == (Decimal(lower), Decimal(upper))
    assert s.upper_pct == s.value_pct and s.numerator == Decimal(upper) * 100
    assert s.lower_numerator == Decimal(lower) * 100
    assert s.dipnot["proven_impure_total"] == float(sum(v for lab, v, _ in rows if lab == BANKA))
    assert s.dipnot["undecided_total"] == float(s.numerator - s.lower_numerator)
    assert "Oran aralığı yüzde" in s.numerator_note or "Alt ve üst sınır aynıdır" in s.numerator_note
    assert o.status == s.status and o.certainty == ("beyana_bagli" if status == "beyana_bagli" else "kesin")
    assert o.beyana_bagli_screens == (("faizli_borclar",) if status == "beyana_bagli" else ())


def test_proven_clean_rows_feed_a_partial_dipnot_adjustment(tkbb, lexicon):
    rows = [(BANKA, 1000, None), (KIRALAMA, 3000, None), (ORTAK, 1000, None)]
    o = _olcum(tkbb, lexicon, _stmt(kisa_vadeli_borclanmalar=5000), _notes("TEST", "kv_borclanmalar", rows))
    s = o.screens["borc"]
    assert s.components["J_toplam"] == Decimal(3000) and s.components["J_dayanak"] == "dipnot"
    assert s.bounded is True                       # partial, never exhaustive
    assert "dipnotlardan ispatlanabilen kadarıyla düşüldü" in s.numerator_note
    assert "Dipnot 7:" in s.numerator_note and "3.000 TL ispatlı uygun" in s.numerator_note
    assert "1.000 TL ispatlı mahzurlu" in s.numerator_note and "etiketten karar verilemedi" in s.numerator_note
    cap = s.dipnot["captions"]["kisa_vadeli_borclanmalar"]
    assert cap["reconciles"] is True and cap["usable"] is True
    assert [r["category"] for r in cap["rows"]] == ["faiz", "uygun", "belirsiz"]
    assert cap["rows"][0]["rule_id"] == "konvansiyonel_banka" and cap["rows"][0]["basis_clause"] == "6.1"


def test_statement_adjustment_block_wins_over_note_deduction(tkbb, lexicon):
    data = _stmt(kisa_vadeli_borclanmalar=5000)
    data["adjustments"] = {"J": {"total": 500, "basis": "beyan", "exhaustive": False}}
    rows = [(BANKA, 1000, None), (KIRALAMA, 3000, None), (ORTAK, 1000, None)]
    s = _olcum(tkbb, lexicon, data, _notes("TEST", "kv_borclanmalar", rows)).screens["borc"]
    assert s.components["J_toplam"] == Decimal(500)          # statement block kept
    assert "dipnot indirimi ayrıca uygulanmadı" in s.numerator_note
    assert s.lower_numerator == Decimal(1000)                # faiz rows still bound from below


def test_income_screen_interval_matches_worked_example(tkbb, lexicon):
    """ZERGY-shaped: finansman 1.798.148 = vadeli mevduat faizi 1.790.729 + kur farkı 7.419;
    yatırım 182.237.027 undecided; hasılat 7.432.359; diğer 18."""
    data = _stmt("ZRGY", hasilat=7432359, esas_faaliyet_diger_gelirler=18,
                 finansman_gelirleri=1798148, yatirim_faaliyet_gelirleri=182237027)
    notes = _notes("ZRGY", "finansman_gelirleri",
                   [("Vadeli mevduat faiz gelirleri", 1790729, None), ("Kur farkı gelirleri", 7419, None)],
                   ref="20")
    notes["notes"]["yatirim_faaliyetlerinden_gelirler"] = {
        "dipnot_ref": "19", "pages": [28], "heading": "DİPNOT 19", "statement_value": 182237027,
        "rows": [{"label": "Finansal yatırımlar değer düşüklüğü iptal kazançları", "value": 140915419, "raw": [], "footnote": None},
                 {"label": "Finansal yatırımlar satış gelirleri", "value": 41321608, "raw": [], "footnote": None}],
        "total_row": 182237027, "reconciles": True, "warnings": [],
    }
    o = _olcum(tkbb, lexicon, data, notes)
    g = o.screens["gelir"]
    assert (g.lower_pct, g.value_pct) == (Decimal("0.94"), Decimal("96.11"))
    assert (g.status, g.band_state, g.certainty) == ("beyana_bagli", "beyana_bagli", "beyana_bagli")
    assert g.components["D_toplam"] == Decimal(7419) and g.components["D_dayanak"] == "dipnot"
    assert "Dipnot 20: Vadeli mevduat faiz gelirleri 1.790.729 TL ispatlı mahzurlu; Kur farkı gelirleri 7.419 TL ispatlı uygun." in g.numerator_note
    assert "Oran aralığı yüzde 0,94 ile 96,11 arasında; karar şirket beyanına bağlı." in g.numerator_note
    assert "4B" in g.numerator_note                          # 4B stated unknown
    assert g.dipnot["proven_impure_total"] == 1790729.0
    assert g.dipnot["proven_clean_total"] == 7419.0
    assert g.dipnot["undecided_total"] == float(182237027 + 18)
    assert o.status == "beyana_bagli"


def test_exhaustive_declaration_makes_bounds_coincide(tkbb, lexicon):
    data = _stmt(finansman_gelirleri=500, kisa_vadeli_borclanmalar=1000)
    data["adjustments"] = {code: {"total": 0, "basis": "beyan", "exhaustive": True} for code in "BDGJ"}
    o = compute_olcum(parse_statement(data), tkbb)
    for s in o.screens.values():
        assert s.lower_pct == s.value_pct and s.certainty == "kesin"
        assert "Alt ve üst sınır aynıdır" in s.numerator_note
    assert o.bounded is False


def test_without_notes_lower_bound_is_zero_and_note_says_so(tkbb):
    o = compute_olcum(parse_statement(_stmt(finansman_gelirleri=2000)), tkbb)
    g = o.screens["gelir"]
    assert g.lower_pct == Decimal("0.00") and g.value_pct == Decimal("16.67")
    assert g.status == "beyana_bagli"
    assert "Dipnot kanıtı yok; ispatlı mahzurlu tutar 0 alındı, alt sınır yüzde 0." in g.numerator_note
    assert g.dipnot["captions"] == {} and g.dipnot["undecided_total"] == 2000.0


# --------------------------------------------------------------------------- #
# 3. the note gate: reconciled / unreconciled / foreign / inconsistent
# --------------------------------------------------------------------------- #
def test_unreconciled_note_is_ignored(tkbb, lexicon):
    rows = [(BANKA, 4000, None), (ORTAK, 1000, None)]
    notes = _notes("TEST", "kv_borclanmalar", rows, reconciles=False)
    s = _olcum(tkbb, lexicon, _stmt(kisa_vadeli_borclanmalar=5000), notes).screens["borc"]
    assert s.lower_pct == Decimal("0.00") and s.status == "beyana_bagli"
    cap = s.dipnot["captions"]["kisa_vadeli_borclanmalar"]
    assert cap["usable"] is False and cap["reconciles"] is False and cap["rows"] == []
    # one sentence: the note is not used and the whole amount counts, never a defect of the company's note
    assert cap["warnings"] == [f"Kısa Vadeli Borçlanmalar (5.000 TL): {w}; tutarın tamamı üst sınırda sayıldı." for w in (
        f"Dipnot {cap['dipnot_ref']} bu hesapta kullanılmadı" if cap["dipnot_ref"] else "bu satırın dipnot numarası yok",)]


def test_reconciliation_claim_is_verified_not_trusted(tkbb, lexicon):
    rows = [(BANKA, 4000, None), (ORTAK, 1000, None)]
    notes = _notes("TEST", "kv_borclanmalar", rows, statement_value=4999)   # rows do not add up
    s = _olcum(tkbb, lexicon, _stmt(kisa_vadeli_borclanmalar=4999), notes).screens["borc"]
    assert s.lower_pct == Decimal("0.00")
    cap = s.dipnot["captions"]["kisa_vadeli_borclanmalar"]
    assert not cap["usable"] and "(4.999 TL)" in cap["warnings"][0] and cap["warnings"][0].endswith("tutarın tamamı üst sınırda sayıldı.")


def test_note_that_disagrees_with_the_statement_caption_is_ignored(tkbb, lexicon):
    rows = [(BANKA, 4000, None), (ORTAK, 1000, None)]                        # note says 5000
    s = _olcum(tkbb, lexicon, _stmt(kisa_vadeli_borclanmalar=6000),         # statement says 6000
               _notes("TEST", "kv_borclanmalar", rows)).screens["borc"]
    assert s.lower_pct == Decimal("0.00") and s.value_pct == Decimal("60.00")
    cap = s.dipnot["captions"]["kisa_vadeli_borclanmalar"]
    assert not cap["usable"] and "(6.000 TL)" in cap["warnings"][0]          # the statement's amount, not the note's


def test_notes_for_another_period_or_document_are_unusable(tkbb, lexicon):
    rows = [(BANKA, 4000, None), (ORTAK, 1000, None)]
    for kw in ({"period_end": "2024-12-31"}, {"sha": "ab" * 32}):
        notes = _notes("TEST", "kv_borclanmalar", rows, **kw)
        o = _olcum(tkbb, lexicon, _stmt(kisa_vadeli_borclanmalar=5000), notes)
        assert o.screens["borc"].lower_pct == Decimal("0.00")
        assert any("kanıt kullanılmadı" in n for n in o.notes)


def test_notes_for_another_ticker_raise(tkbb, lexicon):
    rows = [(BANKA, 4000, None)]
    with pytest.raises(DipnotError, match="ticker"):
        build_evidence(parse_statement(_stmt("AAA", kisa_vadeli_borclanmalar=4000)),
                       parse_notes(_notes("BBB", "kv_borclanmalar", rows)), lexicon)


def test_netted_rows_that_break_the_bounds_are_refused(tkbb, lexicon):
    # a negative clean row would make lower > upper: the note is refused, not repaired
    rows = [(BANKA, 4000, None), (KIRALAMA, -3000, None), (ORTAK, 1000, None)]
    s = _olcum(tkbb, lexicon, _stmt(kisa_vadeli_borclanmalar=2000),
               _notes("TEST", "kv_borclanmalar", rows)).screens["borc"]
    assert s.lower_pct <= s.value_pct
    assert s.dipnot["captions"]["kisa_vadeli_borclanmalar"]["usable"] is False


@pytest.mark.parametrize("mutate,match", [
    (lambda n: n["notes"]["kv_borclanmalar"]["rows"][0].pop("label"), "label"),
    (lambda n: n["notes"]["kv_borclanmalar"]["rows"][0].update(value="çok"), "not numeric"),
    (lambda n: n["notes"]["kv_borclanmalar"].update(reconciles="evet"), "reconciles"),
    (lambda n: n.update(period_end="31.12.2025"), "period_end"),
    (lambda n: n.pop("notes"), "notes"),
])
def test_malformed_notes_files_are_refused(mutate, match):
    notes = _notes("TEST", "kv_borclanmalar", [(BANKA, 4000, None)])
    mutate(notes)
    with pytest.raises(DipnotError, match=match):
        parse_notes(notes)


def test_load_evidence_returns_none_without_a_file(tkbb, lexicon, tmp_path):
    stmt = parse_statement(_stmt("NONE"))
    assert load_evidence(stmt, tmp_path, lexicon) is None
    assert load_evidence(stmt, None, lexicon) is None
    (tmp_path / "NONE.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(DipnotError, match="invalid JSON"):
        load_evidence(stmt, tmp_path, lexicon)


def test_pit_previous_run_treats_interval_as_no_breach(tkbb, lexicon, tmp_path):
    o = _olcum(tkbb, lexicon, _stmt("PIT", kisa_vadeli_borclanmalar=5000),
               _notes("PIT", "kv_borclanmalar", [(BANKA, 1000, None), (ORTAK, 4000, None)]))
    assert o.status == "beyana_bagli"
    with PitStore(tmp_path / "pit.db") as store:
        store.record_olcum(o)
        assert store.previous_run_breached("PIT", "tkbb_current", "2026-06-30") is False
    assert apply_grace_history(previous_breached=True, current=o) == "beyana_bagli"


# --------------------------------------------------------------------------- #
# 6. purification keeps the upper bound
# --------------------------------------------------------------------------- #
def test_arindirma_uses_upper_bound_and_says_so(tkbb, lexicon):
    o = _olcum(tkbb, lexicon, _stmt(finansman_gelirleri=2000),
               _notes("TEST", "finansman_gelirleri",
                      [("Faiz gelirleri", 500, None), ("Kur farkı gelirleri", 500, None), ("Diğer", 1000, None)]))
    g = o.screens["gelir"]
    assert (g.lower_pct, g.value_pct) == (Decimal("4.17"), Decimal("12.50"))
    block = arindirma_block(o)
    # 24.12.2026: a single undecided row of 3 points or more also gives both ends in figures (the row counted / not counted)
    assert set(block) == {"oran_pct", "method", "note", "alt_pct", "satirsiz_pct"}
    assert block["oran_pct"] == 12.5 and block["method"] == "temettu"
    assert block["alt_pct"] == 4.17
    assert "O satır sayılmazsa oran en çok yüzde 4,17 olur." in block["note"]
    data = _stmt(finansman_gelirleri=200)                                        # 1.96 %, uygun
    data["adjustments"] = {code: {"total": 0, "basis": "beyan", "exhaustive": True} for code in "BD"}
    exact = compute_olcum(parse_statement(data), tkbb)
    assert exact.screens["gelir"].lower_pct == exact.screens["gelir"].value_pct
    assert "üst sınırıdır" not in arindirma_block(exact)["note"]


def test_unreconciled_note_with_blank_amount_does_not_invalidate_the_file():
    """The extractor leaves an unreadable row blank and marks the note unreconciled;
    the company's other notes stay usable and the audit must not stop the release."""
    from saglama_engine.engine.dipnot import parse_notes
    data = {
        "ticker": "TEST", "period_end": "2026-03-31", "source": {"file": "x.pdf", "sha256": "0" * 64},
        "extractor_version": "0.1.0", "extracted_at": "2026-09-15T20:00:00Z",
        "notes": {
            "uv_borclanmalar": {"dipnot_ref": "6", "pages": [20], "heading": "6. BORÇLANMALAR",
                                "statement_value": 100, "rows": [{"label": "Avro krediler", "value": None,
                                "raw": ["6,35", "64.548.292"], "footnote": None}],
                                "total_row": None, "reconciles": False,
                                "warnings": ["ambiguous_columns: more amounts (4) than columns (2)"]},
            "finansman_gelirleri": {"dipnot_ref": "20", "pages": [29], "heading": "20. FİNANSMAN GELİRLERİ",
                                    "statement_value": 10, "rows": [{"label": "Faiz gelirleri", "value": 10,
                                    "raw": ["10"], "footnote": None}], "total_row": 10, "reconciles": True,
                                    "warnings": []},
        },
    }
    doc = parse_notes(data)
    assert doc.notes["uv_borclanmalar"].reconciles is False and doc.notes["uv_borclanmalar"].rows == ()
    assert doc.notes["finansman_gelirleri"].reconciles is True and doc.notes["finansman_gelirleri"].rows[0].value == 10
    with pytest.raises(DipnotError):
        bad = json.loads(json.dumps(data))
        bad["notes"]["finansman_gelirleri"]["rows"][0]["value"] = None   # reconciled note needs every amount
        parse_notes(bad)


def test_note_made_only_of_total_rows_is_not_evidence(tkbb, lexicon):
    """A note that just repeats the caption total decomposes nothing (ARFYE-shaped)."""
    data = _stmt(finansal_yatirimlar=534129977)
    notes = _notes("TEST", "finansal_yatirimlar_donen", [("Toplam", 534129977, None)])
    s = _olcum(tkbb, lexicon, data, notes).screens["varlik"]
    cap = s.dipnot["captions"]["finansal_yatirimlar"]
    assert cap["usable"] is False and cap["rows"] == []
    assert cap["warnings"][0].startswith("Finansal Yatırımlar, dönen varlıklar (534.129.977 TL): ")
