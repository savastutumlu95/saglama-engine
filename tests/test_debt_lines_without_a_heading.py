"""0.4.18: borrowing rows printed without a borrowing heading, and debt
captions the dictionary cannot place.

* EKSUN, LKMNH, KRPLS and GOKNR print «Banka kredileri», «Uzun vadeli (banka)
  kredilerin(in) kısa vadeli kısımları», «İhraç Edilmiş Borçlanma Araçları» and
  «Diğer kısa vadeli borçlanmalar» at the top level of a liability section,
  with no «Kısa/Uzun Vadeli Borçlanmalar» heading over them; ALKIM and RODRG
  print «Finansal Borçlar». 0.4.17 matched none of them, classed them as
  non-debt rows and the engine filled the borrowing captions with zero
  (EKSUN borç 7,18 % published as «kesin uygun»; 42,30 % with the rows).
  0.4.18 maps each wording to a code of its own when the exact section
  reconciliation proves the row a top-level sibling; the engine sums the codes
  into the borrowing caption. Any other borrowing wording refuses the page.
* A KV/UV row that starts with a 6I debt wording but matches no caption
  exactly («Diğer Borçlar 7 b», «7.b», «(7b)») refuses the page instead of
  being read as a non-debt row (HEKTS's «Diğer Borçlar 7b» under 0.4.17).

Synthetic records are [VARSAYIM] transports, never issuer facts. The primary
tests pin the archived statements by name and SHA-256 and assert the rows read
by hand on the printed page (value and PDF page), then the engine's borç ratio.
"""

import pytest
from saglama_engine.engine import statements as engine
from saglama_engine.ir import parse as parser
from saglama_engine.ir.parse import norm


# --------------------------------------------------------------------------- #
# wordings                                                                     #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("caption, section, code", [
    ("Banka kredileri", "kv", "kv_banka_kredileri"),                                   # EKSUN p5
    ("Kısa vadeli banka kredileri", "kv", "kv_banka_kredileri"),                       # KRPLS p6
    ("Uzun vadeli banka kredilerinin kısa vadeli kısımları", "kv",
     "uv_banka_kredilerinin_kv_kisimlari"),                                            # EKSUN p5
    ("Uzun vadeli kredilerin kısa vadeli kısımları", "kv",
     "uv_banka_kredilerinin_kv_kisimlari"),                                            # LKMNH p5
    ("İhraç Edilmiş Borçlanma Araçları", "kv", "kv_ihrac_edilmis_borclanma_araclari"),  # LKMNH p5
    ("Diğer kısa vadeli borçlanmalar", "kv", "kv_diger_borclanmalar"),                 # EKSUN p5
    ("Finansal Borçlar", "kv", "kv_finansal_borclar"),                                 # RODRG p9
    ("Kısa Vadeli Finansal Borçlar", "kv", "kv_finansal_borclar"),                     # IZINV p4
    ("Banka kredileri", "uv", "uv_banka_kredileri"),                                   # EKSUN p5
    ("Uzun vadeli banka kredileri", "uv", "uv_banka_kredileri"),
    ("Finansal Borçlar", "uv", "uv_finansal_borclar"),                                 # ALKIM p4
    ("İhraç edilmiş tahviller", "uv", "uv_ihrac_edilmis_borclanma_araclari"),
    # a wording printed in the other section is no component there
    ("Kısa vadeli banka kredileri", "uv", None),
    ("Uzun vadeli banka kredileri", "kv", None),
    ("Uzun vadeli kredilerin kısa vadeli kısımları", "uv", None),
])
def test_borrowing_component_codes(caption, section, code):
    assert parser._borrowing_component_code(norm(caption), section) == code
    assert parser._is_financial_liability(norm(caption))
    assert parser._extra_liability_category(norm(caption)) is None


@pytest.mark.parametrize("caption, financial", [
    ("Banka kredileri", True), ("- Banka Kredileri", True), ("Krediler", True),
    ("Faktoring borçları", True), ("İhraç edilen bonolar", True), ("Tahvil ihraçları", True),
    ("İlişkili olmayan taraflardan kısa vadeli borçlanmalar", True),
    ("Kısa vadeli finansal borçlanmalar", True),
    ("Ticari borçlar", False), ("Diğer borçlar", False), ("Ertelenmiş gelirler", False),
    ("Çalışanlara sağlanan faydalar kapsamında borçlar", False),
    ("Dönem karı vergi yükümlülüğü", False), ("Kısa vadeli karşılıklar", False),
])
def test_borrowing_wordings_are_financial_liabilities(caption, financial):
    assert parser._is_financial_liability(norm(caption)) is financial


@pytest.mark.parametrize("caption, section, unplaced", [
    ("Diğer Borçlar 7 b", "kv", True), ("Diğer Borçlar 7.b", "kv", True),
    ("Diğer Borçlar (7b)", "uv", True), ("Türev Araçlar 21 b", "kv", True),
    ("Diğer borçlar ve gider tahakkukları", "kv", True),
    ("Kısa Vadeli Borçlanmalar", "uv", True),          # a KV caption printed in UV
    ("Diğer Borçlar", "kv", False), ("Türev Araçlar", "uv", False),
    ("Uzun vadeli borçlanmaların kısa vadeli kısımları", "kv", False),
    ("- Diğer borçlar", "kv", False), ("Ticari borçlar", "kv", False),
    ("Diğer Borçlar 7 b", "donen", False),
])
def test_debt_wordings_that_match_no_caption_exactly(caption, section, unplaced):
    assert parser._unplaced_debt_caption(norm(caption), section) is unplaced


# --------------------------------------------------------------------------- #
# the engine adapter                                                           #
# --------------------------------------------------------------------------- #
def test_the_adapter_and_the_parser_name_the_same_components():
    assert {code for codes in engine._IR_PARSER_COMPONENTS.values() for code in codes} \
        == set(parser.BORROWING_COMPONENT_CODES)
    to_engine = {code: key for key, codes in engine._IR_PARSER_MAP.items() for code in codes}
    for key, codes in engine._IR_PARSER_COMPONENTS.items():
        for code in codes:
            assert to_engine[parser.BORROWING_COMPONENT_BASE[code]] == key
