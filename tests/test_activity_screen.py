"""The activity-screen guard (engine/faaliyet.py, 04.11.2026).

Standart 1.2 (tkbb_current.yaml ``activity_exclusions``) comes before the
ratios; without activity evidence a record may not show the ratio-only
«Üç oran eşik içinde» / «Eşiğe yakın» headline. The statement lines below are
copied verbatim from the poppler text layer of the documents the third review
read (NTHOL 2026/6A sha256 557377f4d3296a8a…, p.69, p.70, p.30; TBORG 2026/6A
sha256 4be08a6238876903…, p.11, p.15); the two real-PDF tests run when those
files are on this machine.
"""

from __future__ import annotations
import hashlib
import json
import pytest
from saglama_engine.engine import faaliyet as fb
from saglama_engine.engine.errors import EngineError, RulesetError
from saglama_engine.engine.rulesets import DEFAULT_RULESETS_DIR, load_all

TKBB = load_all(None)["tkbb_current"]
SOZLUK = fb.load_sozluk(DEFAULT_RULESETS_DIR, TKBB)
HAYIR = {"q1": "HAYIR", "q2": "HAYIR", "q3": "HAYIR", "q4": "HAYIR"}


def _ids(flags):
    return sorted({(f["kategori"], f["sinif"], f["sayfa"]) for f in flags})


# --------------------------------------------------------------------------- #
# the lexicon quotes the ruleset, or it does not load
# --------------------------------------------------------------------------- #
def test_every_category_quotes_the_ruleset_verbatim():
    text = " ".join(TKBB.raw["activity_exclusions"]["quote"]["text"].split())
    notes = [" ".join(n.split()) for n in TKBB.raw["activity_exclusions"]["notes"]]
    for k in SOZLUK.kategoriler:
        assert k.alinti in text or any(k.alinti in n for n in notes), k.id
    assert {"alkol", "kumar", "domuz", "tutun", "faizli_finans", "finans_sektoru", "sigorta"} <= set(SOZLUK.ids)


def test_a_category_the_ruleset_does_not_list_cannot_load(tmp_path):
    src = (DEFAULT_RULESETS_DIR / fb.LEXICON_FILE).read_text(encoding="utf-8")
    (tmp_path / fb.LEXICON_FILE).write_text(
        src.replace('alinti: "Domuz ve mamullerinin üretim ve ticareti"',
                    'alinti: "Domuz ve mamulleri"'), encoding="utf-8")
    # still a substring: loads
    fb.load_sozluk(tmp_path, TKBB)
    (tmp_path / fb.LEXICON_FILE).write_text(
        src.replace('alinti: "Domuz ve mamullerinin üretim ve ticareti"',
                    'alinti: "Silah ve mühimmat üretimi"'), encoding="utf-8")
    with pytest.raises(RulesetError, match="verbatim"):
        fb.load_sozluk(tmp_path, TKBB)


def test_a_missing_lexicon_is_a_hard_error(tmp_path):
    with pytest.raises(RulesetError, match="missing"):
        fb.load_sozluk(tmp_path, TKBB)


# --------------------------------------------------------------------------- #
# the line scan
# --------------------------------------------------------------------------- #
def test_casino_revenue_line_is_flagged_and_its_cost_line_is_not():
    p69 = "Şans oyunları işletmeciliği gelirleri 11.541.821 10.616.719 5.234.264 5.591.444"
    p70 = "Şans oyunları işletmeciliği maliyetleri 5.637.480 5.216.302 2.785.137 2.856.443"
    flags = fb.satirlari_tara(["", p69, p70], SOZLUK)
    assert _ids(flags) == [("kumar", "gelir_satiri", 2)]
    assert flags[0]["alinti"] == "Kumar ve kumar hükmündeki faaliyetler"
    # the site quotes the words, never the amounts (a public number needs two blind readers)
    assert flags[0]["etiket"] == "Şans oyunları işletmeciliği gelirleri"
    assert "11.541.821" in flags[0]["satir"]


def test_the_companys_own_activity_sentence_is_flagged():
    p11 = ("Şirket’in ana faaliyet konusu, yurt içi ve yurt dışı piyasalarda satılmak üzere bira ve malt "
           "üretimi ile bunların\nsatışıdır.")
    p30 = ("Net Grubu, başlıca üç ana grupta faaliyet göstermektedir: Turizm (otel ve konaklama ve şans "
           "oyunları salon\nişletmeciliği), …")
    flags = fb.satirlari_tara([p11, p30], SOZLUK)
    assert _ids(flags) == [("alkol", "faaliyet_tanimi", 1), ("kumar", "faaliyet_tanimi", 2)]


@pytest.mark.parametrize("line", [
    # a subsidiary table row with percentages only (no grouped amount, no activity sentence)
    "Tuborg Pazarlama A.Ş. Türkiye 99,99 99,99 Bira satış ve dağıtımı",
    # clean deductions of the income screen (Rehber 4.2) that share a word with a category
    "Sigorta hasar tazminatı gelirleri 20.993 15.200",
    "SGK prim teşvik gelirleri 1.234.567 987.654",
    # tobacco RETAIL is Rehber 3.2 income (4B, inside the 5 % ratio), not Standart 1.2
    "Tütün ürünleri satışları 1.234.567 1.100.000",
    "Alkolsüz içecek satışları 1.234.567 1.100.000",
    # investment income held at a broker is not a brokerage business
    "Aracı kurum hesaplarından elde edilen gelirler 12.345 6.789",
    # a REIT describing its own portfolio
    "Şirket’in faaliyet konusu gayrimenkul portföy yönetimi ve gayrimenkule dayalı sermaye piyasası araçları",
    # narcotics for medical purposes is outside Standart 1.2's «Tıbbi gayeler dışında»
    "Şirketin faaliyet konusu ilaç ve tıbbi amaçlı uyuşturucu maddelerin üretimidir.",
    # «biraz», «Birleşik» and «birader» are not beer
    "Birleşik Krallık satış gelirleri biraz arttı 1.234.567",
])
def test_lines_that_only_resemble_a_category_are_not_flagged(line):
    assert fb.satirlari_tara([line], SOZLUK) == []


@pytest.mark.parametrize("line,kategori", [
    ("ŞANS OYUNLARI GELİRLERİ 1.234.567 1.000.000", "kumar"),                 # capitals, Turkish İ/I
    ("Alkollü içecek satışları 2.500.000 2.100.000", "alkol"),
    ("Faktoring gelirleri 3.456.789 2.000.000", "finans_sektoru"),
    ("Sigortacılık faaliyetlerinden gelirler 4.008.958 3.000.000", "sigorta"),
    ("Finans Sektörü Faaliyetleri Hasılatı 1.111.111 999.999", "faizli_finans"),
    ("Şirketin faaliyet konusu portföy yönetimi ve yatırım danışmanlığıdır.", "finans_sektoru"),
    ("Domuz eti ürünleri satışları 1.234.567 1.000.000", "domuz"),
    ("Grup’un faaliyet konusu tütün ve tütün mamullerinin üretimi ve toptan ticaretidir.", "tutun"),
])
def test_listed_activities_are_flagged(line, kategori):
    assert {f["kategori"] for f in fb.satirlari_tara([line], SOZLUK)} == {kategori}


def test_the_bytes_decide_the_format_and_zip_members_are_named(tmp_path, monkeypatch):
    import io
    import zipfile
    monkeypatch.setattr(fb, "pdf_sayfalari", lambda _p: ["", "Bira satışları 1.234.567 1.000.000"])
    fb._METIN_ONBELLEK.clear()
    (tmp_path / "ORNEK").mkdir()
    pdf = b"%PDF-1.7 a pdf under an aspx name"
    (tmp_path / "ORNEK" / "192.aspx").write_bytes(pdf)
    flags, neden = fb.belgeyi_tara(tmp_path, "ORNEK",
                                   {"file": "192.aspx", "sha256": hashlib.sha256(pdf).hexdigest()}, SOZLUK)
    assert neden is None and _ids(flags) == [("alkol", "gelir_satiri", 2)] and "belge" not in flags[0]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("rapor/Dipnotlar.pdf", b"%PDF-1.4 notes")
        # CLEBI 2026/6A: the members carry a Java serialisation envelope before «%PDF-»
        z.writestr("rapor/zarfli.pdf", b"\xac\xed\x00\x05ur\x00\x02[B" + b"%PDF-1.4 wrapped")
        z.writestr("rapor/okubeni.txt", b"not a pdf")
    (tmp_path / "ORNEK" / "rapor.zip").write_bytes(buf.getvalue())
    fb._METIN_ONBELLEK.clear()
    flags, neden = fb.belgeyi_tara(tmp_path, "ORNEK", {"file": "rapor.zip",
                                   "sha256": hashlib.sha256(buf.getvalue()).hexdigest()}, SOZLUK)
    assert neden is None and [f["belge"] for f in flags] == ["rapor/Dipnotlar.pdf", "rapor/zarfli.pdf"]
    (tmp_path / "ORNEK" / "x.html").write_bytes(b"<html>")
    flags, neden = fb.belgeyi_tara(tmp_path, "ORNEK", {"file": "x.html",
                                   "sha256": hashlib.sha256(b"<html>").hexdigest()}, SOZLUK)
    assert flags is None and "PDF ya da ZIP" in neden


def test_a_document_whose_bytes_are_not_the_measured_ones_is_not_scanned(tmp_path):
    (tmp_path / "ORNEK").mkdir()
    (tmp_path / "ORNEK" / "a.pdf").write_bytes(b"%PDF-1.4 other bytes")
    flags, neden = fb.belgeyi_tara(tmp_path, "ORNEK", {"file": "a.pdf", "sha256": "0" * 64}, SOZLUK)
    assert flags is None and "sha256" in neden
    flags, neden = fb.belgeyi_tara(tmp_path, "ORNEK", {"file": "b.pdf", "sha256": "0" * 64}, SOZLUK)
    assert flags is None and "arşivde yok" in neden


# --------------------------------------------------------------------------- #
# evidence and the decision
# --------------------------------------------------------------------------- #
def test_only_a_full_kafif_answer_set_is_evidence():
    assert fb.kafif_cevap_seti(HAYIR) == HAYIR
    assert fb.kafif_cevap_seti({**HAYIR, "q4": "Evet"})["q4"] == "EVET"
    assert fb.kafif_cevap_seti({"q1": "Hayır", "q2": "hayır", "q3": "HAYIR", "q4": "HAYIR"}) == HAYIR
    assert fb.kafif_cevap_seti({k: v for k, v in HAYIR.items() if k != "q4"}) is None
    assert fb.kafif_cevap_seti({**HAYIR, "q2": ""}) is None
    assert fb.kafif_cevap_seti({**HAYIR, "q3": "okunamadı"}) is None
    assert fb.kafif_cevap_seti(None) is None


def _blok(status, cevaplar=None, notlar=None, isaretler=None, period_end="2026-06-30"):
    return fb.faaliyet_blogu(status, cevaplar=cevaplar, notlar=notlar, isaretler=isaretler,
                             period_end=period_end, sozluk=SOZLUK)


def _not(**kw):
    row = {"ticker": "ORNEK", "period_end": "2026-06-30", "sonuc": "aykiri_faaliyet_gorulmedi",
           "alinti": "Şirketin faaliyet konusu çimento üretimidir", "sayfa": 9,
           "kaynak_url": "https://www.ornek.com.tr/30-06-2026.pdf", "sha256": "a" * 64, "okundu": "2026-11-04"}
    row.update(kw)
    return row


def test_no_evidence_holds_only_the_two_positive_headlines():
    assert _blok("uygun") == {"durum": fb.DURUM_BEYAN_YOK}
    assert _blok("yakin") == {"durum": fb.DURUM_BEYAN_YOK}
    assert _blok("beyana_bagli") is None
    assert _blok("degil") is None


def test_a_full_answer_set_or_a_same_period_note_keeps_the_headline():
    assert _blok("uygun", cevaplar=HAYIR) is None
    # an EVET answer is evidence too: the run report lists it for the owner
    assert _blok("uygun", cevaplar={**HAYIR, "q4": "EVET"}) is None
    assert _blok("uygun", notlar=[_not()]) is None
    # a note of another period is not evidence for this record (no silent carry-over)
    assert _blok("uygun", notlar=[_not(period_end="2025-12-31")]) == {"durum": fb.DURUM_BEYAN_YOK}


def test_a_flag_holds_the_headline_even_with_a_hayir_declaration():
    flags = fb.satirlari_tara(["Şans oyunları işletmeciliği gelirleri 11.541.821 10.616.719"], SOZLUK)
    blok = _blok("uygun", cevaplar=HAYIR, isaretler=flags)
    assert blok["durum"] == fb.DURUM_ISARET
    assert blok["isaretler"] == [{"kategori": "kumar", "alinti": "Kumar ve kumar hükmündeki faaliyetler",
                                  "kaynak": "Standart 1.2", "sinif": "gelir_satiri", "sayfa": 1,
                                  "etiket": "Şans oyunları işletmeciliği gelirleri"}]
    assert _blok("uygun", notlar=[_not(sonuc="aykiri_faaliyet", kategori="alkol",
                                       alinti="ana faaliyet konusu bira ve malt üretimi")])["durum"] == fb.DURUM_ISARET
    # a «değil» record keeps its headline; the flag stays in the run report
    assert _blok("degil", isaretler=flags) is None


def test_curated_notes_fail_closed(tmp_path):
    assert fb.load_notlar(tmp_path, SOZLUK.ids) == {}

    def write(row):
        (tmp_path / fb.NOTLAR_FILE).write_text(json.dumps({"notlar": [row]}), encoding="utf-8")

    write(_not())
    assert list(fb.load_notlar(tmp_path, SOZLUK.ids)) == ["ORNEK"]
    for bad, match in [
        ({"sayfa": None}, "lacks"),
        ({"alinti": "Şans oyunları gelirleri 11.541.821"}, "amount"),
        ({"sonuc": "aykiri_faaliyet"}, "kategori"),
        ({"sonuc": "aykiri_faaliyet", "kategori": "silah"}, "kategori"),
        ({"sonuc": "uygun"}, "sonuc"),
        ({"kaynak_url": "http://www.ornek.com.tr/a.pdf"}, "https"),
        ({"sha256": "abc"}, "sha256"),
        ({"sayfa": "9"}, "page"),
        ({"okundu": "04.11.2026"}, "ISO"),
    ]:
        write(_not(**bad))
        with pytest.raises(EngineError, match=match):
            fb.load_notlar(tmp_path, SOZLUK.ids)


# --------------------------------------------------------------------------- #
# the publication audit reads the activity lexicon as rule data, not a ruleset
# --------------------------------------------------------------------------- #
def test_the_release_audit_accepts_the_activity_lexicon_and_rejects_a_bad_quote(tmp_path):
    import shutil
    from saglama_engine.engine.publication import audit_publication
    site = tmp_path / "site"
    site.mkdir()
    (tmp_path / "parsed").mkdir()
    common = dict(parsed_dir=tmp_path / "parsed", site_dir=site, raw_dirs=[], repo_root=tmp_path,
                  decision_at="2026-11-04T00:00:00Z")
    report = audit_publication(**common, rulesets_dir=DEFAULT_RULESETS_DIR)
    bad = {"RULESET_IDENTITY_MISSING", "EXECUTABLE_RULES_MISSING", "LEXICON_ENGINE_REJECTED"}
    assert not {f.code for f in report.findings if f.code in bad and fb.LEXICON_FILE in str(f.path)}
    assert report.counts["activity_lexicon_files"] == 1
    # a copy of the rulesets whose activity lexicon misquotes the ruleset is refused
    kopya = tmp_path / "rulesets"
    shutil.copytree(DEFAULT_RULESETS_DIR, kopya)
    p = kopya / fb.LEXICON_FILE
    p.write_text(p.read_text(encoding="utf-8").replace(
        'alinti: "Kumar ve kumar hükmündeki faaliyetler"', 'alinti: "Kumar ve şans oyunları"'), encoding="utf-8")
    report = audit_publication(**common, rulesets_dir=kopya)
    assert any(f.code == "LEXICON_ENGINE_REJECTED" and fb.LEXICON_FILE in str(f.path) for f in report.findings)
