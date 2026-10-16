"""SASA, HEKTS and PGSUS 30.06.2026: the three layouts parser 0.4.17 refused.

* SASA closes its balance sheet with the singular «TOPLAM ÖZKAYNAK VE
  YÜKÜMLÜLÜKLER»; unread, the window stayed open and the first notes page
  (classed as a balance sheet) declared «2.000 TL sermaye» as a scale.
* HEKTS prints lettered sub-note references («Hasılat 14a», «Diğer Borçlar
  7b»); kept in the caption they hid the revenue anchor and both «Diğer
  Borçlar» rows of the 6I sum.
* PGSUS labels only its Avro columns; its TL columns carry dates and period
  labels but no currency word. It also prints the current portion of its lease
  liabilities as a row of its own.

Synthetic records are [VARSAYIM] transports, never issuer facts. The primary
tests pin the archived statements by name and sha256 and assert every figure
of the 16.10.2026 hand readings (value and PDF page), then the engine's ratios.
"""

import pytest
from saglama_engine.ir import parse as parser
from saglama_engine.ir.parse import norm


# --------------------------------------------------------------------------- #
# lettered note references (HEKTS)                                            #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("caption, expected", [
    ("Hasılat 14a", ("hasilat", "14a")),
    ("Diğer Borçlar 7b", ("diger borclar", "7b")),
    ("Kısa Vadeli Karşılıklar 13a", ("kisa vadeli karsiliklar", "13a")),
    ("Ticari Borçlar Not.10a", ("ticari borclar", "not.10a")),
    ("Ticari Borçlar Not.10", ("ticari borclar", "not.10")),
    ("Kısa Vadeli Borçlanmalar", ("kisa vadeli borclanmalar", None)),
    ("Pay başına kazanç 2026", ("pay basina kazanc 2026", None)),
    ("Diğer 123a", ("diger 123a", None)),          # a note number has one or two digits
    ("7b", ("7b", None)),                         # a reference alone names no caption
])
def test_lettered_note_reference_is_the_row_note(caption, expected):
    assert parser.strip_not_ref(norm(caption)) == expected


# --------------------------------------------------------------------------- #
# the singular liabilities-side total closes the balance sheet (SASA)          #
# --------------------------------------------------------------------------- #
def test_singular_total_label_is_the_balance_total():
    spec = parser._match_caption(norm("TOPLAM ÖZKAYNAK VE YÜKÜMLÜLÜKLER"), "bilanco", None, set())
    assert spec is not None and spec.code == "toplam_kaynaklar"


@pytest.mark.parametrize("caption, category", [
    ("Kiralama işlemlerinden borçların kısa vadeli kısımları", "kiralama_borclari"),   # PGSUS p5
    ("Uzun Vadeli Kiralama İşlemlerinden Borçların Kısa Vadeli Kısmı", "kiralama_borclari"),
    ("Uzun vadeli kiralama işlemlerinden borçlar", "kiralama_borclari"),              # PGSUS p5
    ("Banka kredilerinin kısa vadeli kısımları", None),
])
def test_current_portion_of_lease_liabilities_is_a_lease_row(caption, category):
    assert parser._extra_liability_category(norm(caption)) == category
    # the bank-loan current portion is no lease row, but it is a financial
    # liability (0.4.18): a borrowing component in KV, never a non-debt row
    assert parser._is_financial_liability(norm(caption)) is True
    assert (parser._borrowing_component_code(norm(caption), "kv") is None) is (category is not None)
