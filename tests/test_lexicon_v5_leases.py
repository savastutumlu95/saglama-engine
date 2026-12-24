"""Lexicon sürüm 5 (gelir_kalemleri 2026-11.v5; release 1f, decision 58 of 04.11.2026).

A row whose own note explains it as a lease liability («Kullanım hakkı yükümlülükleri» / TFRS 16) is a lease
(Rehber 6.2 «kiralama işlemlerinden borçlar»): the label fragment «kullanım hakkı yükümlülü» and the row's own
explanation (``match_footnote`` on ``kiralama_borcu``). An explanation that joins the lease with another item
leaves the row undecided. The page-pinned cases (GOLDA 30.09.2026 Not 47 p54 -> 0,89; BTCIM 30.06.2026 Not 4 p32
-> 14,13, its KV line undecided) are in tests/test_dalga3_p5_ayri_satir_kiralama.py.
"""

from __future__ import annotations
import pytest
from saglama_engine.engine.dipnot import FOOTNOTE_SINGLE_ITEM_RULE_IDS, load_lexicon


@pytest.fixture(scope="module")
def lexicon():
    return load_lexicon()


def test_version_and_dated_changelog(lexicon):
    assert lexicon.version == "2026-12.v6"
    first = lexicon.raw["changelog"][2]  # the two notes of sürüm 6 (23. and 24.12.2026) stand above it
    assert first.startswith("04.11.2026, sürüm 5:") and "karar 58" in first
    # the dated note names the pages it was decided on
    assert "Not 47, PDF s.54" in first and "Not 4, PDF s.32" in first and "akreditiflerden" in first


def test_the_lease_rule_carries_the_fragment_and_reads_the_row_explanation(lexicon):
    rule = next(r for r in lexicon.rules if r.id == "kiralama_borcu")
    assert rule.category == "uygun" and rule.screens == ("borc",) and rule.match_footnote
    assert "kullanım hakkı yükümlülü" in rule.match and "tfrs 16" in rule.match
    assert rule.basis_for("borc").clause == "6.2"
    assert FOOTNOTE_SINGLE_ITEM_RULE_IDS == frozenset({"kiralama_borcu"})


@pytest.mark.parametrize("label, footnote, category", [
    ("Kullanım hakkı yükümlülüğü", None, "uygun"),
    ("Kısa vadeli kullanım hakkı yükümlülükleri", None, "uygun"),
    ("Kullanım hakkı varlıklarına ilişkin yükümlülükler", None, "uygun"),
    ("Diğer mali borçlar (**)", "Kullanım hakkı yükümlülüklerinden oluşmaktadır.", "uygun"),
    ("Diğer finansal yükümlülükler (*)", "TFRS 16 kapsamında muhasebeleştirilen kira yükümlülükleridir.", "uygun"),
    # joined with another item: the amount is not split, the row stays undecided
    ("Diğer mali borçlar (*)", "Kullanım hakkı yükümlülükleri ve akreditiflerden oluşmaktadır.", "belirsiz"),
    ("Diğer mali borçlar (*)", "Kullanım hakkı yükümlülükleri ile teminat mektuplarından oluşmaktadır.", "belirsiz"),
    # an explanation that names no lease decides nothing
    ("Diğer mali borçlar (***)", "Faktoring yükümlülüklerinden oluşmaktadır.", "belirsiz"),
])
def test_rows(lexicon, label, footnote, category):
    c = lexicon.classify(label, footnote, "borc")
    assert c.category == category, (label, footnote, c.category, c.rule_id, c.note)
    if category == "uygun":
        assert c.rule_id == "kiralama_borcu"


def test_the_lease_rule_decides_only_the_debt_screen(lexicon):
    assert lexicon.classify("Kullanım hakkı yükümlülüğü", None, "varlik").rule_id != "kiralama_borcu"


def test_the_sukuk_explanation_rule_of_surum_2_reads_as_before(lexicon):
    """The single-item guard is the lease rule's own: the sürüm 2 explanation rules keep their reading
    (LKMNH 30.06.2026 note 6: the sukuk and its own accrued profit share are one instrument)."""
    c = lexicon.classify("Kısa vadeli diğer finansmanlar*",
                         "(*) Şirket'in ihraç ettiği kira sertifikası (sukuk) ve kıst kar payı gideri tutarıdır.", "borc")
    assert (c.category, c.rule_id) == ("uygun", "kira_sertifikasi")


def test_a_kiralama_aciklama_hold_keeps_the_surum_4_reading_on_its_screen(lexicon):
    """engine/bekletme.py «kiralama_aciklama»: on a held screen the lease rule has no sürüm 5 fragment and reads no
    explanation (the sürüm 4 reading); its sürüm 4 fragments still decide."""
    import dataclasses
    held = dataclasses.replace(lexicon, lease_v5_off=frozenset({"borc"}))
    assert held.classify("Kullanım hakkı yükümlülüğü", None, "borc").category == "belirsiz"
    assert held.classify("Diğer mali borçlar (**)", "Kullanım hakkı yükümlülüklerinden oluşmaktadır.", "borc").category == "belirsiz"
    assert held.classify("Kiralama işlemlerinden borçlar", None, "borc").rule_id == "kiralama_borcu"
    assert held.classify("Kullanım hakkı yükümlülükleri- TFRS 16", None, "borc").rule_id == "kiralama_borcu"
