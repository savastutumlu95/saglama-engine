"""An entry of the log corrected again for the same statement (release of 26.12.2026): the older one is history only when a later dated entry
announces the published figure and the older one's closing line carries the later day."""

from saglama_engine.engine.duzeltmeler import published_figure_mismatches as uyusmaz

ESKI = {"ticker": "ALTNY", "date": "2026-12-24", "status": "kapandi", "ozet": "2026/9A ölçümünde borç oranı düzeltildi.",
        "kapanis": "Kayıt bu yayında güncellendi. 26.12.2026: Borç oranı yeniden düzeltildi.", "yayimlanan": {"ekran": "borc", "donem": "2026/9A", "ust_sinir_pct": 41.23}}
YENI = {"ticker": "ALTNY", "date": "2026-12-26", "status": "kapandi", "ozet": "2026/9A ölçümünde borç oranı düzeltildi.", "kapanis": "Kayıt bu yayında güncellendi.",
        "yayimlanan": {"ekran": "borc", "donem": "2026/9A", "ust_sinir_pct": 22.03}}
SAYFA = {"ALTNY": {"period": "2026/9A", "ratios": {"borc": {"upper_pct": 22.03}}}}


def test_the_older_entry_is_history():
    assert uyusmaz([ESKI, YENI], SAYFA) == []


def test_without_the_later_entry_or_its_day_the_export_stops():
    assert len(uyusmaz([ESKI], SAYFA)) == 1
    assert len(uyusmaz([{**ESKI, "kapanis": "Kayıt bu yayında güncellendi."}, YENI], SAYFA)) == 1
    assert len(uyusmaz([{**ESKI, "status": "acik"}, YENI], SAYFA)) == 1


def test_a_later_entry_of_another_period_or_with_another_figure_does_not_help():
    assert len(uyusmaz([ESKI, {**YENI, "yayimlanan": {"ekran": "borc", "donem": "2026/6A", "ust_sinir_pct": 22.03}}], SAYFA)) >= 1
    assert uyusmaz([ESKI, {**YENI, "yayimlanan": {"ekran": "borc", "donem": "2026/9A", "ust_sinir_pct": 21.0}}], SAYFA)          # the later entry itself stops it
