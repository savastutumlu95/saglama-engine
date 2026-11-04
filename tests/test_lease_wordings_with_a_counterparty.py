"""Red team, 4.11.2026: the statement-reader classes U02 and U10.

* U02, balance-sheet lease sub-rows that never reached the 6J deduction
  (method version 3, Rehber 6.2):
  - a borrowing caption printed without an amount and valued by its sub-rows
    keeps them as ``decomposition`` leaves; the engine read lease rows only from
    ``covered_financial_liabilities`` (INGRM, FROTO, TTKOM, BOSSA, BAKAB, EMPAE,
    CWENE 30.06.2026). The engine now reads the leaves too;
  - a lease sub-row that names its counterparty first («-İlişkili Olmayan
    Taraflara Uzun Vadeli Kiralama Yükümlülükleri», TKNSA p5; «- İlişkili
    Taraflara Kiralama Borçları», PETKM p5) was passed over by the reader;
    parser 0.4.19.1 records it as covered by its retained borrowing parent
    (no amount moves), including the head / amounts / tail wrap of TKNSA;
  - the singular («Kiralama Yükümlülüğü», «… Kaynaklanan Yükümlülük») is the
    same liability.
* U10, caption wordings the dictionary did not read: «Yatırım Faaliyetlerinden
  Gelir» (MOBTL p6), «Finansman Geliri» (GEDZA, KBORU, SMART, ESCOM),
  «Özkaynak Yöntemi ile Değerlenen (Finansal) Yatırımlar» (BUCIM, BASGZ),
  «Özkaynak yöntemiyle muhasebeleştirilen yatırımlar» (KARSN), «Diğer Finansal
  Yükümülülükler» as printed (ENJSA).

Synthetic records are [VARSAYIM] transports, never issuer facts. The primary
tests pin the archived documents by name and sha256, read the printed lines on
the cited page, parse the document (and its notes where the interval depends
on them) and assert the interval of the red team's proposal.
"""

from __future__ import annotations
from decimal import Decimal
import pytest
from saglama_engine.engine import compute_olcum, load_all
from saglama_engine.engine.statements import adapt_ir_parser_output, is_lease_caption, parse_statement
from saglama_engine.ir import parse as parser


# --------------------------------------------------------------------------- #
# synthetic                                                                    #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("caption", [
    "-İlişkili taraflara Uzun Vadeli Kiralama Yükümlülüklerinin Kısa Vadeli Kısımları",
    "-İlişkili Olmayan Taraflara Uzun Vadeli Kiralama Yükümlülükleri",
    "- İlişkili Taraflara Kiralama Borçları",
    "- Kiralama Yükümlülüğü",
    "Kiralama İşlemlerinden Kaynaklanan Yükümlülük",
    "- Kiralama işlemlerinden borçlar",
])
def test_lease_wordings_with_a_counterparty_or_in_the_singular_are_leases(caption):
    assert is_lease_caption(caption)


@pytest.mark.parametrize("caption", [
    "- İlişkili Taraflardan Kısa Vadeli Borçlanmalar", "- Banka kredileri",
    "- Diğer uzun vadeli borçlanmalar", "Kiralama gelirleri", "- İlişkili Taraflara Ticari Borçlar",
])
def test_other_sub_rows_are_not_leases(caption):
    assert not is_lease_caption(caption)


def _ir_doc(parent):
    items = {
        "hasilat": {"value": 1000, "page": 6}, "nakit_ve_nakit_benzerleri": {"value": 100, "page": 4},
        "toplam_varliklar": {"value": 1000, "page": 4}, "toplam_kaynaklar": {"value": 1000, "page": 5},
        "toplam_kv_yukumlulukler": {"value": 300, "page": 5, "section": "kv"},
        "toplam_uv_yukumlulukler": {"value": 0, "page": 5, "section": "uv"},
        "uv_borclanmalarin_kv_kisimlari": parent,
    }
    return {"ticker": "SENTE", "statement_date": "2026-06-30", "parse_confidence": "full", "unit": "TL",
            "line_items": items, "warnings": [], "parser_version": parser.PARSER_VERSION,
            "source": {"sha256": "0" * 64, "file": "sentetik.pdf", "fetched_at": "2026-08-20T10:00:00+00:00"}}


def test_decomposition_leaves_of_an_amountless_caption_reach_the_lease_deduction():
    # [VARSAYIM] INGRM's layout: «Uzun vadeli borçlanmaların kısa vadeli kısımları»
    # printed without an amount over «- Diğer …» and «- Kiralama işlemlerinden borçlar»
    parent = {
        "value": 300, "page": 5, "section": "kv",
        "caption_text": ("Uzun vadeli borçlanmaların kısa vadeli kısımları (alt kalemlerden: "
                         "- Diğer uzun vadeli borçlanmaların kısa vadeli kısımları + - Kiralama işlemlerinden borçlar)"),
        "raw_values": ["4", "200", "150", "4", "100", "90"],
        "decomposition": [
            {"caption": "- Diğer uzun vadeli borçlanmaların kısa vadeli kısımları", "value": 200,
             "raw_values": ["4", "200", "150"], "dipnot_ref": "4"},
            {"caption": "- Kiralama işlemlerinden borçlar", "value": 100,
             "raw_values": ["4", "100", "90"], "dipnot_ref": "4"},
        ],
    }
    out = adapt_ir_parser_output(_ir_doc(parent))
    assert [(r["caption_text"], r["value"], r["page"], r["row_index"], r["confirmed"], r["basis"])
            for r in out["covered_leases"]] == [
        ("- Kiralama işlemlerinden borçlar", 100, 5, "d2", True, "decomposition_leaf")]
    borc = compute_olcum(parse_statement(_ir_doc(parent)), load_all()["tkbb_current"]).screens["borc"]
    assert (borc.numerator, borc.value_pct) == (Decimal(200), Decimal("20.00"))
