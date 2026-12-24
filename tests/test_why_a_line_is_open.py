"""Second round of the last readers (24.12.2026): what a page says of a line whose note is not used, where a row
stands, why it is open, and a table that adds up to both ends. Every example is a published record of 30.09.2026; the page is named."""

from __future__ import annotations
import dataclasses
from decimal import Decimal
import pytest
from saglama_engine.engine import screens as S
from saglama_engine.engine import tablo_kalemleri as K
from saglama_engine.engine.dipnot import (
    ACIK_NEDENLER, KullanilmayanSatir, NoteRow, acik_neden, heading_ref, load_lexicon, note_not_used_tr, parse_notes, build_evidence,
)
from saglama_engine.engine.rulesets import DEFAULT_RULESETS_DIR, load_ruleset
from saglama_engine.engine.statements import parse_statement

LEX = load_lexicon()
TKBB = load_ruleset(DEFAULT_RULESETS_DIR / "tkbb_current.yaml")
D = Decimal


# -- the sentence --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("satir,kiralama,baska,cumle", [
    # TRMET p4: 149.386 = 67.000 loans + 82.386 leases; the page said the whole line was in the upper bound
    (KullanilmayanSatir("kv_borclanmalar", D(149386)), D(82386), (), "Kısa Vadeli Borçlanmalar (149.386 bin TL): bu satırın dipnot numarası yok; 82.386 bin TL "
                                                                    "kiralama borcu düşüldü, kalan 67.000 bin TL üst sınırda sayıldı."),
    (KullanilmayanSatir("uv_borclanmalar", D(307763)), D(307763), (), "Uzun Vadeli Borçlanmalar (307.763 bin TL): tamamı kiralama borcudur ve düşüldü."),
    # DAPGM Not 7: the same note prices another line of the ratio
    (KullanilmayanSatir("uv_borclanmalarin_kv_kisimlari", D(5), "7"), D(0), ("7",), "Uzun Vadeli Borçlanmaların Kısa Vadeli Kısımları (5 bin TL): Dipnot 7 bu satır için "
                                                                                   "kullanılmadı; tutarın tamamı üst sınırda sayıldı."),
    # KOCMT p4 cites note 28, the notes end at 27
    (KullanilmayanSatir("diger_borclar_kv", D(950730), olmayan="28"), D(0), (), "Diğer Borçlar, kısa vadeli (950.730 bin TL): bilançonun gösterdiği Dipnot 28 raporda yok; "
                                                                               "tutarın tamamı üst sınırda sayıldı."),
])
def test_a_line_whose_note_is_not_used_says_what_of_it_counts(satir, kiralama, baska, cumle):
    assert note_not_used_tr(satir, "bin TL", kiralama, frozenset(baska)) == cumle


def test_the_number_is_the_one_the_notes_own_heading_prints():
    assert heading_ref("53", "NOT 54 – NAKİT AKIŞ TABLOSUNA İLİŞKİN AÇIKLAMALAR") == "54"        # DNISI, FADE p3 print 53
    assert heading_ref("17", "DİPNOT 18 - YATIRIM FAALİYETLERİNDEN GELİRLER") == "18"             # PARSN p5
    assert heading_ref("8", "Not 8.1 Krediler") == "8" and heading_ref("4, 22", "NOT 22 – ESAS FAALİYETLERDEN") == "4, 22"
    assert heading_ref("6", "") == "6" and heading_ref("", "7. FİNANSAL BORÇLAR") == ""


def test_net_is_only_what_the_label_calls_net():
    net = S._NET_ETIKET.search
    assert net("ticari borçlara ilişkin reeskont faizi geliri net") and net("yatırım faaliyetlerinden gelirler/giderler")
    # «kâr/zarara yansıtılan» names an asset class (MOGAN, OYAKC, PATEK, VAKKO)
    assert not net("gerçeğe uygun değer farkı kar/zarara yansıtılan diğer finansal yatırımlar")


# -- why a row is open ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("ekran,etiket,neden", [
    ("gelir", "Reeskont faiz gelirleri", "reeskont"), ("gelir", "Faiz ve vade farkı gelirleri", "iki_kalem"), ("gelir", "Elektrik gelirleri", "kural_yok"),
    ("gelir", "Fon Gerçeğe Uygun Değer Farkları", "fon"), ("varlik", "Nakit", "nakit"), ("varlik", "Hacı Ömer Sabancı Holding A.Ş.", "pay"),
    ("varlik", "Ziraat Portföy-Halkbank Kısa Vadeli Kira Sertifikası Katılım Fonu", "fon_banka"), ("varlik", "Vadesiz bloke mevduat", "bloke"),
    ("borc", "TL", "borc_adi"), ("borc", "Dipnot tablosunun yuvarlama farkı", "yuvarlama"), ("borc", "İlişkili taraflardan bono ihracı", "alt_sinir_disi"),
])
def test_the_reason_beside_an_open_row(ekran, etiket, neden):
    row = NoteRow(etiket, D(1))
    c = LEX.classify(etiket, "", ekran)
    assert c.category == "belirsiz" and acik_neden(row, ekran, c.category, c.basis_clause, c.note) == neden and neden in ACIK_NEDENLER


def test_promotion_income_is_open_until_the_bank_is_named_and_viop_is_derivative_income():
    assert LEX.classify("Banka Promosyon Geliri", "", "gelir").category == "belirsiz"                      # ORGE Not 23 p30
    assert LEX.classify("Katılım bankası promosyon geliri", "", "gelir").category == "uygun"
    assert [LEX.classify(x, "", "gelir").rule_id for x in ("Viop Gelirleri", "VİOP gelirleri")] == ["turev", "turev"]     # CEMZY p26, ALFAS


# -- one small document through the engine -------------------------------------------------------------------------
def _satir(ad, tutar, **k):
    return {"label": ad, "value": tutar, "raw": [], "footnote": None, "rate": None, **k}


def _belge(notes, **ust):
    return {"ticker": "TEST", "period_end": "2026-09-30", "extracted_at": "2026-12-24T04:00:00+03:00", "extractor_version": "test", "source": {}, "notes": notes, "warnings": [], **ust}


def _dipnot(rows, tutar, **k):
    return {"dipnot_ref": "9", "pages": [33], "heading": "NOT 9 – DİĞER BORÇLAR", "statement_value": tutar, "rows": rows, "total_row": None, "reconciles": True, "warnings": [], **k}


def _olc(captions, belge):
    zero = {k: 0 for k in ("hasilat", "esas_faaliyet_diger_gelirler", "finansman_gelirleri", "yatirim_faaliyet_gelirleri", "finans_sektoru_hasilati", "ozkaynak_yontemi_kar_zarar",
                           "nakit_ve_nakit_benzerleri", "finansal_yatirimlar", "turev_araclar_varlik", "finans_sektoru_alacaklar", "ozkaynak_yontemi_yatirimlar", "istirak_yatirimlari",
                           "kisa_vadeli_borclanmalar", "uv_borclanmalarin_kv_kisimlari", "uzun_vadeli_borclanmalar", "turev_araclar_yukumluluk", "finans_sektoru_borclar", "diger_borclar")}
    stmt = parse_statement({"ticker": "TEST", "name": "Test", "period_end": "2026-09-30", "unit": "TL", "captions": {**zero, "toplam_varliklar": 1000, "hasilat": 1000, **captions},
                            "sources": [{"label": "x", "url": "https://example.com/x.pdf", "date": "2026-11-01"}]})
    ev = build_evidence(stmt, parse_notes(belge), LEX)
    stmt = dataclasses.replace(ev.statement(stmt), parser_version="")
    return stmt, S.compute_olcum(stmt, TKBB, dipnot=ev)


def test_a_row_of_the_balance_sheet_is_not_put_under_the_note_and_empty_rows_go():
    """KONKA p4, p34: 54.082.517 to related parties stands on the balance sheet, Not 9 has only the other rows"""
    n = _dipnot([_satir("Diğer", 5), _satir("Sayım farkı", 0), _satir("İlişkili Taraflara Diğer Borçlar", 7, bilanco=4)], 12)
    _st, o = _olc({"diger_borclar": 12}, _belge({"diger_borclar_kv": n}))
    not_ = o.screens["borc"].numerator_note
    assert "Dipnot 9: Diğer 5 TL etiketten karar verilemedi. Bilanço (sayfa 4): İlişkili Taraflara Diğer Borçlar 7 TL etiketten karar verilemedi." in not_
    assert "Sayım farkı" not in not_
    rows = o.screens["borc"].dipnot["captions"]["diger_borclar"]["rows"]
    assert [r.get("bilanco") for r in rows] == [None, None, 4]


def _toplam(o, st, satirlar, ekran):
    k = K.tablo_kalemleri(o, st, satirlar)[ekran]
    rows = [(r["value"], r["category"]) for c in o.screens[ekran].dipnot["captions"].values() if c["usable"] for r in c["rows"]] + [(x["tutar"], x["sinif"]) for x in k["kalemler"]]
    return k, sum(v for v, c in rows if c != "uygun"), sum(v for v, c in rows if c == "faiz")


def test_the_half_no_note_opens_and_the_amounts_outside_the_form_are_rows_of_the_table():
    """BIMAS p3, p28: the fund of the current line stood in the numerator and in no row, because the long-term line has no note"""
    n = _dipnot([_satir("Yatırım fonu", 36)], 36, heading="NOT 5 – FİNANSAL YATIRIMLAR", dipnot_ref="5")
    ek = [{"ekran": "varlik", "kural": "imtiyaz_varligi", "label": "İmtiyaz sözleşmeleri", "sayfa": 3, "dipnot": None, "satir": 1, "value": 20}]
    items = {"finansal_yatirimlar_donen": {"value": 36, "page": 3, "dipnot_ref": "5"}, "finansal_yatirimlar_duran": {"value": 6, "page": 3, "dipnot_ref": None}}
    st, o = _olc({"finansal_yatirimlar": 42}, _belge({"finansal_yatirimlar_donen": n}, ek_suphe=ek))
    k, ust, alt = _toplam(o, st, items, "varlik")
    assert (ust, alt) == (62, 0) and D(str(ust)) == o.screens["varlik"].numerator and (k["fark"], k["alt_fark"]) == (0, 0)
    assert [(x["kod"], x["tutar"], x["neden"]) for x in k["kalemler"]] == [("finansal_yatirimlar_duran", 6.0, "dokum_yok"), ("imtiyaz_varligi", 20.0, "imtiyaz_varligi")]


def test_a_deduction_no_row_owns_goes_off_the_lower_end_and_stays_in_the_upper_one():
    """ARCLK Not 4 p22: «Satış amaçlı elde tutulan varlıklara transfer (6.890.512)»"""
    t = lambda sinif, kural, **k: {"sinif": sinif, "kural": kural, "sayfa": 22, "sutun": "baslik", **k}  # noqa: E731
    n = _dipnot([_satir("Vadesiz mevduat", 30, talimat=t("uygun", "vadesiz_mevduat")), _satir("Vadeli mevduat", 60, talimat=t("faiz", "vadeli_mevduat")),
                 _satir("Transfer", -7, talimat=t("belirsiz", None, karar="dipnot satırını yazmıyor", dagitilmayan=True))], 83, heading="NOT 4 – NAKİT", dipnot_ref="4")
    st, o = _olc({"nakit_ve_nakit_benzerleri": 83}, _belge({"nakit_ve_nakit_benzerleri": n}))
    s = o.screens["varlik"]
    k, ust, alt = _toplam(o, st, {"nakit_ve_nakit_benzerleri": {"value": 83, "page": 3}}, "varlik")
    assert (s.numerator, D(str(s.components["alt_sinir_pay"]))) == (60, 53) and (ust, alt) == (60, 53)
    assert "Transfer -7 TL alt sınırdan düşüldü." in s.numerator_note and [x["kod"] for x in k["kalemler"]] == ["dagitilmayan"]


def test_the_second_name_a_note_gives_a_row_is_quoted_and_its_effect_stated():
    """LKMNH Not 4 p28"""
    t = {"sinif": "uygun", "kural": "katilim_hesabi", "sayfa": 28, "sutun": "baslik", "celiski": {"sayfa": 28, "metin": "vadeli mevduatların faiz oranı %37’dir"}}
    ad = "Vadeli Katılım Hesabı"
    t["kural"] = LEX.classify(ad, "", "varlik").rule_id
    n = _dipnot([_satir(ad, 50, talimat=t), _satir("Kasa", 2, talimat={"sinif": "uygun", "kural": "kasa", "sayfa": 28, "sutun": "baslik"})], 52, heading="NOT 4 – NAKİT", dipnot_ref="4")
    _st, o = _olc({"nakit_ve_nakit_benzerleri": 52}, _belge({"nakit_ve_nakit_benzerleri": n}))
    assert ("«Vadeli Katılım Hesabı» satırı (50 TL) kendi adına göre uygun sayıldı. Aynı dipnot bu tutarı başka bir adla da anıyor (sayfa 28): "
            "«vadeli mevduatların faiz oranı %37’dir». Satır belirsiz sayılsaydı oran en çok yüzde 5,00 olurdu.") in o.screens["varlik"].numerator_note
    assert o.screens["varlik"].dipnot["captions"]["nakit_ve_nakit_benzerleri"]["rows"][0]["neden"] == "celiski"


def test_an_expense_on_trade_is_named_with_the_ratio_it_would_at_most_make():
    """SANKO p43, p4: the figures stay"""
    b = _belge({}, ticari_faiz={"gider": 90, "ticari_borc": 247, "sayfa": 43, "dipnot": "35", "metin": "faiz ve vade farkı"})
    _st, o = _olc({"diger_borclar": 1}, b)
    s = o.screens["borc"]
    assert (s.numerator, s.value_pct) == (1, D("0.10"))
    assert ("Rapor ticari işlemler için 90 TL «faiz ve vade farkı» gideri yazıyor (dipnot 35, sayfa 43), hangi borca ait olduğunu yazmıyor. Ticari borçların tamamı faizli "
            "sayılsaydı oran en çok yüzde 24,80 olurdu; sonuç değişmezdi.") in s.numerator_note
