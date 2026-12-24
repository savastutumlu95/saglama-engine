"""24.12.2026, third reading: one item in two parts (TOASO), and the taken-back part of the same line (BYDNR, SAMAT)."""

from __future__ import annotations
from decimal import Decimal as D
from types import SimpleNamespace as N
from saglama_engine.engine.arindirma import _acik_satir
from saglama_engine.engine.tablo_kalemleri import _belirleyici

AD = "sonucu muhasebeleştirilen şarta bağlı yükümlülükler (*)"


def _blok(*satir):
    return {"dipnot_ref": "8", "rows": [{"label": a, "value": v, "category": "belirsiz"} for a, v in satir]}


def test_an_item_in_a_current_and_a_non_current_part_is_one_item():
    s = N(threshold_pct=D(33), value_pct=D("38"), lower_pct_effective=D("10"), status="beyana_bagli", okuma_tam=True, numerator=D(3800), denominator=D(10000))
    b = _belirleyici(s, [], {"diger_borclar": _blok(("birleşmesi " + AD, 200), (AD, 400), ("Diğer çeşitli borçlar", 100))}, [])
    assert b["tutar"] == 600 and b["satirsiz_pct"] == 32.0 and b["ad"].startswith("birleşmesi") and "cogu" not in b
    # two lines whose names only look alike stay two (no footnote sign)
    c = _belirleyici(s, [], {"diger_borclar": _blok(("Uzun vadeli ilişkili taraflara diğer borçlar", 400), ("ilişkili taraflara diğer borçlar", 200))}, [])
    assert c is None or c["tutar"] == 400


def test_the_taken_back_part_is_not_another_line():
    g = N(lower_pct_effective=D("0"), value_pct=D("5"), okuma_tam=True, status="beyana_bagli", numerator=D(500), denominator=D(10000), components={},
          dipnot={"captions": {"x": {"usable": True, "rows": [{"label": "Reeskont Gelirleri", "value": 260, "category": "belirsiz"}]}}})
    x = _acik_satir(g, [], [{"kural": "donem_ici_netlesme", "label": "Reeskont Gelirleri", "value": 240}])
    assert x["satirsiz_pct"] == 0.0 and "bu satırın üçüncü çeyrekte geri alınan bölümünden" in x["cumle"]
    y = _acik_satir(g, [], [{"kural": "donem_ici_netlesme", "label": "Başka bir satır", "value": 240}])
    assert "bu satırın" not in y["cumle"]
