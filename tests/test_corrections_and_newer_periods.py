"""Release integration of 04.11.2026 : the document pin and the
newer-period rule of the correction log.

H1: for some records of the 2026/9A round,
``ir.parse._choose_pdf`` picked an older file of the archive than the PDF the blind
readers verified. ``data/curated/belge_sabitleme.json`` pins every verified record
to its document by sha256 (ir/sabitleme.py).

4b (duzeltme-yayin §8): a 04.11.2026 correction entry announces a 2026/6A figure;
when the verified 9A refresh moves the record to 2026/9A the entry stays in the log
as history, provided its text names the period it corrects.
"""

from __future__ import annotations
import pytest
from saglama_engine.engine.duzeltmeler import (
    donem_sonu,
    names_its_period,
    published_figure_mismatches,
)


def _entry(ozet: str, kapanis: str = "", donem: str = "2026/6A", ust: float = 24.80) -> dict:
    return {"ticker": "ZZDZ", "date": "2026-11-04", "ozet": ozet, "kapanis": kapanis,
            "yayimlanan": {"ekran": "borc", "donem": donem, "ust_sinir_pct": ust}}


def _olcum(period: str, upper: float) -> dict:
    return {"period": period, "ratios": {"borc": {"lower_pct": 0.18, "upper_pct": upper}}}


@pytest.mark.parametrize("label, end", [
    ("2026/6A", (2026, 6)), ("2026/9A", (2026, 9)), ("2026/3A", (2026, 3)),
    ("2025/Yıllık", (2025, 12)), ("2026/09", (2026, 9)), ("2026/04", (2026, 4)),
    ("2026/13", None), ("2026/6", None), ("6A", None), ("", None), (None, None),
])
def test_period_label_end(label, end):
    assert donem_sonu(label) == end


def test_the_same_period_must_show_the_announced_figure():
    e = _entry("2026/6A borç oranı düzeltildi.")
    assert published_figure_mismatches([e], {"ZZDZ": _olcum("2026/6A", 24.80)}) == []
    assert len(published_figure_mismatches([e], {"ZZDZ": _olcum("2026/6A", 30.74)})) == 1


def test_a_newer_verified_period_keeps_the_entry_as_history_when_its_text_names_its_period():
    e = _entry("Borç payında sukuk borçlanmaları düşülmemişti.",
               "2026/6A ölçümü bu notla düzeltildi; kayıt aynı yayında 2026/9A dönemine geçti.")
    assert names_its_period(e, "2026/6A")
    assert published_figure_mismatches([e], {"ZZDZ": _olcum("2026/9A", 25.34)}) == []
    # the entry itself is untouched: it stays in the log with its announced figure
    assert e["yayimlanan"] == {"ekran": "borc", "donem": "2026/6A", "ust_sinir_pct": 24.80}


def test_a_newer_period_with_a_text_that_does_not_name_its_period_still_stops_the_export():
    e = _entry("Borç payında sukuk borçlanmaları düşülmemişti.",
               "Düzeltilmiş ölçüm bu notla aynı yayında yayımlandı.")
    out = published_figure_mismatches([e], {"ZZDZ": _olcum("2026/9A", 25.34)})
    assert len(out) == 1 and "for 2026/6A" in out[0] and "for 2026/9A" in out[0]


def test_an_older_period_or_an_unreadable_label_still_stops_the_export():
    e = _entry("2026/6A borç oranı düzeltildi.")
    assert len(published_figure_mismatches([e], {"ZZDZ": _olcum("2026/3A", 24.80)})) == 1
    assert len(published_figure_mismatches([e], {"ZZDZ": _olcum("2026 dokuz ay", 24.80)})) == 1
    assert len(published_figure_mismatches([e], {})) == 1


def test_an_annual_correction_is_history_for_a_later_nine_month_record():
    # RODRG: the 17.10.2026 note announces borç 24,77 for 2025/Yıllık
    e = _entry("2025/Yıllık borç oranı düzeltildi.", donem="2025/Yıllık", ust=24.77)
    assert published_figure_mismatches([e], {"ZZDZ": _olcum("2026/9A", 28.56)}) == []
