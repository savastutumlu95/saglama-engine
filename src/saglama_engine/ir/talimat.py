"""Reading instructions: the part the engine needs.

A reading instruction says where an amount stands in one document whose layout the
PDF reader's rules miss: the page, the printed line and the column, never the amount.
Two AI readings made apart from each other and an AI adjudicator are its cross-check.
Instructions belong to the PDF reader, which is not in this repository; the README says
why. What they read is in the statements and notes here, marked ``talimat``.

Here are the rules an instruction may name, word for word, and what the publication gate
calls. No instruction file is published, so the gate finds none for a document.
"""
from __future__ import annotations

from typing import Any


class TalimatHatasi(ValueError):
    """An instruction file cannot be read safely (malformed): the run stops."""


# amounts the statement itself names as interest (or as debt to a financing
# institution) outside the lines the KAFİF form lists: undecided, upper bound only
# (rulesets/tkbb_current.yaml ``form_disi_kalemler``; decision of 23.12.2026)
EK_KURALLAR = {
    "hasilat_ici_faiz": "gelir",             # an interest line of its own inside revenue
    "celisen_dipnot": "gelir",               # a note states more of an income than the line that should hold it
    "finansman_kurulusuna_borc": "borc",     # trade payables owed to financing or leasing institutions
    "faizli_ticari_borc": "borc",            # trade payables that bear written interest
    # trade payables to a related party the statement pays interest to, without saying for
    # which debt, and whose other debts cannot carry it (decision of 24.12.2026, CMBTN)
    "faizi_sahipsiz_ticari_borc": "borc",
    "imtiyaz_varligi": "varlik",             # the asset that earns a concession contract's interest line
    # the third quarter's own negative amount of an income line, which makes the
    # nine months show less than the half year did: put back into the upper bound
    # and into its denominator (rulesets/tkbb_current.yaml donem_ici_netlesme)
    "donem_ici_netlesme": "gelir",
}


def belge_icin(ticker: str, sha256: str | None) -> Any:
    """The instruction filed for this document. In this repository there is none."""
    return None


def uygulama_eksigi(ticker: str, sha256: str | None, tablo: Any, dipnot: Any) -> str | None:
    """Asked only for a document that has an instruction, so never here."""
    raise TalimatHatasi("no reading instruction is part of this repository")


def kanit_denetimi(t: Any, bantlar: Any = None, durum: str | None = None) -> list[str]:
    """Asked only for a document that has an instruction, so never here."""
    raise TalimatHatasi("no reading instruction is part of this repository")
