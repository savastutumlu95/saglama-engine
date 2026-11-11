"""Release 1o (11.11.2026): a fund row prints the fund's code and the fund's own name, never the managing company's name
(engine/fon_etiketi.py). A fund's code and name identify it; the manager's name is not needed to read a balance-sheet
line. One rule for every fund manager alike; display only, after the measurement; strings only.

The labels below are printed in companies' own statements as the live records quote them (release 1m export).
"""

from __future__ import annotations
import copy
import json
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
