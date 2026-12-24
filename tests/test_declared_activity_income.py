"""24.12.2026: income the company declares in table B of its own form, and the label (engine/beyan_siniri.py faaliyet_geliri_baglar)."""

from __future__ import annotations
from dataclasses import dataclass
from decimal import Decimal
import pytest
from saglama_engine.engine import beyan_siniri as B


@dataclass(frozen=True)
class Ekran:
    screen_id: str
    alt: str
    ust: str
    threshold_pct: Decimal = Decimal("5")
    okuma_tam: bool = True

    @property
    def lower_pct_effective(self) -> Decimal:
        return Decimal(self.alt)

    @property
    def value_pct(self) -> Decimal:
        return Decimal(self.ust)


@dataclass(frozen=True)
class Olcum:
    status: str
    screens: dict
    certainty: str = "kesin"
    beyana_bagli_screens: tuple = ()
    faaliyet_geliri: dict | None = None


def olcum(alt: str, ust: str, status: str = "uygun", **k) -> Olcum:
    return Olcum(status, {"gelir": Ekran("mahzurlu_gelir", alt, ust, **k)})


def form(b: str, e: str, evet: bool = False, period: str = "2026/6A") -> dict:
    return {"period": period, "faaliyet": {"q1": "EVET" if evet else "HAYIR"},
            "tables": {"B": {"rows": [{"label": "1)", "value": b}, {"label": "2)", "value": "0"}]}, "E": {"rows": [{"label": "1) Hasılat", "value": e}]}}}


def test_the_label_depends_on_the_declaration_when_the_sum_passes_the_threshold():
    o = B.faaliyet_geliri_baglar(olcum("0.89", "2.82"), form("4.710", "100.000"))
    assert (o.status, o.certainty, o.beyana_bagli_screens) == ("beyana_bagli", "beyana_bagli", ("mahzurlu_gelir",))
    assert o.faaliyet_geliri == {"pay_pct": 4.71, "alt_pct": 5.6, "ust_pct": 7.53, "period": "2026/6A"}
    assert o.screens == olcum("0.89", "2.82").screens   # no measured figure moves


@pytest.mark.parametrize("o,f", [
    (olcum("0.94", "3.34"), form("1.160", "100.000")),                      # 3,34 + 1,16 stays inside
    (olcum("0.00", "4.00"), form("1.000", "100.000")),                      # exactly 5,00 is not over the threshold
    (olcum("1.18", "1.26"), form("26.490", "100.000", evet=True)),          # «Evet»: the activity guard holds it (SOKM)
    (olcum("0.89", "2.82", status="degil"), form("4.710", "100.000")),      # never a better or another open label
    (olcum("0.89", "2.82", status="beyana_bagli"), form("4.710", "100.000")),
    (olcum("0.89", "2.82", okuma_tam=False), form("4.710", "100.000")),     # a reading that is not complete states no result
    (olcum("0.89", "2.82"), form("0", "100.000")),
    (olcum("0.89", "2.82"), form("4,71", "100.000")),                       # a cell that is not a plain number proves nothing
    (olcum("0.89", "2.82"), None),
])
def test_everything_else_stays(o, f):
    assert B.faaliyet_geliri_baglar(o, f) == o
