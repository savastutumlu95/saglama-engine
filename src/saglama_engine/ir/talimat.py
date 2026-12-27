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
    # money lent to a related party on which the note itself says interest runs («diğer alacaklar»; the form has no line for them:
    # AYEN Not 4 p. 29, VESTL Not 7 p. 44; AMBIGUITIES 19, since 24.12.2026)
    "faizli_alacak": "varlik",
    # a liability line of the statement's own face without a name that says what it is, and without a note (TTRAK
    # 30.09.2026 p. 4 «Kısa vadeli yükümlülükler»; decision of 24.12.2026)
    "adsiz_yukumluluk": "borc",
    # what a note names as loans, other payables, cash or investments inside the balance sheet's assets and liabilities held for
    # sale, which the form has no line for (GUBRF Not 3 p. 19, ARCLK Not 14 p. 35; decision of 24.12.2026)
    "satis_amacli_borc": "borc",
    "satis_amacli_varlik": "varlik",
    # interest the company owes to somebody else, inside trade payables and by the row's own name (EKGYO 30.09.2026 Not 6 p. 24: the
    # contractors' share of the interest on their own money; decision of 24.12.2026)
    "ticari_borctaki_faiz": "borc",
    # the third quarter's own negative amount of an income line, which makes the
    # nine months show less than the half year did: put back into the upper bound
    # and into its denominator (rulesets/tkbb_current.yaml donem_ici_netlesme)
    "donem_ici_netlesme": "gelir",
}

# what comes off the proven lower end although the loans around it are priced: nobody can say which row holds it
# (``murabaha_alindi``: the note says a murabaha was taken on some day and prints no balance for the balance sheet's own: a repayment plan is no
# printed balance, so it leaves the lower end only; TUPRS Not 6 p. 21; decision of 24.12.2026 11:25)
ALT_DUSUMLER = ("oransiz_kredi", "faizsiz_kredi", "murabaha", "murabaha_alindi", "katilim_bankasi", "faizsiz_banka", "katilim_kredisi")


def belge_icin(ticker: str, sha256: str | None) -> Any:
    """The instruction filed for this document. In this repository there is none."""
    return None


def uygulama_eksigi(ticker: str, sha256: str | None, tablo: Any, dipnot: Any) -> str | None:
    """Asked only for a document that has an instruction, so never here."""
    raise TalimatHatasi("no reading instruction is part of this repository")


def kanit_denetimi(t: Any, bantlar: Any = None, durum: str | None = None) -> list[str]:
    """Asked only for a document that has an instruction, so never here."""
    raise TalimatHatasi("no reading instruction is part of this repository")
