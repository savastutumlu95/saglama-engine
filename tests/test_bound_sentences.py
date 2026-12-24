"""Fix round of Release C2 (17.10.2026): what the independent checks found.

* A note that covers a borrowing caption without a lease row of its own (a lump
  total, maturity buckets, loan rows) decides nothing about the lease: the
  confirmed balance-sheet lease sub-row is deducted (decision 2; KLSER, AYEN,
  SELEC 30.06.2026). A note that proves the lease itself still decides, so
  nothing is deducted twice, and the same holds for a standalone lease row.
* A negative «uygun» row (a lease contra) nets its caption (USAK Dipnot 4).
* A note whose only row is a «Toplam …» line decomposes nothing (KLSER Dipnot 11).
* The lease sentence names the rows deducted, never a part as the whole.
* A participation wording decides a row only when it covers the whole row
  (FONET note 5 footnote, DAPGM note 4 label).
* A pending band screen names no bound; the timeline clause follows the band
  state; a record with a pending read is never «kesin».
* The condensed-report flag reads «özet» as a title word only.

Synthetic statements are synthetic transports, never issuer facts. The data
tests read the stored parses and notes of the data folder and skip when absent.
"""

import pytest
from saglama_engine.engine.dipnot import load_lexicon


@pytest.fixture(scope="module")
def lexicon():
    return load_lexicon()


# --------------------------------------------------------------------------- #
# the lexicon: a participation wording decides a whole row only
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("label, footnote, kind, category", [
    # FONET 30.06.2026 note 5: the footnote splits the deposits between participation and other banks
    ("Bankalar / - Vadeli mevduat (*)",
     "Grup'un vadeli mevduatlarının 14.974.298 TL'si katılım bankalarında 31.363.022 TL'si diğer bankalarda "
     "bulunmaktadır.", "varlik", "belirsiz"),
    # DAPGM 30.06.2026 note 4: the label names two products
    ("Banka - vadeli mevduat ile katılım hesabı (*)", "", "varlik", "belirsiz"),
    # one product: a time account at a participation bank
    ("Katılım bankalarındaki vadeli mevduat", "", "varlik", "uygun"),
    # the notes reader's own parent / child separator is not a conjunction (BAHKM)
    ("Vadeli Mevduatlar / Katılım Bankası Katılım Hesabı - TL", "", "varlik", "uygun"),
    # a footnote that names only the participation account still flips the row
    ("Faiz gelirleri (*)", "(*) Katılım hesabı kâr payıdır.", "gelir", "uygun"),
    # the plain rule is unchanged
    ("Vadeli mevduat", "", "varlik", "faiz"),
])
def test_a_participation_wording_decides_a_whole_row_only(lexicon, label, footnote, kind, category):
    assert lexicon.classify(label, footnote, kind).category == category


def test_the_lexicon_records_the_mixed_row_rule(lexicon):
    assert lexicon.version == "2026-12.v6"  # sürüm 4 and 5 (04.11.2026) keep the sürüm 3 rules
    assert any("sürüm 3" in line for line in lexicon.raw["changelog"])
