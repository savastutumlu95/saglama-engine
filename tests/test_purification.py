"""Arındırma tests — the T5 canon example must reproduce to the kuruş."""

from __future__ import annotations
from decimal import Decimal
from pathlib import Path
import pytest
from saglama_engine.engine import compute_olcum, load_all, load_statement
from saglama_engine.engine.arindirma import arindirma_block, temettu_arindirma_tutari

EXEMPLAR = Path(__file__).resolve().parents[1] / "tests" / "data" / "OTKAR_2024-06-30.json"


def test_canon_example_500_shares():
    """Web strings canon: 500 × 2,40 ₺ = 1.200,00 ₺ × %1,9 = 22,80 ₺."""
    assert temettu_arindirma_tutari(Decimal("1200"), Decimal("1.9")) == Decimal("22.80")


def test_rounding_half_up_to_kurus():
    # 100 × %0,125 = 0,125 -> 0,13 (yarım yukarı)
    assert temettu_arindirma_tutari(100, "0.125") == Decimal("0.13")


def test_negative_inputs_rejected():
    with pytest.raises(ValueError):
        temettu_arindirma_tutari(-1, 1)
    with pytest.raises(ValueError):
        temettu_arindirma_tutari(1, -1)


def test_block_from_olcum_carries_gelir_pct_and_ihtiyat_note():
    rs = load_all()["tkbb_current"]
    o = compute_olcum(load_statement(EXEMPLAR), rs)
    block = arindirma_block(o)
    # 24.12.2026: ends a point or more apart are both given, and «biraz üzerinde» stands nowhere
    assert block == {"oran_pct": 4.37, "alt_pct": float(o.screens["gelir"].lower_pct_effective), "method": "temettu", "note": block["note"]}
    assert "brüt temettü × mahzurlu gelir oranı" in block["note"]
    assert "3.6.1" in block["note"]
    # OTKAR gelir screen is bounded -> the ihtiyat sentence must appear (T5)
    assert "biraz" not in block["note"] and "arasında; farkı, rapordan niteliği anlaşılamayan gelir satırları yapıyor." in block["note"]


def test_block_without_olcum_is_null_not_fabricated():
    block = arindirma_block(None)
    assert block["oran_pct"] is None
    assert block["method"] == "temettu"
    assert "hesaplanmadı" in block["note"]
