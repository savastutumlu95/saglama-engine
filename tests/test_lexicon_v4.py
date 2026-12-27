"""Lexicon sürüm 4 (gelir_kalemleri 2026-11.v4, 04.11.2026): the THYAO fix of the third review.

The third review of the 9A changes (04.11.2026) rejected THYAO's first
measurement. Its 30.06.2026 statement prints two lines the v3 lexicon read the wrong way:

* PDF p50, Not 25 «Yatırım faaliyetlerinden gelirler»: «Finansal yatırımlar faiz geliri
  33.523». The label says interest income; Rehber 4.1, quoted by rule ``faiz_gelirleri``,
  makes it impure. v3 left it undecided because ``finansal_yatirim_deger`` (priority 1,
  fragment «finansal yatırım») outranked ``faiz_gelirleri`` (priority 0).
* PDF p49, Not 24 «Esas faaliyetlerden diğer gelirler»: «Bankalardan elde edilen faiz dışı
  gelirler 971». The label says NON-interest income; v3 matched «faiz» and counted it as
  proven interest.

v4 adds a rule field ``exclude``: a token found in the row label takes the rule off that
row. Unlike ``unless`` it never flips the class to «uygun» (an ``unless`` hit would have
written «ispatlı uygun» for both lines, with the participation-account sentence). The
corrected THYAO gelir interval is (10.715 − 971 + 33.523) / 655.176 = 6,60 % to 7,80 %,
above the 5,5 % band: «değil», as the third review derived from the page.

The label tests are synthetic labels only (the wording of the cited pages); the primary
test pins the archived PDF by name and sha256, reads the printed lines on p49 and p50 with
the notes reader's own line builder, parses the document and its notes with the pipeline,
and asserts the interval with the v3 and the v4 lexicon.
"""

from __future__ import annotations
from copy import deepcopy
import pytest
from saglama_engine.engine.dipnot import load_lexicon, parse_lexicon
from saglama_engine.engine.errors import RulesetError

P49_FAIZ_DISI = "Bankalardan elde edilen faiz dışı gelirler"
P50_FINANSAL_FAIZ = "Finansal yatırımlar faiz geliri"


@pytest.fixture(scope="module")
def lexicon():
    return load_lexicon()


@pytest.fixture(scope="module")
def lexicon_v3(lexicon):
    """The same rules without the v4 exclusions: the behaviour published until v4."""
    raw = deepcopy(lexicon.raw)
    for rule in raw["rules"]:
        rule.pop("exclude", None)
    return parse_lexicon(raw, lexicon.source_path)


# --------------------------------------------------------------------------- #
# the lexicon file                                                             #
# --------------------------------------------------------------------------- #
def test_the_version_is_bumped_with_a_dated_note(lexicon):
    # sürüm 5 (04.11.2026, release 1f, decision 58: the lease rule reads a row's own explanation) keeps sürüm 4
    assert lexicon.version == "2026-12.v7"
    v4 = next(line for line in lexicon.raw["changelog"] if line.startswith("04.11.2026, sürüm 4:"))
    assert "Finansal yatırımlar faiz geliri 33.523" in v4 and "PDF s.50" in v4
    assert "Bankalardan elde edilen faiz dışı gelirler 971" in v4 and "PDF s.49" in v4
    # version 7 carries the day of the release that first uses it (27.12.2026)
    assert [line.split(":")[0] for line in lexicon.raw["changelog"][:4]] == ["27.12.2026, sürüm 7, ikinci ek (kör okuyuculardan sonra)", "27.12.2026, sürüm 7", "24.12.2026, sürüm 6", "23.12.2026, sürüm 6"]


def test_exactly_these_rules_carry_an_exclusion(lexicon):
    # sürüm 6 (23.12.2026) adds «katılım faiz» and «antrepo» (tests/test_sozluk_v6_1223.py), sürüm 7 the rest (test_oran_kurali_1224.py)
    assert {r.id: r.exclude for r in lexicon.rules if r.exclude} == {
        "faiz_gelirleri": ("faiz dışı", "katılım faiz"),
        "repo": ("antrepo",),
        "konvansiyonel_banka": ("portföy", "yeşil fon"),
        "katilim_bankasi": ("portföy", "fon"),
        "vergi_ve_personel_borclari": ("vadesi geçmiş", "ertelen", "taksit", "yapılandır", "tecil"),
        "vadesiz_mevduat": ("senet", "senedi"),
        "vadesiz_bloke": ("vadeli",),
        "cek": ("senet",),
        "kredi_karti_alacak": ("kısıtlı", "bloke"),
        "kiralama_borcu": ("leasing kuruluş", "leasing şirket", "leasing firma", "leasing a.ş"),
        "satis_finansman_bileseni": ("vade farkı", "vade farki"),
        "finansal_yatirim_deger": ("faiz gelir",),
        "depozito_teminat": ("teminatsız", "teminatlı"),
    }


# --------------------------------------------------------------------------- #
# THYAO's two lines, and the same wording on other records                     #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("label", [
    P50_FINANSAL_FAIZ,                          # THYAO 30.06.2026 Not 25 p50
    "Finansal Yatırım Faiz Gelirleri",          # the same wording (YIGIT, third review M3)
    "Finansal yatırımlardan faiz gelirleri",    # the same wording (NUHCM, L-b)
    "Menkul kıymet faiz gelirleri",             # the same wording (AYDEM, L6)
    "FİNANSAL YATIRIMLAR FAİZ GELİRİ",          # Turkish casefold
])
def test_an_explicit_interest_income_label_is_proven_impure(lexicon, lexicon_v3, label):
    c = lexicon.classify(label, "", "gelir")
    assert (c.category, c.rule_id, c.basis_clause) == ("faiz", "faiz_gelirleri", "4.1")
    assert "finansal_yatirim_deger" not in c.matched
    # v3: the priority clash left the row undecided
    assert lexicon_v3.classify(label, "", "gelir").category == "belirsiz"


def test_a_non_interest_label_is_not_proven_interest_and_not_proven_clean(lexicon, lexicon_v3):
    c = lexicon.classify(P49_FAIZ_DISI, "", "gelir")
    # undecided: out of the lower bound, kept in the upper bound (never «uygun»,
    # which an ``unless`` hit would have written with the participation sentence)
    assert (c.category, c.rule_id) == ("belirsiz", None)
    assert "katılım" not in c.note
    assert lexicon_v3.classify(P49_FAIZ_DISI, "", "gelir").category == "faiz"
    for screen in ("varlik", "borc"):
        assert lexicon.classify("Faiz dışı alacaklar", "", screen).category == "belirsiz"


@pytest.mark.parametrize("label, category, rule_id", [
    # the investment-kind rule still decides what the label does not name as interest
    ("Menkul kıymet satış kârları", "belirsiz", "finansal_yatirim_deger"),
    ("Finansal yatırım değerleme zararları", "belirsiz", "finansal_yatirim_deger"),
    # «faiz ve kur farkı gelirleri» does not say «faiz geliri» of one item: undecided
    ("Finansal yatırımlar faiz ve kur farkı gelirleri", "belirsiz", "finansal_yatirim_deger"),
    # an interest item joined with a clean item stays mixed
    ("Finansal yatırımlar faiz geliri ve kur farkları", "belirsiz", "karisik"),
    # owner questions left as they are (third review M1 reeskont; out of this fix: funds, late payment)
    ("Reeskont faiz geliri", "belirsiz", "karisik"),
    ("Yatırım Fonu Faiz Gelirleri", "belirsiz", "likit_fon"),
    ("Gecikme faiz gelirleri", "belirsiz", "gecikme_faizi"),
    # a participation wording still decides its row
    ("Katılım bankalarından faiz dışı gelirler", "uygun", "katilim_kar_payi"),
    ("Faiz gelirleri", "faiz", "faiz_gelirleri"),
    ("Vadeli mevduat faiz gelirleri", "faiz", "vadeli_mevduat"),
])
def test_what_v4_leaves_alone(lexicon, label, category, rule_id):
    c = lexicon.classify(label, "", "gelir")
    assert (c.category, c.rule_id) == (category, rule_id)


def test_an_exclusion_is_read_in_the_label_not_in_the_footnote(lexicon):
    # a footnote mentioning «faiz dışı» does not take the faiz rule off a «Faiz gelirleri» row
    c = lexicon.classify("Faiz gelirleri (*)", "(*) Faiz dışı gelirler Not 24'te gösterilmiştir.", "gelir")
    assert c.category == "faiz"


def test_the_exclude_field_is_validated(lexicon):
    raw = deepcopy(lexicon.raw)
    next(r for r in raw["rules"] if r["id"] == "faiz_gelirleri")["exclude"] = "faiz dışı"
    with pytest.raises(RulesetError, match="exclude"):
        parse_lexicon(raw, lexicon.source_path)
    raw = deepcopy(lexicon.raw)
    next(r for r in raw["rules"] if r["id"] == "faiz_gelirleri")["exclude"] = [""]
    with pytest.raises(RulesetError, match="exclude"):
        parse_lexicon(raw, lexicon.source_path)
    # an exclusion inside a match token would delete the rule, not except a row
    raw = deepcopy(lexicon.raw)
    next(r for r in raw["rules"] if r["id"] == "repo")["exclude"] = ["rep"]
    with pytest.raises(RulesetError, match="inside a match token"):
        parse_lexicon(raw, lexicon.source_path)
