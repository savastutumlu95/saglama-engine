"""Dönem çağrısı: calendar, per-member call, freeze and grading (offline)."""

from __future__ import annotations
import json
from datetime import date
from pathlib import Path
from saglama_engine.engine import load_all
from saglama_engine.engine.cagri import (
    build_cagri, build_or_load, business_days_before, call_for, expected_statement_period, grade,
    period_calendar,
)
from saglama_engine.engine.export import _beyan_degerlendirme


def _tkbb():
    return load_all()["tkbb_current"]


def _beyan(gelir=1.0, varlik=1.0, borc=1.0, period="2026/6A"):
    b = {"gelir_pct": gelir, "varlik_pct": varlik, "borc_pct": borc, "period": period,
         "source_url": "https://www.kap.org.tr/tr/kfif/x", "fetched_at": "2026-09-16T09:00:00Z"}
    b["degerlendirme"] = _beyan_degerlendirme(b, _tkbb())
    return b


def _olcum(status="uygun", period="2026/6A", gelir=(0.0, 1.0), varlik=(0.0, 1.0), borc=(0.0, 1.0)):
    def r(lo, hi, thr, st):
        return {"lower_pct": lo, "upper_pct": hi, "value_pct": hi, "threshold_pct": thr, "status": st}
    thr = {"gelir": 5.0, "varlik": 33.0, "borc": 33.0}
    ratios = {}
    for k, (lo, hi) in (("gelir", gelir), ("varlik", varlik), ("borc", borc)):
        st = "degil" if lo > thr[k] else ("beyana_bagli" if hi > thr[k] else "uygun")
        ratios[k] = r(lo, hi, thr[k], st)
    return {"status": status, "period": period, "certainty": "kesin", "ratios": ratios}


def _row(ticker, member=True, olcum=None, beyan=None, name=None):
    return {"ticker": ticker, "name": name or ticker, "official": {"in_katilim_tum": member},
            "olcum": olcum, "beyan": beyan}


KW = dict(dayanak_donemi="2026/6A", as_of=date(2026, 9, 16), beyan_son_gunu=date(2026, 9, 24))


# --------------------------------------------------------------------------- #
# calendar
# --------------------------------------------------------------------------- #
def test_october_2026_calendar_matches_the_rule_set_table():
    cal = period_calendar("2026-10-01")
    assert cal["ad"] == "Ekim 2026 – Nisan 2027"
    assert cal["beyan_son_gunu"] == "2026-09-24"   # fifth trading day before Thursday 1 October
    assert cal["ilan_beklenen"] == "2026-09-29"    # at least two business days before
    assert expected_statement_period("2026-10-01") == "2026/6A"
    assert expected_statement_period("2027-05-01") == "2026/Yıllık"
    assert business_days_before(date(2026, 10, 5), 0) == date(2026, 10, 5)
    assert business_days_before(date(2026, 10, 4), 0) == date(2026, 10, 2)  # Sunday -> Friday


# --------------------------------------------------------------------------- #
# per-member calls
# --------------------------------------------------------------------------- #
def test_declaration_within_thresholds_stays():
    c = call_for(_row("A", beyan=_beyan()), **KW)
    assert c["cagri"] == "kalir" and c["beyan_guncel"] and not c["celiski"]
    assert "eşik içinde" in c["gerekce"]


def test_declaration_in_the_band_waits_a_period_and_names_the_uncertainty():
    c = call_for(_row("B", beyan=_beyan(borc=34.9)), **KW)
    assert c["cagri"] == "bant_ici" and c["ekran"] == "borc"
    assert "%34,90" in c["gerekce"] and "%36,30" in c["gerekce"] and "önceki beyan bu kayıtta okunmadı" in c["gerekce"]


def test_declaration_above_the_band_is_expected_to_leave():
    c = call_for(_row("C", beyan=_beyan(gelir=6.38)), **KW)
    assert c["cagri"] == "cikmasi_beklenir" and c["ekran"] == "gelir"
    assert "%6,38" in c["gerekce"] and "%5,50" in c["gerekce"] and "Standart 3.5" in c["gerekce"]


def test_worst_screen_is_the_one_furthest_over_its_threshold():
    c = call_for(_row("D", beyan=_beyan(gelir=7.0, borc=40.0)), **KW)
    assert c["cagri"] == "cikmasi_beklenir" and c["ekran"] == "gelir"   # 7/5 = 1.4 > 40/33


def test_missing_or_stale_declaration_is_pending_before_the_cutoff_and_removal_after():
    before = call_for(_row("E", beyan=_beyan(period="2025/Yıllık")), **KW)
    assert before["cagri"] == "beyan_bekleniyor" and "24.09.2026" in before["gerekce"] and "2025/Yıllık" in before["gerekce"]
    none = call_for(_row("F"), **KW)
    assert none["cagri"] == "beyan_bekleniyor" and "Okunan son beyan" not in none["gerekce"]
    after = call_for(_row("E", beyan=_beyan(period="2025/Yıllık")), dayanak_donemi="2026/6A",
                     as_of=date(2026, 9, 25), beyan_son_gunu=date(2026, 9, 24))
    assert after["cagri"] == "cikmasi_beklenir" and "6.8.b" in after["gerekce"]


def test_fiscal_year_company_uses_its_latest_declaration():
    o = _olcum(period="2026/06")
    c = call_for(_row("ARENA", olcum=o, beyan=_beyan(borc=33.49, period="2025/Yıllık")), **KW)
    assert c["cagri"] == "bant_ici" and c["beyan_guncel"] and "Mali yılı takvim yılından farklı" in c["gerekce"]


def test_note_evidence_contradicting_the_declaration_is_flagged_but_follows_the_form():
    o = _olcum(status="degil", gelir=(18.36, 27.48))
    c = call_for(_row("AHSGY", olcum=o, beyan=_beyan(gelir=0.0)), **KW)
    assert c["cagri"] == "kalir" and c["celiski"] is True
    assert "%18,36" in c["celiski_notu"] and "%0,00" in c["celiski_notu"] and "6.8.c" in c["celiski_notu"]
    assert "çelişiyor" in c["gerekce"]


def test_no_contradiction_when_the_declaration_admits_the_breach():
    o = _olcum(status="degil", gelir=(5.97, 6.68))
    c = call_for(_row("AYEN", olcum=o, beyan=_beyan(gelir=6.38)), **KW)
    assert c["cagri"] == "cikmasi_beklenir" and c["celiski"] is False


# --------------------------------------------------------------------------- #
# block, freeze, grading
# --------------------------------------------------------------------------- #
def _companies():
    return [
        _row("A", beyan=_beyan()),
        _row("B", beyan=_beyan(borc=34.9)),
        _row("C", beyan=_beyan(gelir=6.38)),
        _row("E", beyan=_beyan(period="2025/Yıllık")),
        _row("NM", member=False, beyan=_beyan(gelir=9.0)),
    ]


def test_block_counts_members_only_and_sorts_by_call_then_ticker():
    block = build_cagri(_companies(), _tkbb(), as_of=date(2026, 9, 16), donem={"current": "Mayıs – Eylül 2026", "next_change": "2026-10-01"})
    assert block["ozet"] == {"uye": 4, "kalir": 1, "bant_ici": 1, "cikmasi_beklenir": 1, "beyan_bekleniyor": 1, "celiski": 0, "beyan_guncel": 3}
    assert [r["ticker"] for r in block["uyeler"]] == ["A", "B", "C", "E"]
    assert block["kural"]["esik"] == {"gelir": 5.0, "varlik": 33.0, "borc": 33.0}
    assert block["kural"]["bant"] == {"gelir": 5.5, "varlik": 36.3, "borc": 36.3}
    assert block["dayanak_donemi"] == "2026/6A" and block["sonuc"] is None and block["dondurulmus"] is False
    assert "—" not in json.dumps(block, ensure_ascii=False)


def test_freeze_after_cutoff_and_grade_the_previous_call_against_the_announced_list(tmp_path: Path):
    donem = {"current": "Mayıs – Eylül 2026", "next_change": "2026-10-01"}
    live = build_or_load(_companies(), _tkbb(), as_of=date(2026, 9, 16), donem=donem, curated_dir=tmp_path)
    assert live["guncel"]["dondurulmus"] is False and live["onceki"] is None
    assert not (tmp_path / "cagri" / "2026-10.json").exists()
    frozen = build_or_load(_companies(), _tkbb(), as_of=date(2026, 9, 25), donem=donem, curated_dir=tmp_path)
    assert frozen["guncel"]["dondurulmus"] is True and (tmp_path / "cagri" / "2026-10.json").is_file()
    assert [r["cagri"] for r in frozen["guncel"]["uyeler"]] == ["kalir", "bant_ici", "cikmasi_beklenir", "cikmasi_beklenir"]
    # a later run with different inputs still serves the frozen rows
    later = build_or_load(_companies()[:1], _tkbb(), as_of=date(2026, 9, 30), donem=donem, curated_dir=tmp_path)
    assert len(later["guncel"]["uyeler"]) == 4 and later["guncel"]["sonuc"] is None
    # October: the running period is Ekim – Nisan, the frozen October call becomes «onceki» and is graded
    october = {"current": "Ekim – Nisan 2026", "next_change": "2027-05-01"}
    graded = build_or_load(_companies(), _tkbb(), as_of=date(2026, 10, 1), donem=october, curated_dir=tmp_path,
                           official_as_of="2026-10-01", current_members={"A", "B", "E"})
    assert graded["guncel"]["dayanak_donemi"] == "2026/Yıllık" and graded["guncel"]["dondurulmus"] is False
    s = graded["onceki"]["sonuc"]
    assert s["ilan"] == "2026-10-01" and (s["dogru"], s["yanlis"], s["belirsiz"]) == (3, 1, 0)
    assert {r["ticker"]: r["sonuc"] for r in s["satirlar"]} == {"A": "dogru", "B": "dogru", "C": "dogru", "E": "yanlis"}
    # an official list still dated in the old period does not grade
    early = build_or_load(_companies(), _tkbb(), as_of=date(2026, 10, 1), donem=october, curated_dir=tmp_path,
                          official_as_of="2026-07-20", current_members={"A"})
    assert early["onceki"] is not None and early["onceki"]["sonuc"] is None


def test_grade_leaves_pending_declarations_ungraded():
    block = {"uyeler": [{"ticker": "E", "cagri": "beyan_bekleniyor"}, {"ticker": "A", "cagri": "kalir"}]}
    s = grade(block, {"A"}, "2026-10-01")
    assert (s["dogru"], s["yanlis"], s["belirsiz"]) == (1, 0, 1)


# --------------------------------------------------------------------------- #
# members the official list admits without a KAFİF form (24.09.2026)
# --------------------------------------------------------------------------- #
FORMSUZ = {"ticker": "ALBRK", "tur": "Katılım bankası", "kafif_durumu": "bos",
           "kafif_url": "https://www.kap.org.tr/tr/kfif/4028e4a240f2ef4c014106a1c5ef016d",
           "resmi_liste_tarihi": "2026-07-20", "retrieved_at": "2026-09-24T04:01:24Z"}


def test_form_exempt_institution_stays_before_and_after_the_cutoff():
    before = call_for(_row("ALBRK"), formsuz=FORMSUZ, **KW)
    after = call_for(_row("ALBRK"), formsuz=FORMSUZ, dayanak_donemi="2026/6A",
                     as_of=date(2026, 9, 25), beyan_son_gunu=date(2026, 9, 24))
    for c in (before, after):
        assert c["cagri"] == "kalir" and c["beyan_guncel"] is False and c["celiski"] is False
        assert "Katılım bankası." in c["gerekce"] and "KAFİF sekmesi boş" in c["gerekce"]
        assert "20.07.2026" in c["gerekce"] and "6.8.b" in c["gerekce"] and "—" not in c["gerekce"]
    # without the curated row the same member is still pending, then removed (6.8.b)
    plain = call_for(_row("ALBRK"), dayanak_donemi="2026/6A", as_of=date(2026, 9, 25),
                     beyan_son_gunu=date(2026, 9, 24))
    assert plain["cagri"] == "cikmasi_beklenir"


def test_a_current_declaration_still_wins_over_the_curated_row():
    c = call_for(_row("ALBRK", beyan=_beyan(gelir=6.38)), formsuz=FORMSUZ, **KW)
    assert c["cagri"] == "cikmasi_beklenir" and c["beyan_guncel"] is True


def _write_formsuz(d: Path, rows):
    (d / "kafif_formsuz_uyeler.json").write_text(json.dumps({"uyeler": rows}, ensure_ascii=False), encoding="utf-8")


def test_load_formsuz_rejects_incomplete_or_non_kap_rows(tmp_path: Path):
    import pytest
    from saglama_engine.engine.cagri import load_formsuz
    assert load_formsuz(tmp_path) == {}
    _write_formsuz(tmp_path, [FORMSUZ])
    assert set(load_formsuz(tmp_path)) == {"ALBRK"}
    for bad in ({**FORMSUZ, "kafif_url": "https://example.org/x"}, {**FORMSUZ, "kafif_durumu": "dolu"},
                {k: v for k, v in FORMSUZ.items() if k != "resmi_liste_tarihi"}):
        _write_formsuz(tmp_path, [bad])
        with pytest.raises(ValueError):
            load_formsuz(tmp_path)


def test_freeze_keeps_the_form_exempt_member_and_grades_it(tmp_path: Path):
    _write_formsuz(tmp_path, [FORMSUZ])
    donem = {"current": "Mayıs – Eylül 2026", "next_change": "2026-10-01"}
    rows = _companies() + [_row("ALBRK")]
    frozen = build_or_load(rows, _tkbb(), as_of=date(2026, 9, 25), donem=donem, curated_dir=tmp_path)
    calls = {r["ticker"]: r["cagri"] for r in frozen["guncel"]["uyeler"]}
    assert calls["ALBRK"] == "kalir" and calls["E"] == "cikmasi_beklenir"
    assert frozen["guncel"]["ozet"]["kalir"] == 2 and frozen["guncel"]["ozet"]["beyan_bekleniyor"] == 0
    october = {"current": "Ekim – Nisan 2026", "next_change": "2027-05-01"}
    graded = build_or_load(rows, _tkbb(), as_of=date(2026, 10, 1), donem=october, curated_dir=tmp_path,
                           official_as_of="2026-10-01", current_members={"A", "B", "ALBRK"})
    assert {r["ticker"]: r["sonuc"] for r in graded["onceki"]["sonuc"]["satirlar"]}["ALBRK"] == "dogru"


# --------------------------------------------------------------------------- #
# KAFİF activity questions and documented reasons for wrong calls (30.09.2026)
# --------------------------------------------------------------------------- #
def _beyan_faaliyet(q1="HAYIR", q2="HAYIR", q3="HAYIR", q4="HAYIR", **kw):
    b = _beyan(**kw)
    b["faaliyet"] = {"q1": q1, "q2": q2, "q3": q3, "q4": q4}
    return b


def test_a_yes_to_any_activity_question_is_expected_to_leave_even_with_clean_ratios():
    c = call_for(_row("MOBTL", beyan=_beyan_faaliyet(q1="EVET", gelir=4.51, borc=19.5)), **KW)
    assert c["cagri"] == "cikmasi_beklenir"
    assert "EVET" in c["gerekce"] and "6.8.e" in c["gerekce"] and "esas sözleşmede" in c["gerekce"]
    assert "—" not in c["gerekce"]
    for q in ("q2", "q3", "q4"):
        assert call_for(_row("X", beyan=_beyan_faaliyet(**{q: "EVET"})), **KW)["cagri"] == "cikmasi_beklenir"


def test_all_no_answers_leave_the_ratio_logic_unchanged():
    assert call_for(_row("A", beyan=_beyan_faaliyet()), **KW)["cagri"] == "kalir"
    assert call_for(_row("B", beyan=_beyan_faaliyet(borc=34.9)), **KW)["cagri"] == "bant_ici"


def test_grade_attaches_documented_reasons_to_wrong_rows_only():
    block = {"uyeler": [{"ticker": "USAK", "cagri": "kalir"}, {"ticker": "A", "cagri": "kalir"}]}
    s = grade(block, {"A"}, "2026-10-01", {"USAK": "D, üç oranın dışındaki kural", "A": "kullanılmamalı"})
    rows = {r["ticker"]: r for r in s["satirlar"]}
    assert rows["USAK"]["sonuc"] == "yanlis" and rows["USAK"]["neden"].startswith("D,")
    assert rows["A"]["sonuc"] == "dogru" and "neden" not in rows["A"]


def test_reasons_file_is_loaded_for_the_graded_period_and_validated(tmp_path: Path):
    import pytest
    from saglama_engine.engine.cagri import load_sonuc_notlari
    (tmp_path / "cagri").mkdir()
    assert load_sonuc_notlari(tmp_path, "2026-10") == {}
    f = tmp_path / "cagri" / "2026-10-sonuc-notlari.json"
    f.write_text(json.dumps({"nedenler": {"usak": " D, pazar değişikliği "}}, ensure_ascii=False), encoding="utf-8")
    assert load_sonuc_notlari(tmp_path, "2026-10") == {"USAK": "D, pazar değişikliği"}
    f.write_text(json.dumps({"nedenler": {"USAK": ""}}), encoding="utf-8")
    with pytest.raises(ValueError):
        load_sonuc_notlari(tmp_path, "2026-10")


def test_grading_through_build_or_load_carries_the_reason(tmp_path: Path):
    donem = {"current": "Mayıs – Eylül 2026", "next_change": "2026-10-01"}
    rows = [_row("A", beyan=_beyan()), _row("USAK", beyan=_beyan())]
    build_or_load(rows, _tkbb(), as_of=date(2026, 9, 28), donem=donem, curated_dir=tmp_path)
    (tmp_path / "cagri" / "2026-10-sonuc-notlari.json").write_text(
        json.dumps({"nedenler": {"USAK": "D, Yakın İzleme Pazarı"}}, ensure_ascii=False), encoding="utf-8")
    october = {"current": "Ekim – Nisan 2026", "next_change": "2027-05-01"}
    graded = build_or_load(rows, _tkbb(), as_of=date(2026, 10, 1), donem=october, curated_dir=tmp_path,
                           official_as_of="2026-10-01", current_members={"A"})
    s = graded["onceki"]["sonuc"]
    assert (s["dogru"], s["yanlis"]) == (1, 1)
    assert {r["ticker"]: r.get("neden") for r in s["satirlar"]}["USAK"] == "D, Yakın İzleme Pazarı"


def test_repository_reasons_for_october_2026_name_the_two_misses():
    from saglama_engine.engine.cagri import load_sonuc_notlari
    curated = Path(__file__).resolve().parents[1] / "data" / "curated"
    n = load_sonuc_notlari(curated, "2026-10")
    assert set(n) == {"MOBTL", "USAK"} and n["MOBTL"].startswith("C,") and n["USAK"].startswith("D,")
    assert all("—" not in v for v in n.values())
