"""OTKAR fixture anchors — the engine MUST reproduce every hand-computed number.

The fixtures in ``saglama/rulesets/fixtures/`` are the engine's acceptance tests
(rulesets/README.md motor sözleşmesi): same inputs → SAME intermediate totals
and SAME percentages (2 decimals, half-up). Expected values are READ FROM the
fixture YAMLs — nothing is retyped here, so the anchor stays the anchor.

The engine input is the committed exemplar ``tests/data/OTKAR_2024-06-30.json``
(transcribed from the same fixture); a dedicated test cross-checks the exemplar's
captions against the fixture's line_items so a transcription typo cannot hide.
"""

from __future__ import annotations
from decimal import Decimal
from pathlib import Path
import pytest
import yaml
from saglama_engine.engine import MarketCap, compute_olcum, load_all, load_statement
from saglama_engine.engine.arindirma import arindirma_block

PIPELINE_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = PIPELINE_ROOT / "rulesets" / "fixtures"
EXEMPLAR = PIPELINE_ROOT / "tests" / "data" / "OTKAR_2024-06-30.json"


@pytest.fixture(scope="module")
def rulesets():
    return load_all()


@pytest.fixture(scope="module")
def stmt():
    return load_statement(EXEMPLAR)


@pytest.fixture(scope="module")
def fx_tkbb():
    return yaml.safe_load((FIXTURES / "otkar_2024h1_tkbb_current.yaml").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def fx_bmd():
    return yaml.safe_load((FIXTURES / "otkar_2024h1_bmd_legacy.yaml").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def fx_aaoifi():
    return yaml.safe_load((FIXTURES / "otkar_2024h1_aaoifi_ss21.yaml").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def mcap(fx_bmd):
    mv = fx_bmd["market_value"]
    return MarketCap(
        value=Decimal(mv["piyasa_degeri_bin_tl"]),
        unit="bin TL",
        basis_note=f"{mv['close_price_tl']} TL ({mv['price_txn_date']}) × {mv['shares']['count']} pay",
        source={"sha256": mv["price_source"]["sha256"], "url": mv["price_source"]["url"]},
    )


def _pct(s: str) -> Decimal:
    """'%4,37' -> Decimal('4.37')"""
    return Decimal(s.replace("%", "").replace(",", "."))


# --------------------------------------------------------------------------- #
# exemplar ↔ fixture consistency (no silent transcription drift)
# --------------------------------------------------------------------------- #
def test_exemplar_captions_match_fixture_line_items(stmt, fx_tkbb):
    li = fx_tkbb["line_items"]
    bil, gt = li["bilanço"], li["gelir_tablosu_1H2024"]
    expected = {
        "hasilat": gt["hasilat"]["value"],
        "esas_faaliyet_diger_gelirler": gt["esas_faaliyet_diger_gelirler"]["value"],
        "finansman_gelirleri": gt["finansman_gelirleri"]["value"],
        "yatirim_faaliyet_gelirleri": gt["yatirim_faaliyet_gelirleri"]["value"],
        "ozkaynak_yontemi_kar_zarar": gt["ozkaynak_yontemi_kar_zarar_payi"]["value"],
        "nakit_ve_nakit_benzerleri": bil["nakit_ve_nakit_benzerleri"]["value"],
        "finansal_yatirimlar": bil["finansal_yatirimlar_duran"]["value"],
        "ozkaynak_yontemi_yatirimlar": bil["ozkaynak_yontemi_yatirimlar"]["value"],
        "toplam_varliklar": bil["toplam_varliklar"]["value"],
        "kisa_vadeli_borclanmalar": bil["kisa_vadeli_borclanmalar"]["value"],
        "uv_borclanmalarin_kv_kisimlari": bil["uv_borclanmalarin_kv_kisimlari"]["value"],
        "uzun_vadeli_borclanmalar": bil["uzun_vadeli_borclanmalar"]["value"],
        "turev_araclar_yukumluluk": bil["turev_araclar_yukumluluk"]["value"],
        "diger_borclar": bil["diger_borclar_kv"]["value"],
    }
    for key, val in expected.items():
        assert stmt.caption(key) == Decimal(val), key
    # statement source must be the SAME archived document (sha-pinned)
    assert stmt.sources[0]["sha256"] == fx_tkbb["statement"]["source"]["sha256"]


def test_exemplar_breakdowns_match_fixture_dipnots(stmt, fx_tkbb):
    li = fx_tkbb["line_items"]
    d4, d6 = li["dipnot_4_nakit"], li["dipnot_6_borclanma_detayi"]
    bd = stmt.breakdowns
    assert bd.vadeli_mevduat == Decimal(d4["vadeli_mevduat"]["value"])
    assert bd.vadesiz_mevduat == Decimal(d4["vadesiz_mevduat"]["value"])
    assert bd.faiz_gelir_tahakkuku == Decimal(d4["faiz_gelir_tahakkuku"]["value"])
    assert bd.banka_kredileri == Decimal(d6["banka_kredileri_toplam"]["value"])
    assert bd.tahvil_ihraclari == Decimal(d6["ihraç_edilmis_tahviller"]["value"])
    assert bd.kiralama_borclari == Decimal(d6["kiralama_borclari_toplam"]["value"])


# --------------------------------------------------------------------------- #
# TKBB current — every intermediate number
# --------------------------------------------------------------------------- #
def test_tkbb_gelir_screen_exact(stmt, rulesets, fx_tkbb):
    fx = fx_tkbb["computation"]["gelir_ekrani"]
    s = compute_olcum(stmt, rulesets["tkbb_current"]).screens["gelir"]
    assert s.components["C_toplam"] == Decimal(fx["C_supheli_kalemler"]["toplam"])
    assert s.components["D_toplam"] == Decimal(fx["D_ispatli_uygun"]["toplam"])
    assert s.components["B_toplam"] == Decimal(fx["B_faaliyet_mahzurlu"])
    assert s.numerator == Decimal(fx["pay"])
    assert s.denominator == Decimal(fx["E_toplam_gelir"])
    assert s.ratio == Decimal(str(fx["oran"]))
    assert s.value_pct == _pct(fx["oran_pct"])
    assert s.threshold_pct == _pct(fx["esik"])
    assert s.status == "uygun"          # %87,4 of the eşik — below the %90 band
    assert s.band_state == "uygun"


def test_tkbb_varlik_screen_exact(stmt, rulesets, fx_tkbb):
    fx = fx_tkbb["computation"]["varlik_ekrani"]
    s = compute_olcum(stmt, rulesets["tkbb_current"]).screens["varlik"]
    assert s.components["F_toplam"] == Decimal(fx["F_supheli"]["toplam"])
    assert s.components["G_toplam"] == Decimal(fx["G_ispatli_uygun"]["toplam"])
    assert s.numerator == Decimal(fx["pay"])
    assert s.denominator == Decimal(fx["H_toplam_varliklar"])
    assert s.ratio == Decimal(str(fx["oran"]))
    assert s.value_pct == _pct(fx["oran_pct"])
    assert s.status == "uygun"


def test_tkbb_borc_screen_exact(stmt, rulesets, fx_tkbb):
    fx = fx_tkbb["computation"]["borc_ekrani"]
    s = compute_olcum(stmt, rulesets["tkbb_current"]).screens["borc"]
    assert s.components["I_toplam"] == Decimal(fx["I_supheli"]["toplam"])
    assert s.components["J_toplam"] == Decimal(fx["J_ispatli_uygun"]["toplam"])
    assert s.numerator == Decimal(fx["pay"])
    assert s.denominator == Decimal(fx["H_toplam_varliklar"])
    assert s.ratio == Decimal(str(fx["oran"]))
    assert s.value_pct == _pct(fx["oran_pct"])
    assert s.grace_limit_pct == Decimal("36.30")   # fixture band_esigi "%36,30"
    # aşım bandın da üstünde → bekleme süresi işlemez, derhal
    assert s.status == "degil"
    assert s.band_state == "asim_bant_ustu"


def test_tkbb_verdict_matches_fixture(stmt, rulesets, fx_tkbb):
    o = compute_olcum(stmt, rulesets["tkbb_current"])
    assert o.status == "degil"                       # "Ölçütlere uygun değil"
    assert o.failing_screens == (fx_tkbb["verdict"]["failing_screen"],)
    assert o.bounded is True
    assert o.period_label == "2024/6A"               # badge "TKBB · 2024/6A"
    assert o.method_version == "tkbb_current@2025-08.v1"


def test_tkbb_gelir_pay_cross_check(stmt, rulesets):
    """Fixture pay_saglamasi: faiz 503.634 + türev 104.364 + açıklamasız 60.839
    + açıklamasız yatırım 821 = 669.658 — the çapraz sağlama identity."""
    s = compute_olcum(stmt, rulesets["tkbb_current"]).screens["gelir"]
    assert s.numerator == Decimal(503634 + 104364 + 60839 + 821)


def test_tkbb_varlik_pay_cross_check(stmt, rulesets):
    """vadeli mevduat 2.004.884 + faiz tahakkuku 6.854 + fin.yatırım 63.655
    + Al Jasoor 71.178 = 2.146.571 ✓"""
    s = compute_olcum(stmt, rulesets["tkbb_current"]).screens["varlik"]
    assert s.numerator == Decimal(2004884 + 6854 + 63655 + 71178)


# --------------------------------------------------------------------------- #
# BMD legacy — payda piyasa değeri; the regime flip exhibit
# --------------------------------------------------------------------------- #
def test_bmd_all_three_screens_exact(stmt, rulesets, mcap, fx_bmd):
    o = compute_olcum(stmt, rulesets["bmd_legacy"], market_cap=mcap)
    fa = fx_bmd["computation"]["ekran_A_faizli_krediler"]
    fb = fx_bmd["computation"]["ekran_B_faiz_getirili_nakit_menkul"]
    fc = fx_bmd["computation"]["ekran_C_mahzurlu_gelir"]

    borc = o.screens["borc"]
    assert borc.numerator == Decimal(fa["pay"]["toplam"])
    assert borc.denominator == Decimal(fa["payda_piyasa_degeri"])
    assert borc.ratio == Decimal(str(fa["oran"]))
    assert borc.value_pct == _pct(fa["oran_pct"])
    assert borc.status == "uygun"

    varlik = o.screens["varlik"]
    assert varlik.numerator == Decimal(fb["pay"]["toplam"])
    assert varlik.ratio == Decimal(str(fb["oran"]))
    assert varlik.value_pct == _pct(fb["oran_pct"])
    assert varlik.status == "uygun"

    gelir = o.screens["gelir"]
    assert gelir.numerator == Decimal(fc["pay"])
    assert gelir.denominator == Decimal(fc["payda_toplam_gelir"])
    assert gelir.value_pct == _pct(fc["oran_pct"])
    assert gelir.status == "uygun"

    assert o.status == "uygun"          # finansal ekranlar: ÜÇÜ DE GEÇER
    assert o.method_version == "bmd_legacy@2014-07.v1"


def test_regime_flip_same_debt_different_denominator(stmt, rulesets, mcap):
    """The product's S3 exhibit: same company, same statement — TKBB borç %52,75
    (payda toplam varlıklar) FAILS, BMD %24,86 (payda piyasa değeri) PASSES."""
    tkbb = compute_olcum(stmt, rulesets["tkbb_current"]).screens["borc"]
    bmd = compute_olcum(stmt, rulesets["bmd_legacy"], market_cap=mcap).screens["borc"]
    assert tkbb.status == "degil" and bmd.status == "uygun"
    assert tkbb.denominator_kind == "total_assets"
    assert bmd.denominator_kind == "market_cap"


# --------------------------------------------------------------------------- #
# AAOIFI SS-21 — mcap denominators + purification %4,37
# --------------------------------------------------------------------------- #
def test_aaoifi_screens_exact(stmt, rulesets, mcap, fx_aaoifi):
    o = compute_olcum(stmt, rulesets["aaoifi_ss21"], market_cap=mcap)
    c = fx_aaoifi["computation"]
    assert o.screens["borc"].value_pct == _pct(c["screen_3_4_2_interest_debt"]["oran_pct"])
    assert o.screens["borc"].numerator == Decimal(c["screen_3_4_2_interest_debt"]["pay"]["toplam"])
    assert o.screens["varlik"].value_pct == _pct(c["screen_3_4_3_interest_deposits"]["oran_pct"])
    assert o.screens["varlik"].numerator == Decimal(c["screen_3_4_3_interest_deposits"]["pay"]["toplam"])
    assert o.screens["gelir"].value_pct == _pct(c["screen_3_4_4_impure_income"]["oran_pct"])
    assert o.status == "uygun"
    assert o.method_version == "aaoifi_ss21@2004-05.v1"


def test_aaoifi_purification_ratio(stmt, rulesets, mcap, fx_aaoifi):
    o = compute_olcum(stmt, rulesets["aaoifi_ss21"], market_cap=mcap)
    block = arindirma_block(o)
    assert Decimal(str(block["oran_pct"])) == _pct("%4,37")
    assert Decimal(str(fx_aaoifi["purification"]["ratio"])) == o.screens["gelir"].ratio
    assert block["method"] == "temettu"
