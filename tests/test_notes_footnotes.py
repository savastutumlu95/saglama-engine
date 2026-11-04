"""A note row whose label names nothing is decided by its own footnote
(lexicon sürüm 2, 17.10.2026), and the note-failure reasons speak for the
reading, not for the company's note.

LKMNH 30.06.2026 note 6 (PDF p29) prints «Kısa vadeli diğer finansmanlar*
918.836.900» with «(*) Şirket'in ihraç ettiği kira sertifikası (sukuk) ve kıst
kar payı gideri tutarıdır.» The label matches only the catch-all «diğer» rule;
the footnote names a kira sertifikası (Rehber 6.2). Only permissible rules may
be read from a footnote, and a footnote that names anything else decides
nothing. Synthetic rows only; no issuer facts beyond the quoted note.
"""

from __future__ import annotations
from copy import deepcopy
import pytest
from saglama_engine.engine.dipnot import (
    FOOTNOTE_NOTE_TR,
    NOTE_REASON_DEFAULT_TR,
    NOTE_REASON_TR,
    load_lexicon,
    parse_lexicon,
)
from saglama_engine.engine.errors import RulesetError

LKMNH_FOOTNOTE = "Şirket’in ihraç ettiği kira sertifikası (sukuk) ve kıst kar payı gideri tutarıdır."


@pytest.fixture(scope="module")
def lexicon():
    return load_lexicon()


def test_a_generic_label_is_decided_by_a_footnote_naming_a_kira_sertifikasi(lexicon):
    c = lexicon.classify("Kısa vadeli diğer finansmanlar*", LKMNH_FOOTNOTE, "borc")
    assert (c.category, c.rule_id, c.basis_clause) == ("uygun", "kira_sertifikasi", "6.2")
    assert FOOTNOTE_NOTE_TR in c.note


def test_a_bare_bank_loan_label_is_decided_by_a_footnote_naming_a_participation_bank(lexicon):
    c = lexicon.classify("Banka kredileri*", "Albaraka Türk Katılım Bankası A.Ş.'den kullanılan kredilerdir.", "borc")
    assert (c.category, c.rule_id) == ("uygun", "katilim_bankasi")


@pytest.mark.parametrize("footnote", [
    "Kira sertifikaları ve banka kredilerinden oluşmaktadır.",      # a loan named too
    "Krediler Akbank ve Albaraka Türk'ten kullanılmıştır.",           # a conventional bank named too
    "Grup'un kredi kartı borçlarından oluşmaktadır.",               # nothing permissible named
    "",
    None,
])
def test_a_footnote_that_names_anything_else_decides_nothing(lexicon, footnote):
    c = lexicon.classify("Kısa vadeli diğer finansmanlar*", footnote, "borc")
    assert c.category == "belirsiz"


def test_a_label_that_names_the_row_is_never_overridden_by_its_footnote(lexicon):
    # the label decides when a rule of its own (priority >= 0) matches it
    c = lexicon.classify("Kredi kartı borçları*", LKMNH_FOOTNOTE, "borc")
    assert c.rule_id == "kredi_karti_borc" and c.category == "belirsiz"
    lease = lexicon.classify("Kiralama yükümlülükleri", None, "borc")
    assert (lease.category, lease.rule_id) == ("uygun", "kiralama_borcu")


def test_the_footnote_rule_applies_to_the_screens_of_the_rule_only(lexicon):
    # «kira sertifikası» is uygun on every screen; a participation bank on borç/varlık/gelir
    assert lexicon.classify("Diğer*", LKMNH_FOOTNOTE, "varlik").category == "uygun"


def test_only_permissible_rules_may_be_read_from_a_footnote(lexicon):
    raw = deepcopy(lexicon.raw)
    rule = next(r for r in raw["rules"] if r["id"] == "konvansiyonel_banka")
    rule["match_footnote"] = True
    with pytest.raises(RulesetError, match="uygun rules only"):
        parse_lexicon(raw, lexicon.source_path)
    raw = deepcopy(lexicon.raw)
    next(r for r in raw["rules"] if r["id"] == "kira_sertifikasi")["match_footnote"] = "yes"
    with pytest.raises(RulesetError, match="boolean"):
        parse_lexicon(raw, lexicon.source_path)


def test_the_lexicon_marks_exactly_the_three_permissible_instrument_rules(lexicon):
    # sürüm 5 (04.11.2026, release 1f, decision 58): the lease rule reads a row's own explanation too
    assert sorted(r.id for r in lexicon.rules if r.match_footnote) == ["katilim_bankasi", "kira_sertifikasi", "kiralama_borcu"]
    assert lexicon.version == "2026-11.v5"  # sürüm 5 keeps the sürüm 3 and 4 rules


def test_failure_reasons_speak_for_the_reading_not_for_the_company():
    # OZRDN note 5, ZEDUR note 6 and GOKNR note 11 reconcile by hand; a failed
    # automatic match is Sağlama's, never «dipnot toplamı tablo kalemiyle tutmuyor»
    texts = [*NOTE_REASON_TR.values(), NOTE_REASON_DEFAULT_TR]
    for banned in ("tutmuyor", "çelişiyor", "mutabık değil", "tutarı boş"):
        assert not any(banned in t for t in texts), banned
    for key in ("sum_mismatch", "total_mismatch", "subtotal_mismatch", "blank_current_cell",
                "statement_value_suspect"):
        assert "otomatik" in NOTE_REASON_TR[key]
