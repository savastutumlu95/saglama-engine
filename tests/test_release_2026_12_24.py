"""Release of 24.12.2026: the weeks in which a measurement was withdrawn are no «earlier measurement» on the page."""

from __future__ import annotations
import pytest
from saglama_engine.engine.duzeltmeler import CorrectionIntegrityError, geri_cekme_araliklari, load_corrections


def test_aralik_yalniz_alani_olan_kapanmis_geri_cekmede():
    g = {"ticker": "AAAA", "date": "2026-09-05", "action": "olcum_geri_cekildi", "status": "kapandi"}
    assert geri_cekme_araliklari([g]) == {}
    assert geri_cekme_araliklari([{**g, "geri_cekme_sonu": "2026-12-24"}]) == {"AAAA": [("2026-09-05", "2026-12-24")]}


@pytest.mark.parametrize("ek", [{"status": "acik", "geri_cekme_sonu": "2026-12-24"}, {"geri_cekme_sonu": "2026-09-05"},
                                {"action": "not", "geri_cekme_sonu": "2026-12-24"}])
def test_yanlis_yerdeki_alan_gunlugu_durdurur(tmp_path, ek):
    import hashlib
    import json
    belge = tmp_path / "saglama/pipeline/data/raw/x.pdf"
    belge.parent.mkdir(parents=True)
    belge.write_bytes(b"%PDF")
    e = {"ticker": "AAAA", "date": "2026-09-05", "action": "olcum_geri_cekildi", "status": "kapandi", "ozet": "a", "gerekce": "b",
         "kanit": {"file": "data/raw/x.pdf", "sha256": hashlib.sha256(b"%PDF").hexdigest(), "pages": [1]}, **ek}
    (tmp_path / "duzeltmeler.json").write_text(json.dumps({"dataset": "duzeltmeler", "entries": [e]}), encoding="utf-8")
    with pytest.raises(CorrectionIntegrityError, match="geri_cekme_sonu"):
        load_corrections(tmp_path, repo_root=tmp_path)


def test_ekim_cagrisi_ekim_listesine_gore_notlanir():
    """a member that leaves in December does not change the grade of October's forecast; a later joiner does not either"""
    from datetime import date

    from saglama_engine.engine.cagri import members_at_start
    satir = lambda gun, kod, olay, e=("XKTUM",): {"etkin_tarih": gun, "kod": kod, "olay": olay, "endeksler": list(e)}  # noqa: E731
    ici = [satir("2026-09-10", "ALVES", "endeksten_cikarildi"), satir("2026-10-01", "GRSEL", "endekse_alindi", ("XSRDK",)),
           satir("2026-12-01", "SEKUR", "endeksten_cikarildi"), satir("2026-12-05", "YENI", "endekse_alindi"),
           satir("2026-11-01", "GOKNR", "endekse_alindi", ("XKTMT",))]
    assert members_at_start({"AAAA", "GOKNR", "YENI"}, ici, date(2026, 10, 1)) == {"AAAA", "GOKNR", "SEKUR"}


@pytest.mark.parametrize("etiket, bas, bit, beklenen, yazi", [
    ("2026/09", "2026-04-01", "2026-09-30", "2026/04-09", "1 Nisan – 30 Eylül 2026"),      # ARENA, BORSK: six months, not nine
    ("2026/10", "2026-02-01", "2026-10-31", "2026/02-10", "1 Şubat – 31 Ekim 2026"),        # MAVI
    ("2026/09", None, "2026-09-30", "2026/09", "2026/09"),                                  # no start read: nothing guessed
    ("2026/03", "2025-04-01", "2026-03-31", "2026/03", "2026/03"),                          # across a year end: the old label
])
def test_ozel_mali_yil_kapsadigi_aylarla_yazilir(etiket, bas, bit, beklenen, yazi):
    from saglama_engine.engine.cagri import _fiscal_year_company, donem_yazi
    from saglama_engine.engine.duzeltmeler import donem_sonu
    from saglama_engine.engine.statements import special_year_label
    d = special_year_label(etiket, {"start": bas, "end": bit})
    assert d == beklenen and donem_yazi(d) == yazi
    assert donem_sonu(d) == donem_sonu(etiket) and _fiscal_year_company({"period": d})


def test_eski_etiketli_not_yeni_etiketli_kaydi_durdurmaz():
    from saglama_engine.engine.duzeltmeler import ayni_donem, published_figure_mismatches
    assert ayni_donem("2026/06", "2026/04-06") and ayni_donem("2026/9A", "2026/9A")
    assert not ayni_donem("2026/9A", "2026/04-09") and not ayni_donem("2026/06", "2026/04-09") and not ayni_donem("2026/07-09", "2026/04-09")
    e = {"ticker": "ARENA", "date": "2026-11-05", "ozet": "", "yayimlanan": {"ekran": "borc", "donem": "2026/06", "ust_sinir_pct": 41.4}}
    o = {"period": "2026/04-06", "ratios": {"borc": {"upper_pct": 41.4}}}
    assert published_figure_mismatches([e], {"ARENA": o}) == []
    assert published_figure_mismatches([e], {"ARENA": {**o, "ratios": {"borc": {"upper_pct": 41.5}}}})


def test_tek_acik_satirda_arindirma_iki_ucu_gosterir():
    """ARASE under the ruling: 1,22 to 23,34 %, 1,77 % without the line; EREGL's small line keeps the usual note"""
    from decimal import Decimal
    from types import SimpleNamespace

    from saglama_engine.engine.arindirma import arindirma_block
    ekran = lambda pay, payda, alt, ek: SimpleNamespace(numerator=Decimal(pay), denominator=Decimal(payda), okuma_tam=True, bounded=True,  # noqa: E731
                                                        value_pct=(Decimal(pay) * 100 / Decimal(payda)).quantize(Decimal("0.01")), lower_pct_effective=Decimal(alt),
                                                        components={"ek_suphe": Decimal(ek)} if ek else {})
    arase = arindirma_block(SimpleNamespace(screens={"gelir": ekran(7501136803, 32138543519, "1.22", 6932570403)}))
    assert (arase["alt_pct"], arase["oran_pct"], arase["satirsiz_pct"]) == (1.22, 23.34, 1.77)
    assert "biraz üzerinde" not in arase["note"] and "yüzde 1,22 ile 23,34 arasında" in arase["note"] and "en çok yüzde 1,77" in arase["note"]
    # from one point on both ends are given, and the line that makes more than half of the gap is named; nearer ends keep the
    # plain precaution, without «biraz» (last readers, 24.12.2026)
    d = arindirma_block(SimpleNamespace(screens={"gelir": ekran(381, 10000, "2.46", 77)}))
    assert (d["alt_pct"], d["oran_pct"], d["satirsiz_pct"]) == (2.46, 3.81, 3.04) and "biraz" not in d["note"]
    d = arindirma_block(SimpleNamespace(screens={"gelir": ekran(381, 10000, "2.46", 60)}))
    assert (d["alt_pct"], d["oran_pct"]) == (2.46, 3.81) and "satirsiz_pct" not in d and "biraz" not in d["note"]
    # OSTIM, FONET, AHGAZ: what the statement states twice, takes back or writes on two lines is called by its name
    d = arindirma_block(SimpleNamespace(screens={"gelir": ekran(970, 10000, "2.10", 700)}), None, [{"kural": "celisen_dipnot", "value": 700}])
    assert d["satirsiz_pct"] == 2.7 and "raporun iki yerinde farklı yazılan gelirden" in d["note"]
    d = arindirma_block(SimpleNamespace(screens={"gelir": ekran(970, 10000, "2.10", 700)}), None, [{"kural": "donem_ici_netlesme", "value": 700}])
    assert d["satirsiz_pct"] == 2.9 and "üçüncü çeyrekte geri alınan" in d["note"]            # taken out of the denominator too
    d = arindirma_block(SimpleNamespace(screens={"gelir": ekran(304, 10000, "2.46", 0)}))
    assert set(d) == {"oran_pct", "method", "note"} and "Tutar gerçeğin üzerinde çıkabilir." in d["note"]


def test_dipnotun_tek_belirsiz_satiri_da_adiyla_yazilir():
    """BLUME: the gain on selling a subsidiary is 13,98 of 14,79 %; a line under three points keeps the usual note"""
    from decimal import Decimal
    from types import SimpleNamespace

    from saglama_engine.engine.arindirma import arindirma_block

    def blok(pay, alt, satirlar, usable=True):
        gelir = SimpleNamespace(numerator=Decimal(pay), denominator=Decimal(10000), okuma_tam=True, bounded=True, components={},
                                value_pct=(Decimal(pay) / 100).quantize(Decimal("0.01")), lower_pct_effective=Decimal(alt),
                                dipnot={"captions": {"yatirim": {"usable": usable, "rows": [{"label": a, "value": v, "category": k} for a, v, k in satirlar]}}})
        return arindirma_block(SimpleNamespace(screens={"gelir": gelir}))
    d = blok(1479, "0.56", [("Bağlı ortaklık  satış karları", 1398.0, "belirsiz"), ("Faiz", 56.0, "faiz")])
    assert (d["alt_pct"], d["oran_pct"], d["satirsiz_pct"]) == (0.56, 14.79, 0.81)
    assert "«Bağlı ortaklık satış karları» satırından geliyor" in d["note"] and "biraz üzerinde" not in d["note"]
    d = blok(1000, "1.00", [("Kira", 440.0, "belirsiz"), ("Hurda", 430.0, "belirsiz")])
    assert d["satirsiz_pct"] == 1.3 and "iki satırdan geliyor: «Kira» ve «Hurda»" in d["note"]
    for d in (blok(400, "0.50", [("Diğer", 160.0, "belirsiz")]), blok(1479, "0.56", [("Satış", 1398.0, "uygun")]), blok(1479, "0.56", [("Satış", 1398.0, "belirsiz")], usable=False)):
        assert set(d) == {"oran_pct", "alt_pct", "method", "note"} and "tek bir satırdan" not in d["note"]


@pytest.mark.parametrize("varlik, kaynak, tutar", [(7168889628, 7168889627, True), (18132488177, 18132488178, True), (100, 98, False), (100, None, False)])
def test_bilanco_denkligi_bir_birimlik_yuvarlamayi_tasir(varlik, kaynak, tutar):
    """BAKAB and TGSAS print their two totals one lira apart; two units apart is still not proven"""
    from saglama_engine.engine.statements import _bilanco_denk
    assert _bilanco_denk({"value": varlik}, {"value": kaynak}) is tutar
    assert _bilanco_denk({"value": varlik}, None) is False


def test_toplam_kaynaklarin_tekil_yazimi_okunur():
    from saglama_engine.ir import parse
    spec = next(c for c in parse.CAPTIONS if c.code == "toplam_kaynaklar")
    assert "toplam yukumlulukler ve ozkaynak" in spec.patterns


def test_formun_j_tablosu_iki_satiri_tam_tl_ile_okunur():
    """row 2 participation loans, row 3 lease certificates; a zero, an unread unit or an unread amount gives nothing"""
    from saglama_engine.engine.beyan_siniri import beyan_edilen_j_satiri
    satir = lambda a, b, birim="TL": {"unit": birim, "tables": {"J": {"rows": [  # noqa: E731
        {"label": "1) Faizli krediler", "value": "9"}, {"label": "2) Katılım bankalarından alınmış krediler", "value": a},
        {"label": "3) Kira sertifikası, sukuk vb. faizsiz finansal araçlarda yapılmış ihraçlar", "value": b}]}}}
    assert [beyan_edilen_j_satiri(satir("271.405.487", "500.000.000"), n) for n in (2, 3)] == [271405487, 500000000]
    assert [beyan_edilen_j_satiri(satir("0", "54.392.509", "1.000 TL"), n) for n in (2, 3)] == [None, 54392509000]
    assert [beyan_edilen_j_satiri(satir("12", "x", "?"), n) for n in (2, 3)] == [None, None]
