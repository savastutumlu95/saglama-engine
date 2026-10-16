"""A same-period KAFİF declaration above the measured upper bound (16.10.2026).

SASA 2026/6A: the engine measured borç 39,29 % as an upper bound and wrote
«gerçek oran bundan yüksek çıkmaz»; the company's own form on the same record
declares 41,35 %, all of the gap on line I.6 «Diğer Borçlar» (19.062.189 bin
TL against the statement's 41.179 + 8.226.653 = 8.267.832 bin TL). The claim
is replaced with a neutral sentence; nothing else of the measurement changes.

Synthetic statements and forms are [VARSAYIM] transports, never issuer facts.
The primary test reads the archived SASA statement (pinned by SHA-256) and the
form read by hand on 16.10.2026, and skips when either is absent.
"""

from copy import deepcopy
from decimal import Decimal
import pytest
from saglama_engine.engine import compute_olcum, load_all, parse_statement
from saglama_engine.engine.beyan_siniri import (
    STATEMENT_ONLY_BOUND,
    UPPER_BOUND_CLAIM,
    line_gaps,
    note_declaration_above_bound,
)
from saglama_engine.engine.statements import REQUIRED_CAPTIONS


@pytest.fixture(scope="module")
def tkbb():
    return load_all()["tkbb_current"]


def _statement(**captions):
    data = {
        "ticker": "SYNTHETIC", "name": "[VARSAYIM] synthetic test fixture",
        "period_end": "2026-06-30", "unit": "bin TL", "consolidated": True,
        "captions": {key: 0 for key in REQUIRED_CAPTIONS},
    }
    data["captions"].update(hasilat=100000, toplam_varliklar=1000000, kisa_vadeli_borclanmalar=300000,
                            uzun_vadeli_borclanmalar=50000, diger_borclar=40000,
                            nakit_ve_nakit_benzerleri=20000)
    data["captions"].update(captions)
    return parse_statement(data)


def _form(**overrides):
    form = {
        "ticker": "SYNTHETIC", "period": "2026/6A", "konsolide": "Konsolide", "unit": "1.000 TL",
        "gelir_pct": 0.0, "varlik_pct": 2.0, "borc_pct": 41.0,
        "tables": {
            "F": {"rows": [{"label": "1) Nakit ve Nakit Benzerleri", "value": "20.000"},
                           {"label": "2) Finansal Yatırımlar (Dönen ve Duran Varlıklarda Sınıflandırılanların Toplamı)",
                            "value": "0"},
                           {"label": "3) Türev Araçlar (Dönen ve  Duran Varlıklarda …)", "value": "0"},
                           {"label": "4) Finans Sektörü Faaliyetlerinden Alacaklar (…)", "value": "0"},
                           {"label": "5) Özkaynak Yöntemiyle Değerlenen Yatırımlar", "value": "0"},
                           {"label": "6) İştirakler, İş Ortaklıkları ve Bağlı Ortaklıklardaki Yatırımlar",
                            "value": "0"}]},
            "I": {"rows": [{"label": "1) Kısa Vadeli Borçlanmalar", "value": "250.000"},
                           {"label": "2) Uzun Vadeli Borçlanmaların Kısa Vadeli Kısımları", "value": "50.000"},
                           {"label": "3) Uzun Vadeli Borçlanmalar", "value": "50.000"},
                           {"label": "4) Türev Araçlar   (Kısa ve Uzun Vadeli …)", "value": "0"},
                           {"label": "5) Finans Sektörü Faaliyetlerinden Borçlar (…)", "value": "0"},
                           {"label": "6) Diğer Borçlar  (Kısa ve Uzun Vadeli …)", "value": "60.000"},
                           # a yes/no question the form prints in the same table
                           {"label": "5) Şirketin kendisinin … faaliyeti bulunuyor mu?", "value": "HAYIR"}]},
        },
    }
    form.update(overrides)
    return form


def _contract_without_notes(olcum):
    contract = deepcopy(olcum.to_contract_olcum())
    for ratio in contract["ratios"].values():
        ratio.pop("numerator_note")
    return contract


def test_a_declaration_above_the_bound_replaces_the_claim(tkbb):
    stmt = _statement()
    olcum = compute_olcum(stmt, tkbb)
    borc = olcum.screens["borc"]
    assert borc.value_pct == Decimal("39.00") and UPPER_BOUND_CLAIM in borc.numerator_note
    form = _form()
    gaps = line_gaps(stmt, form)
    # borrowings 250.000 + 50.000 + 50.000 equal the statement's 300.000 + 50.000:
    # the split between I.1 and I.2 is the form's own; only I.6 counts more
    assert gaps == {"borc": [("Diğer Borçlar", Decimal(60000), Decimal(40000), "bin TL")]}
    noted = note_declaration_above_bound(olcum, form, gaps)
    note = noted.screens["borc"].numerator_note
    assert UPPER_BOUND_CLAIM not in note
    assert (f"{STATEMENT_ONLY_BOUND} Şirketin aynı döneme ait KAFİF beyanındaki oran (yüzde 41,00) bu sınırın "
            "üstündedir. Beyandaki Diğer Borçlar satırı 60.000 bin TL; mali tabloda bu kalem 40.000 bin TL.") in note
    assert "—" not in note
    # nothing else of the measurement moves
    assert _contract_without_notes(noted) == _contract_without_notes(olcum)
    assert noted.screens["varlik"] == olcum.screens["varlik"]


@pytest.mark.parametrize("change", [
    {"borc_pct": 39.0},                       # equal to the bound: no contradiction
    {"borc_pct": 12.0},                       # below the bound, as an upper bound allows
    {"period": "2025/Yıllık"},                # another period
    {"borc_pct": None},
])
def test_no_contradiction_leaves_the_measurement_as_computed(tkbb, change):
    stmt = _statement()
    olcum = compute_olcum(stmt, tkbb)
    form = _form(**change)
    assert note_declaration_above_bound(olcum, form, line_gaps(stmt, form)) == olcum
    assert note_declaration_above_bound(olcum, None, {}) == olcum


@pytest.mark.parametrize("change", [{"konsolide": "Konsolide Olmayan"}, {"unit": "Bin ABD Doları"}])
def test_lines_are_compared_only_on_one_basis_and_one_unit(tkbb, change):
    stmt = _statement()
    olcum = compute_olcum(stmt, tkbb)
    form = _form(**change)
    assert line_gaps(stmt, form) == {}
    note = note_declaration_above_bound(olcum, form, line_gaps(stmt, form)).screens["borc"].numerator_note
    assert "bu sınırın üstündedir." in note and "Beyandaki" not in note


def test_a_form_line_read_twice_names_no_line(tkbb):
    stmt = _statement()
    form = _form()
    form["tables"]["I"]["rows"].append({"label": "6) Diğer Borçlar", "value": "1.000"})
    assert line_gaps(stmt, form) == {}


def test_lines_in_another_unit_are_compared_in_lira(tkbb):
    stmt = _statement()
    form = _form(unit="TL")
    form["tables"]["I"]["rows"][5]["value"] = "60.000.000"     # TL, against 40.000 bin TL
    assert line_gaps(stmt, form)["borc"] == [("Diğer Borçlar", Decimal(60000000), Decimal(40000000), "TL")]


def test_the_varlik_screen_gets_the_same_treatment(tkbb):
    stmt = _statement(ozkaynak_yontemi_yatirimlar=30000)
    olcum = compute_olcum(stmt, tkbb)
    form = _form(varlik_pct=9.0, borc_pct=10.0)
    form["tables"]["F"]["rows"][4]["value"] = "70.000"
    gaps = line_gaps(stmt, form)
    assert gaps["varlik"] == [("Özkaynak Yöntemiyle Değerlenen Yatırımlar", Decimal(70000), Decimal(30000), "bin TL")]
    noted = note_declaration_above_bound(olcum, form, gaps)
    assert "Beyandaki Özkaynak Yöntemiyle Değerlenen Yatırımlar satırı 70.000 bin TL; mali tabloda bu kalem " \
           "30.000 bin TL." in noted.screens["varlik"].numerator_note
    assert noted.screens["borc"] == olcum.screens["borc"]


def test_a_line_the_statement_shows_as_zero_is_not_named(tkbb):
    # BUCIM 30.06.2026 p4 prints «Özkaynak Yöntemi ile Değerlenen Yatırımlar
    # 1.150.506.796»; a caption the parser did not read is 0 to the engine, so
    # «mali tabloda bu kalem 0 TL» could be false: only the ratio is named
    stmt = _statement()
    olcum = compute_olcum(stmt, tkbb)
    form = _form(varlik_pct=9.0, borc_pct=10.0)
    form["tables"]["F"]["rows"][4]["value"] = "70.000"
    assert "varlik" not in line_gaps(stmt, form)
    note = note_declaration_above_bound(olcum, form, line_gaps(stmt, form)).screens["varlik"].numerator_note
    assert "beyanındaki oran (yüzde 9,00) bu sınırın üstündedir." in note and "Beyandaki" not in note
