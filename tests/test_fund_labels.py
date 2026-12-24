"""Release 1o (11.11.2026): a fund row prints the fund's code and the fund's own name, never the managing company's name
(engine/fon_etiketi.py). A fund's code and name identify it; the manager's name is not needed to read a balance-sheet
line. One rule for every fund manager alike; display only, after the measurement; strings only.

The labels below are printed in companies' own statements as the live records quote them (release 1m export).
"""

from __future__ import annotations
import copy
import json
import re
import pytest
from saglama_engine.engine.fon_etiketi import fon_etiketi, fon_etiketlerini_uygula

# (printed label, shown label): eleven managers from real records (OZATD 30.09.2026, ASTOR, RALYH, EMPAE, SSAAT)
GERCEK = [
    ("- Ak Portföy Birinci Para Piyasası Serbest Fonu - PUR", "PUR - Birinci Para Piyasası Serbest Fonu"),
    ("- Ak Portföy Para Piyasası Fonu - ALE", "ALE - Para Piyasası Fonu"),
    ("- Azimut Portföy Kısa Vadeli Serbest Fonu - KVS", "KVS - Kısa Vadeli Serbest Fonu"),
    ("Albaraka Portföy Yönetim A.Ş. Ostim Girişim Sermayesi Yatırım Fonu", "Ostim Girişim Sermayesi Yatırım Fonu"),
    ("Hedef Portföy Yönetim A.Ş. Kıymet Girişim Sermayesi Yatırım Fonu", "Kıymet Girişim Sermayesi Yatırım Fonu"),
    ("Re-Pie Portföy Yönetimi A.Ş. Arf Girişim Sermayesi Yatırım Fonu", "Arf Girişim Sermayesi Yatırım Fonu"),
    ("Rota Portföy Yönetimi A.Ş. Girişim Sermayesi Yatırım Fonu", "Girişim Sermayesi Yatırım Fonu"),
    # a parent caption before the fund is not printed: the row sits under its caption on the page
    ("Finansal Yatırımlar / Deniz Portföy Onüçüncü Serbest Fon -Döviz-Avro)", "Onüçüncü Serbest Fon -Döviz-Avro)"),
    ("Finansal Yatırımlar / Pandus Portföy Yönetim A.Ş. Beşinci Hisse Senedi Serbest Fon",
     "Beşinci Hisse Senedi Serbest Fon"),
    ("Finansal Yatırımlar / Tera Portföy TLY Yatırım Fonu", "TLY Yatırım Fonu"),
    ("Ziraat Portföy-Halkbank Kısa Vadeli Kira Sertifikası Katılım Fonu",
     "Halkbank Kısa Vadeli Kira Sertifikası Katılım Fonu"),
    # SSAAT 30.09.2026 Not 6 (p.20): a table with two text columns, the manager's short name beside the code, then the
    # fund under its manager (notes 0.2.5.9 joins them with « / »); a distributor bank may stand first
    ("Albaraka Portföy -PVK / Albaraka Portföy Kısa Vadeli Katılım Serbest (TL) Fon",
     "PVK - Kısa Vadeli Katılım Serbest (TL) Fon"),
    ("Emlak Katılım -EP1 / Emlak Katılım Portföy Para Piyasası Katılım (TL) Fonu", "EP1 - Para Piyasası Katılım (TL) Fonu"),
    ("Vakıf Katılım- VKV / Vakıf Katılım Portföy Kısa Vadeli Kira Sertifikaları Katılım Fonu",
     "VKV - Kısa Vadeli Kira Sertifikaları Katılım Fonu"),
    ("Garanti Portföy -GPN / Garanti Portföy Para Piyasası Katılım (TL) Fonu", "GPN - Para Piyasası Katılım (TL) Fonu"),
    ("Nurolbank / Nurol Portföy - NSP / Nurol Portföy Para Piyasası Katılım Fonu", "NSP - Para Piyasası Katılım Fonu"),
]


@pytest.mark.parametrize("basili,gosterilen", GERCEK)
def test_real_fund_rows_lose_the_managers_name(basili, gosterilen):
    assert fon_etiketi(basili) == gosterilen
    yonetici = basili.split(" / ")[-1].split("Portföy")[0].strip(" -")
    assert yonetici and yonetici.split()[0] not in fon_etiketi(basili)
    assert fon_etiketi(gosterilen) == gosterilen          # idempotent


def test_a_short_name_column_beside_the_code_is_left_out_too():
    # invented manager «Örnek Türk»: its short name prints beside the code without «Portföy»
    assert fon_etiketi("Örnek Türk- KKT / Örnek Türk Portföy İkinci Kısa Vadeli Katılım Serbest (TL) Fon") == \
        "KKT - İkinci Kısa Vadeli Katılım Serbest (TL) Fon"
    # a row that prints only the manager and the code: the code alone, never the manager
    assert fon_etiketi("Örnek Portföy -ABC") == "ABC"
    assert fon_etiketi("Örnek Portföy - ABC") == "ABC"


def test_code_first_in_every_printed_form():
    # «KOD - (… Fonu)», «… Fonu (KOD)», «… Fonu - KOD» (invented manager «Örnek»)
    assert fon_etiketi("KKT - (Örnek Türk Portföy İkinci Kısa Vadeli Katılım Serbest Fonu)") == \
        "KKT - İkinci Kısa Vadeli Katılım Serbest Fonu"
    assert fon_etiketi("Örnek Portföy Para Piyasası Fonu (ABC)") == "ABC - Para Piyasası Fonu"
    assert fon_etiketi("Örnek Portföy Para Piyasası Fonu - ABC") == "ABC - Para Piyasası Fonu"


def test_empty_code_slot():
    assert fon_etiketi("- Örnek Portföy Para Piyasası Fonu - ") == "Para Piyasası Fonu"


@pytest.mark.parametrize("etiket", [
    "BSM Berrak Serbest Fon",                          # BESTE: no «Portföy»
    "Albaraka Büyütech Fon",                           # EMPAE
    "Yatırım fonları",
    "Wahed FTSE USA Shariah ETF",                      # a foreign fund
    "iShares MSCI World Islamic UCITS ETF",
    "Portföy yönetim ücretleri",                       # «Portföy» with no manager before it
    "Örnek Portföy Yönetimi A.Ş.'den alacaklar",       # a manager, but no fund named after it
    "",
])
def test_unchanged_when_no_fund_manager_is_named(etiket):
    assert fon_etiketi(etiket) == etiket


def _blok() -> dict:
    return {
        "status": "uygun", "period": "2026/9A",
        "ratios": {"varlik": {
            "value_pct": 0.61, "lower_pct": 0.42, "numerator_try": 1.0,
            "numerator_note": "Finansal yatırımlar: Örnek Portföy Para Piyasası Fonu (ABC) 3.775 TL uygun; Yatırım fonları 10 TL.",
            "dipnot": {"captions": {"finansal_yatirimlar": {"rows": [
                {"label": "Örnek Portföy Para Piyasası Fonu (ABC)", "value": 3775.0, "category": "uygun"},
                {"label": "Yatırım fonları", "value": 10.0, "category": "uygun"},
            ]}}},
        }},
    }


def _sayilar(o, yol=""):
    if isinstance(o, dict):
        for k, v in o.items():
            yield from _sayilar(v, f"{yol}.{k}")
    elif isinstance(o, list):
        for i, v in enumerate(o):
            yield from _sayilar(v, f"{yol}[{i}]")
    elif isinstance(o, (int, float)) and not isinstance(o, bool):
        yield yol, o


def test_block_rows_and_notes_follow_and_no_number_moves():
    once = _blok()
    sonra, degisen = fon_etiketlerini_uygula(copy.deepcopy(once))
    assert degisen == {"Örnek Portföy Para Piyasası Fonu (ABC)": "ABC - Para Piyasası Fonu"}
    rows = sonra["ratios"]["varlik"]["dipnot"]["captions"]["finansal_yatirimlar"]["rows"]
    assert [r["label"] for r in rows] == ["ABC - Para Piyasası Fonu", "Yatırım fonları"]
    assert "Örnek" not in json.dumps(sonra, ensure_ascii=False)
    assert "ABC - Para Piyasası Fonu 3.775 TL" in sonra["ratios"]["varlik"]["numerator_note"]
    assert dict(_sayilar(once)) == dict(_sayilar(sonra))
    # nothing to do: the same object comes back
    yok = {"ratios": {"borc": {"dipnot": {"captions": {"x": {"rows": [{"label": "Banka kredileri", "value": 1.0}]}}}}}}
    assert fon_etiketlerini_uygula(yok) == (yok, {})
    assert fon_etiketlerini_uygula(None) == (None, {})


def test_publication_audit_compares_under_the_same_rule():
    """The publication audit recomputes every record and compares the published olcum block with it: it applies the
    same display rule to the recomputation, so a fund label without its manager is no mismatch while every number is
    still compared (release 1o's export: integrity findings 0, with the six records whose labels the rule shortens)."""
    import inspect

    from saglama_engine.engine import publication

    kaynak = inspect.getsource(publication)
    assert "expected_contract, _ = fon_etiketlerini_uygula(expected.to_contract_olcum())" in kaynak


def test_pit_stores_new_runs_under_the_same_rule():
    """The point-in-time store keeps each run's result as computed, with fund labels the way the site prints them
    (engine/pit.py record_olcum); runs recorded before release 1o stay as written."""
    import inspect

    from saglama_engine.engine import pit

    assert "result, _ = fon_etiketlerini_uygula(result)" in inspect.getsource(pit.PitStore.record_olcum
                                                                              if hasattr(pit, "PitStore") else pit)


from saglama_engine.engine.fon_etiketi import (  # noqa: E402
    ACIK_ROLLER, _YONETICI, _YONETICI_CUMLEDE, dipnot_metni, fon_kodlari, log_girdisi, log_metni,
)

# the seven records' footnotes of the 1o review (finding 1), as printed; the names are other managers', never the pilot's
DIPNOTLAR_1P = {
    "NETCD": ("IRP - İş Portföy Yönetimi A.Ş. Agro Girişim Sermayesi Yatırım Fonu", "IRP - Agro Girişim Sermayesi Yatırım Fonu"),
    "KBORU": ("Bu kapsamda Şirket, yükümlülüğünü yerine getirmek amacıyla Albaraka Portföy Yönetimi A.Ş. tarafından kurulan "
              "SGLOBE Girişim Sermayesi Yatırım Fonu paylarına yatırım gerçekleştirmiştir.",
              "Bu kapsamda Şirket, yükümlülüğünü yerine getirmek amacıyla […] tarafından kurulan SGLOBE Girişim Sermayesi "
              "Yatırım Fonu paylarına yatırım gerçekleştirmiştir."),
    "LOGO": ("Şirket, İstanbul Portföy Yönetimi AŞ. Logo Ventures II Girişim Sermayesi Yönetim Fonu’na 11.200 bin ABD doları "
             "kaynak taahhüdünde bulunmuştur.",
             "Şirket, […] Logo Ventures II Girişim Sermayesi Yönetim Fonu’na 11.200 bin ABD doları kaynak taahhüdünde bulunmuştur."),
    "AKFIS": ("Şirket’e ait bazı gayrimenkullerin Akfen Gayrimenkul ve Girişim Sermayesi Portföy Yönetimi A.Ş. Birinci "
              "Gayrimenkul Yatırım Fonu (“Akfen Fon”)’na devredilmesi karşılığında alınan katılım fonu tutarları",
              "Şirket’e ait bazı gayrimenkullerin […] Birinci Gayrimenkul Yatırım Fonu (“Akfen Fon”)’na devredilmesi "
              "karşılığında alınan katılım fonu tutarları"),
    "KFEIN": ("Söz konusu fonlar ölçülmektedir. Azimut Portföy, İş Portföy, Piramit Menkul Kıymetler gibi çeşitli fonlardan "
              "ve hisse senetlerinden oluşmaktadır.",
              "Söz konusu fonlar ölçülmektedir. […], Piramit Menkul Kıymetler gibi çeşitli fonlardan ve hisse senetlerinden "
              "oluşmaktadır."),
    "BKRGY": ("Şirket, kısa vadeli finansal yatırımlarını Atlas Portföy dışındakileri gerçeğe uygun değer ile finansal "
              "tablolarına yansıtmış olup para piyasası fonlarından oluşmaktadır.",
              "Şirket, kısa vadeli finansal yatırımlarını […] dışındakileri gerçeğe uygun değer ile finansal tablolarına "
              "yansıtmış olup para piyasası fonlarından oluşmaktadır."),
    "GENIL": ("%13,65 pay karşılığında 537.901.314 TL tutarındaki hisseden oluşmaktadır. İstanbul Portföy Yönetimi A.Ş. "
              "tarafından 15 Aralık 2025 tarihinde hazırlanmış değerleme raporuna göre değer düşüklüğü yoktur.",
              "%13,65 pay karşılığında 537.901.314 TL tutarındaki hisseden oluşmaktadır. […] tarafından 15 Aralık 2025 "
              "tarihinde hazırlanmış değerleme raporuna göre değer düşüklüğü yoktur."),
}
# release 1q (after a review): a record page names no fund manager, by construction. In a footnote sentence every
# portfolio management company's name prints as «[…]», as in 1p; it prints as written only in a role on the closed list
# ACIK_ROLLER, which today has one entry, the author of a valuation or expert report (GENIL's form)
MASKELI = ("NETCD", "KBORU", "LOGO", "AKFIS", "KFEIN", "BKRGY")


def _listesiz_yonetici(metin: str) -> bool:
    """True when the text still prints a manager's name outside a role on the closed list, or a label naming one."""
    return any(not any(d.match(metin, m.end()) for _, d in ACIK_ROLLER) for m in _YONETICI_CUMLEDE.finditer(metin)) or bool(
        _YONETICI.search(metin) and not re.search(r"[.:;!?](?:\s|$)", re.sub(r"A\.?\s?[ŞS]\.", "", metin)))


@pytest.mark.parametrize("kod", MASKELI)
def test_footnotes_print_without_the_managers_name(kod):
    """The six records' footnotes print exactly as live 1p prints them: «[…]» for every manager outside a listed role
    (KFEIN's «[…], […]» once), NETCD's label."""
    basili, beklenen = DIPNOTLAR_1P[kod]
    goster = dipnot_metni(basili)
    assert goster == beklenen
    assert not _listesiz_yonetici(goster)
    # every figure of the printed footnote stays, in order
    sayi = re.compile(r"\d[\d.,]*")
    assert sayi.findall(goster) == sayi.findall(basili)


def test_the_closed_list_of_roles_has_one_entry():
    """A new role is a new entry with its own test, never a looser pattern: this test names every entry."""
    assert [rol for rol, _ in ACIK_ROLLER] == ["degerleme_raporu_yazari"]


def test_genil_prints_its_valuer_the_one_listed_role():
    """GENIL: «… Portföy Yönetimi A.Ş. tarafından 15 Aralık 2025 tarihinde hazırlanmış değerleme raporuna göre» names the
    author of a valuation report, the one role on the list: the footnote prints as the company wrote it."""
    basili, _eski = DIPNOTLAR_1P["GENIL"]
    assert dipnot_metni(basili) == basili
    assert not _listesiz_yonetici(dipnot_metni(basili))


@pytest.mark.parametrize("metin, beklenen", [
    # the listed role, in made-up sentences: a valuation report and an expert report, each dated, print as written
    ("Değer, Örnek Portföy Yönetimi A.Ş. tarafından 3 Mart 2026 tarihinde hazırlanmış değerleme raporuna dayanır.",
     "Değer, Örnek Portföy Yönetimi A.Ş. tarafından 3 Mart 2026 tarihinde hazırlanmış değerleme raporuna dayanır."),
    ("Arsa, Örnek Portföy tarafından 9 Ekim 2025 tarihinde hazırlanmış ekspertiz raporunda yer alan değerle izlenir.",
     "Arsa, Örnek Portföy tarafından 9 Ekim 2025 tarihinde hazırlanmış ekspertiz raporunda yer alan değerle izlenir."),
    # roles that are not on the list: «[…]», whatever the company does
    ("Mevduatlar, Örnek Portföy aracılığıyla tutulmaktadır.", "Mevduatlar, […] aracılığıyla tutulmaktadır."),
    ("Şirket, Örnek Portföy Yönetimi A.Ş. tarafından yönetilen Birinci Serbest Fon paylarını almıştır.",
     "Şirket, […] tarafından yönetilen Birinci Serbest Fon paylarını almıştır."),
    # near the listed form but not it (no date, «hazırlanan rapora»): not on the list, «[…]»
    ("Değer, Örnek Portföy Yönetimi A.Ş. tarafından hazırlanan rapora dayanır.", "Değer, […] tarafından hazırlanan rapora dayanır."),
    # two companies joined by «ve» are one run of capitalised words, as in 1p: one «[…]»
    ("Örnek Portföy ve Başka Portföy gibi çeşitli fonlardan oluşur.", "[…] gibi çeşitli fonlardan oluşur."),
])
def test_a_name_prints_only_in_a_listed_role(metin, beklenen):
    assert dipnot_metni(metin) == beklenen


@pytest.mark.parametrize("metin", [
    "Portföy yönetim ücretleri gider olarak kaydedilmiştir.",           # no proper name before «Portföy»
    "Kısa vadeli banka mevduatlarından oluşmaktadır.",                   # no manager at all
    # KRGYO: «Portföyünün» is a word, not a company
    "Portföyünün tamamı devamlı olarak, kira sertifikaları ve katılma hesaplarından oluşan fonlardır.",
    "",
])
def test_footnotes_without_a_manager_print_unchanged(metin):
    assert dipnot_metni(metin) == metin


def test_the_block_rule_reaches_footnotes_and_moves_no_number():
    blok = {"ratios": {"varlik": {"lower_pct": 0.0, "upper_pct": 1.5, "dipnot": {"captions": {"finansal_yatirimlar": {
        "rows": [{"label": "Fon yatırımları (*)", "value": 1063.0,
                  "footnote": DIPNOTLAR_1P["NETCD"][0]},
                 {"label": "Diğer", "value": 12.0, "footnote": DIPNOTLAR_1P["KBORU"][0]}]}}}}}}
    yeni, degisen = fon_etiketlerini_uygula(blok)
    rows = yeni["ratios"]["varlik"]["dipnot"]["captions"]["finansal_yatirimlar"]["rows"]
    assert [r["footnote"] for r in rows] == [DIPNOTLAR_1P["NETCD"][1], DIPNOTLAR_1P["KBORU"][1]]
    assert [r["value"] for r in rows] == [1063.0, 12.0] and yeni["ratios"]["varlik"]["upper_pct"] == 1.5
    assert set(degisen) == {DIPNOTLAR_1P["NETCD"][0], DIPNOTLAR_1P["KBORU"][0]}


def test_a_log_quote_of_a_fund_row_drops_the_managers_short_name():
    """SSAAT's closed varlık note (05.11.2026) quotes «Vakıf Katılım- VKV 104.990.914» (s. 20): the record's own rows
    print the fund as «VKV - …», so the log prints «[…]- VKV 104.990.914» (s. 20). The log file keeps the text as
    published; only the pages print the shorter quote."""
    metin = ("Belgede basılı satırlar: «Finansal Yatırımlar 6 934.604.933» (s. 3); «Vakıf Katılım- VKV 104.990.914» (s. 20); "
             "«- Vadesiz mevduatlar 128.171.821» (s. 20).")
    kodlar = fon_kodlari({"x": "VKV - Bir Katılım Fonu", "y": "KKT"})
    assert kodlar == {"VKV", "KKT"}
    assert log_metni(metin, kodlar) == metin.replace("«Vakıf Katılım- VKV 104.990.914»", "«[…]- VKV 104.990.914»")
    assert log_metni(metin, {"KKT"}) == metin and log_metni(metin, set()) == metin
    girdi = {"ticker": "SSAAT", "date": "2026-11-05", "ozet": "Özet.", "gerekce": metin, "kanit": {"pages": [3, 20]}}
    yeni = log_girdisi(girdi, kodlar)
    assert yeni["gerekce"] != metin and yeni["ozet"] == "Özet." and yeni["kanit"] == girdi["kanit"]
    assert log_girdisi(girdi, set()) is girdi


def test_a_manager_in_brackets_after_the_fund_goes_too_and_no_row_stands_out():
    """UCAYM 30.09.2026 p28 (24.12.2026): seven fund rows, six with the manager and the ISIN in brackets, one whose manager was left out"""
    from saglama_engine.engine.fon_etiketi import fon_etiketi
    assert fon_etiketi("Deniz Portföy Para Piyasası Katılım Serbest Fonu (Deniz Portföy Yönetimi A.Ş, TRYDNZP01700)") == "Para Piyasası Katılım Serbest Fonu"
    assert fon_etiketi("portföy şirketi Para Piyasası Katılım Serbest Fon") == "Para Piyasası Katılım Serbest Fonu"
    assert fon_etiketi("KKT - (Albaraka Türk Portföy Kısa Vadeli Katılım Fonu)") == "KKT - Kısa Vadeli Katılım Fonu"
    assert fon_etiketi("Portföy yönetim ücretleri") == "Portföy yönetim ücretleri"
