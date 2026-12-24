"""The lines of a numerator no note row shows, and the line an open result hangs on (engine/tablo_kalemleri.py, 24.12.2026)."""

from __future__ import annotations
from decimal import Decimal
from types import SimpleNamespace
from saglama_engine.engine import tablo_kalemleri as T


def _olcum(**varlik):
    bos = dict(numerator=Decimal(0), denominator=Decimal(100), value_pct=Decimal(0), lower_pct_effective=Decimal(0), threshold_pct=Decimal(33),
               status="uygun", okuma_tam=True, components={}, dipnot={"captions": {}})
    return SimpleNamespace(screens={"gelir": SimpleNamespace(**bos), "borc": SimpleNamespace(**bos), "varlik": SimpleNamespace(**{**bos, **varlik})})


def _stmt(ek=(), **kalemler):
    return SimpleNamespace(captions={k: Decimal(v) for k, v in kalemler.items()}, ek_suphe=ek)


NAKIT = {"usable": True, "dipnot_ref": "5", "statement_value": 10.0, "proven_clean": 4.0, "rows": [{"label": "Kasa", "value": 4.0, "category": "uygun"}, {"label": "Vadeli  mevduat", "value": 6.0, "category": "belirsiz"}]}


def test_a_line_without_a_usable_note_is_named_with_its_page_and_the_rows_add_up():
    o = _olcum(numerator=Decimal(46), value_pct=Decimal(46), status="beyana_bagli", dipnot={"captions": {"nakit_ve_nakit_benzerleri": NAKIT}})
    r = T.tablo_kalemleri(o, _stmt(nakit_ve_nakit_benzerleri=10, ozkaynak_yontemi_yatirimlar=40), {"ozkaynak_yontemi_yatirimlar": {"value": 40, "page": 3}})["varlik"]
    assert r["kalemler"] == [{"kod": "ozkaynak_yontemi_yatirimlar", "tutar": 40.0, "sayfalar": [3], "sinif": "belirsiz", "neden": "ortaklik"}] and r["fark"] == 0
    # without the 40 the ratio is 6 %: that one line decides, the 6 of time deposits does not
    assert r["belirleyici"] == {"kod": "ozkaynak_yontemi_yatirimlar", "tutar": 40.0, "sayfalar": [3], "satirsiz_pct": 6.0}


def test_two_lines_that_could_each_decide_name_none_and_a_line_the_form_has_no_row_for_says_so():
    o = _olcum(numerator=Decimal(46), value_pct=Decimal(46), status="beyana_bagli")
    s = _stmt(finansal_yatirimlar=20, ozkaynak_yontemi_yatirimlar=26)
    assert T.tablo_kalemleri(o, s, {})["varlik"]["belirleyici"] is None
    ek = ({"ekran": "varlik", "kural": "imtiyaz_varligi", "label": "İmtiyaz sözleşmeleri", "value": 30, "sayfa": 3},)
    o = _olcum(numerator=Decimal(46), value_pct=Decimal(46), status="beyana_bagli", components={"ek_suphe": Decimal(30)})
    b = T.tablo_kalemleri(o, _stmt(ek=ek, finansal_yatirimlar=16), {})["varlik"]
    assert b["fark"] == 0 and b["belirleyici"] == {"formda_yok": True}          # either line alone would bring it under 33


def test_income_netted_inside_the_year_names_no_line():
    ek = ({"ekran": "varlik", "kural": "donem_ici_netlesme", "label": "x", "value": 6, "sayfa": 3},)
    o = _olcum(numerator=Decimal(46), value_pct=Decimal(46), status="beyana_bagli", components={"ek_suphe": Decimal(6)})
    assert T.tablo_kalemleri(o, _stmt(ek=ek, finansal_yatirimlar=40), {})["varlik"]["belirleyici"] is None


def test_note_rows_that_are_the_deducted_lease_are_shown_clean_and_nothing_else_moves():
    """TKNSA 30.09.2026: the lease is taken off through the balance sheet; its note is a table by maturity («Bir yıl içinde»)"""
    from saglama_engine.engine.dipnot import CaptionEvidence, RowEvidence, ScreenEvidence
    from saglama_engine.engine.screens import FaceLeases, _lease_rows_named

    def satir(ad, tutar, sinif="belirsiz"):
        return RowEvidence(label=ad, value=Decimal(tutar), category=sinif, rule_id=None, basis_clause=None, note="")

    def kalem(ad, *rows):
        return CaptionEvidence(caption=ad, dipnot_ref="6", pages=(22,), reconciles=True, usable=True, statement_value=sum(r.value for r in rows),
                               rows=rows, proven_impure=Decimal(0), proven_clean=Decimal(0), warnings=())
    ev = ScreenEvidence(kind="borc", captions={
        "uzun_vadeli_borclanmalar": kalem("uzun_vadeli_borclanmalar", satir("İki yıl ve üzeri", 1207991), satir("Eksi: geleceğe ait finansal giderler", -182312)),
        "kisa_vadeli_borclanmalar": kalem("kisa_vadeli_borclanmalar", satir("Banka kredileri", 700), satir("Diğer", 300))})
    face = FaceLeases(total=Decimal(1025679), sub_rows=Decimal(1025679), rows=({"code": "uv_borclanmalar", "value": Decimal(1025679), "page": 4, "kind": "alt_satir"},))
    y = _lease_rows_named(ev, face)
    assert [(r.category, r.basis_clause) for r in y.captions["uzun_vadeli_borclanmalar"].rows] == [("uygun", "6.2")] * 2
    assert y.captions["uzun_vadeli_borclanmalar"].proven_clean == Decimal(1025679) and y.captions["kisa_vadeli_borclanmalar"] == ev.captions["kisa_vadeli_borclanmalar"]
    # a lease that equals no row set stays unexplained rather than guessed
    baska = FaceLeases(total=Decimal(5), sub_rows=Decimal(5), rows=({"code": "uv_borclanmalar", "value": Decimal(5), "page": 4, "kind": "alt_satir"},))
    assert _lease_rows_named(ev, baska) == ev
