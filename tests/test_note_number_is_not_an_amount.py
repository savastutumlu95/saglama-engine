"""0.4.15: a bare note number followed by a nil cell is a dipnot reference, and
legacy parses that published the note number as the amount are repaired to the
factual nil (0) at the engine boundary, with the repair noted."""

from saglama_engine.engine import statements as st
from saglama_engine.ir import parse as parser


def test_double_dash_after_bare_note_number_is_a_dipnot_ref():
    dipnot, amounts, warning = parser.interpret_values(["18", "--", "11.778.822"])
    assert dipnot == "18"
    assert amounts == [0, 11778822]
    assert warning is None


def test_single_dash_variants_still_work():
    for nil in ("-", "–", "—", "−"):
        dipnot, amounts, _ = parser.interpret_values(["7", nil, "123.456"])
        assert dipnot == "7" and amounts == [0, 123456]


def test_repair_zeroes_note_number_published_as_amount():
    items = {
        "esas_faaliyetlerden_diger_gelirler": {
            "value": 18, "page": 5, "caption_text": "Esas faaliyetlerden diğer gelirler",
            "raw_values": ["18", "--", "11.778.822"], "dipnot_ref": None,
        },
        "finansman_gelirleri": {
            "value": 1798148, "page": 5, "caption_text": "Finansman gelirleri",
            "raw_values": ["20", "1.798.148", "756.462"], "dipnot_ref": "20",
        },
        "kv_borclanmalar": {  # a real 44 with a formatted next cell stays
            "value": 44, "page": 4, "caption_text": "Kısa vadeli borçlanmalar",
            "raw_values": ["44", "12.000"], "dipnot_ref": None,
        },
    }
    repaired, fixed = st._repair_note_number_amounts(items)
    assert fixed == ["esas_faaliyetlerden_diger_gelirler"]
    assert repaired["esas_faaliyetlerden_diger_gelirler"]["value"] == 0
    assert repaired["esas_faaliyetlerden_diger_gelirler"]["dipnot_ref"] == "18"
    assert repaired["finansman_gelirleri"]["value"] == 1798148
    assert repaired["kv_borclanmalar"]["value"] == 44
    # input untouched
    assert items["esas_faaliyetlerden_diger_gelirler"]["value"] == 18


def test_repair_is_conservative_when_value_differs_from_note_number():
    items = {"finansman_gelirleri": {"value": 811255, "raw_values": ["811.255", "-"],
                                     "dipnot_ref": None}}
    repaired, fixed = st._repair_note_number_amounts(items)
    assert fixed == [] and repaired["finansman_gelirleri"]["value"] == 811255
