"""Offline tests for the IR PDF parser building blocks.

The full-PDF path is exercised against the real fetched reports in the
hand-check step; these tests pin the deterministic text-level machinery:
Turkish normalization, amount parsing, dipnot detection, caption matching,
and the never-guess rules.
"""

from __future__ import annotations
from saglama_engine.ir.parse import interpret_values, norm, parse_amount, _match_caption


def test_norm_turkish_composed_and_decomposed():
    assert norm("FİNANSMAN GELİRLERİ") == "finansman gelirleri"
    assert norm("Kısa Vadeli Borçlanmalar") == "kisa vadeli borclanmalar"
    # decomposed İ (I + combining dot above) — common pdfplumber output
    assert norm("FİNANSAL YATIRIMLAR") == "finansal yatirimlar"
    assert norm("Özkaynak Yöntemiyle Değerlenen Yatırımlar") == \
        "ozkaynak yontemiyle degerlenen yatirimlar"


def test_parse_amount_turkish_formats():
    assert parse_amount("1.234.567") == 1_234_567
    assert parse_amount("(1.234)") == -1_234
    assert parse_amount("-") == 0
    assert parse_amount("–") == 0
    assert parse_amount("1.234,56") == 1234.56
    assert parse_amount("12") == 12
    assert parse_amount("abc") is None
    assert parse_amount("31.03.2026") is None  # date-like: not 3-digit groups


def test_interpret_values_dipnot_detection():
    dipnot, amounts, warn = interpret_values(["5", "1.234.567", "890.123"])
    assert dipnot == "5"
    assert amounts == [1_234_567, 890_123]
    assert warn is None
    # no dipnot: first token already a formatted amount
    dipnot2, amounts2, _ = interpret_values(["1.234.567", "890.123"])
    assert dipnot2 is None
    assert amounts2 == [1_234_567, 890_123]
    # dash value after dipnot
    dipnot3, amounts3, _ = interpret_values(["7", "-", "123.456"])
    assert dipnot3 == "7"
    assert amounts3 == [0, 123_456]


def test_interpret_values_ambiguity_is_reported_not_guessed():
    # two small bare integers: cannot tell dipnot from value -> warning
    _, amounts, warn = interpret_values(["45", "38"])
    assert amounts == [45, 38]  # kept as values (nothing dropped silently)
    assert warn is not None and "ambigu" in warn


def test_caption_matching_is_section_aware():
    taken: set[str] = set()
    m1 = _match_caption("finansal yatirimlar", "bilanco", "donen", taken)
    assert m1 is not None and m1.code == "finansal_yatirimlar_donen"
    m2 = _match_caption("finansal yatirimlar", "bilanco", "duran", taken)
    assert m2 is not None and m2.code == "finansal_yatirimlar_duran"
    # "uzun vadeli borclanmalar" must NOT match inside kısa vadeli section
    m3 = _match_caption("uzun vadeli borclanmalar", "bilanco", "kv", taken)
    assert m3 is None
    m4 = _match_caption("uzun vadeli borclanmalarin kisa vadeli kisimlari",
                        "bilanco", "kv", taken)
    assert m4 is not None and m4.code == "uv_borclanmalarin_kv_kisimlari"


def test_caption_matching_income_statement():
    taken: set[str] = set()
    assert _match_caption("hasilat", "gelir", None, taken).code == "hasilat"
    assert _match_caption("finansman gelirleri", "gelir", None, taken).code == \
        "finansman_gelirleri"
    # prefix match for the wrapped özkaynak caption
    long = ("ozkaynak yontemiyle degerlenen yatirimlarin karlarindan "
            "(zararlarindan) paylar")
    assert _match_caption(long, "gelir", None, taken).code == \
        "ozkaynak_yontemi_kz_paylari"
    # gider lines never match gelir codes
    assert _match_caption("finansman giderleri", "gelir", None, taken) is None
    # already-taken codes are not re-matched (first-match-wins)
    assert _match_caption("hasilat", "gelir", None, {"hasilat"}) is None
