"""Narrower ranges (24.12.2026; rulesets/tkbb_current.yaml rate_rule.toplu and .beyan).

Loans a note prices together, the amounts that stay out of the proof, the declared participation loans, an amount that stands in
a sentence, the unpaid dividend, word list 7, the limits from the rule file and total income in its parts."""

from __future__ import annotations
from decimal import Decimal
from pathlib import Path
import pytest
import yaml
from saglama_engine.engine.dipnot import NoteRow, _row_evidence, load_lexicon
from saglama_engine.engine.errors import RulesetError
from saglama_engine.engine.rulesets import DEFAULT_RULESETS_DIR, parse_ruleset

LEX = load_lexicon()
D = Decimal


# -- 5. word list 7 --------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("ekran", "etiket", "sinif", "kural"), [
    ("gelir", "Vadeli satışlardan kaynaklanan vade farkı gelirleri", "uygun", "vade_farki"),                 # TUPRS, as HEKTS «Vade farkı gelirleri»
    ("gelir", "Vadeli satışlardan kaynaklanan finansman geliri", "belirsiz", "satis_finansman_bileseni"),    # BUCIM: the note does not say which
    ("gelir", "Vadeli satışlara ilişkin faiz ve vade farkı gelirleri", "belirsiz", "karisik"),
    ("borc", "Ödenecek vergi ve borçlar", "uygun", "vergi_ve_personel_borclari"),       # TTKOM p31: the company's own English report calls the row «Taxes and duties payable»
    ("gelir", "VIOP gelirleri", "faiz", "turev"), ("gelir", "Y.Dışı Lojistik Dağıtım Ağları (YLDA) Teşviği", "uygun", "devlet_tesvik"),
    ("varlik", "Ziraat Portföy-Halkbank Kısa Vadeli Kira Sertifikası Katılım Fonu", "uygun", "katilim_kar_payi"),
    ("varlik", "Yapı Kredi Portföy Para Piyasası Katılım Serbest Fonu", "uygun", "katilim_kar_payi"),
    ("varlik", "Yapı Kredi Portföy Para Piyasası Fonu", "belirsiz", "likit_fon"), ("varlik", "İşbank A.Ş. Yeşil Fon", "belirsiz", None),
    # the manager proves nothing in either direction (OSTIM p21); the fund's own name does
    ("varlik", "Albaraka Portföy Yönetimi A.Ş. Ostim Girişim Sermayesi Yatırım Fonu", "belirsiz", "likit_fon"), ("varlik", "Albaraka Türk Portföy Lonca Girişim Sermayesi", "belirsiz", None),
    ("varlik", "Albaraka Türk Portföy Onuncu Katılım Serbest Fon", "uygun", "katilim_kar_payi"), ("varlik", "Emlak Katılım Portföy Para Piyasası Katılım (TL) Fonu", "uygun", None),
    ("varlik", "Döviz / eurobond / yabancı para fonları", "belirsiz", "likit_fon"), ("varlik", "Albaraka Türk katılma hesabı", "uygun", None),
    ("varlik", "Halkbank vadeli mevduat", "faiz", None), ("varlik", "Vadesiz bloke mevduat", "uygun", "vadesiz_bloke"),
    ("varlik", "Vadeli bloke mevduat", "faiz", "vadeli_mevduat"), ("varlik", "Vadeli ve vadesiz bloke mevduat", "belirsiz", "karisik"), ("varlik", "Bloke mevduat", "faiz", "vadeli_mevduat"),
    ("borc", "İlişkili taraflara temettü borçları (Not 28)", "uygun", "temettu_borcu"), ("borc", "Ödenecek temettü", "uygun", "temettu_borcu"),
    ("borc", "Sabit Türk Lirası Faizsiz", "uygun", "faizsiz_borc"), ("borc", "Kısa vadeli teminatsız murabahalar", "uygun", "murabaha_borcu"),
    ("borc", "Ortaklara borçlar", "belirsiz", "ortaklara_borclar"), ("borc", "Ödenecek diğer vergiler", "uygun", "vergi_ve_personel_borclari"),
    ("borc", "Taksitlendirilmiş vergi borçları", "belirsiz", None),
])
def test_word_list_7(ekran, etiket, sinif, kural):
    c = LEX.classify(etiket, "", ekran)
    assert c.category == sinif and (kural is None or c.rule_id == kural), c


def test_cash_beside_a_row_for_the_banks_is_the_till():
    nakit, banka = NoteRow("Nakit", D(5)), NoteRow("Bankalar / Vadesiz mevduat", D(9))
    assert _row_evidence(nakit, "varlik", LEX, "nakit_ve_nakit_benzerleri", (nakit, banka)).rule_id == "kasa"
    assert _row_evidence(nakit, "varlik", LEX, "nakit_ve_nakit_benzerleri", (nakit, NoteRow("Diğer", D(1)))).category == "belirsiz"
    assert _row_evidence(nakit, "varlik", LEX, "nakit_ve_nakit_benzerleri").category == "belirsiz"


# -- 6. the rule file ------------------------------------------------------------------------------------------------------
def _dosya() -> dict:
    return yaml.safe_load((DEFAULT_RULESETS_DIR / "tkbb_current.yaml").read_text(encoding="utf-8"))


@pytest.mark.parametrize("yol", [("screens", 0), ("screens", 1), ("screens", 2), ("screens", 2, "numerator", "rate_rule"), ("activity_exclusions",), ("grace_band",),
                                 ("kafif_interplay", "committee_override"), ("kafif_interplay", "missing_form_rule"), ("purification",)])
@pytest.mark.parametrize("nasil", ["sil", "bosalt", "metinsiz"])
def test_a_block_that_states_a_rule_is_refused_without_its_quote(yol, nasil):
    raw = _dosya()
    blok = raw
    for k in yol:
        blok = blok[k]
    if nasil == "sil":
        blok.pop("quote")
    elif nasil == "bosalt":
        blok["quote"] = [] if isinstance(blok["quote"], list) else {}
    else:
        (blok["quote"][0] if isinstance(blok["quote"], list) else blok["quote"])["text"] = " "
    with pytest.raises(RulesetError):
        parse_ruleset(raw, Path("tkbb_current.yaml"))
