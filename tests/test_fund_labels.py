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

# (printed label, shown label): seven managers from real records (OZATD 30.09.2026, ASTOR, RALYH, EMPAE)
GERCEK = [
    ("- Ak Portföy Birinci Para Piyasası Serbest Fonu - PUR", "PUR - Birinci Para Piyasası Serbest Fonu"),
    ("- Ak Portföy Para Piyasası Fonu - ALE", "ALE - Para Piyasası Fonu"),
    ("- Azimut Portföy Kısa Vadeli Serbest Fonu - KVS", "KVS - Kısa Vadeli Serbest Fonu"),
    ("Albaraka Portföy Yönetim A.Ş. Ostim Girişim Sermayesi Yatırım Fonu", "Ostim Girişim Sermayesi Yatırım Fonu"),
    ("Hedef Portföy Yönetim A.Ş. Kıymet Girişim Sermayesi Yatırım Fonu", "Kıymet Girişim Sermayesi Yatırım Fonu"),
    ("Re-Pie Portföy Yönetimi A.Ş. Arf Girişim Sermayesi Yatırım Fonu", "Arf Girişim Sermayesi Yatırım Fonu"),
    ("Rota Portföy Yönetimi A.Ş. Girişim Sermayesi Yatırım Fonu", "Girişim Sermayesi Yatırım Fonu"),
    ("Finansal Yatırımlar / Deniz Portföy Onüçüncü Serbest Fon -Döviz-Avro)",
     "Finansal Yatırımlar / Onüçüncü Serbest Fon -Döviz-Avro)"),
    ("Finansal Yatırımlar / Pandus Portföy Yönetim A.Ş. Beşinci Hisse Senedi Serbest Fon",
     "Finansal Yatırımlar / Beşinci Hisse Senedi Serbest Fon"),
    ("Finansal Yatırımlar / Tera Portföy TLY Yatırım Fonu", "Finansal Yatırımlar / TLY Yatırım Fonu"),
    ("Ziraat Portföy-Halkbank Kısa Vadeli Kira Sertifikası Katılım Fonu",
     "Halkbank Kısa Vadeli Kira Sertifikası Katılım Fonu"),
]


@pytest.mark.parametrize("basili,gosterilen", GERCEK)
def test_real_fund_rows_lose_the_managers_name(basili, gosterilen):
    assert fon_etiketi(basili) == gosterilen
    yonetici = basili.split(" / ")[-1].split("Portföy")[0].strip(" -")
    assert yonetici and yonetici not in fon_etiketi(basili)
    assert fon_etiketi(gosterilen) == gosterilen          # idempotent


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
