"""The printed label of a fund row: the fund's code and the fund's own name, never the managing company's name.

Release 1o (11.11.2026), one display rule for all: wherever a record prints a fund row read from a company's
notes, the label shows the fund's code and the fund's own name without the company that manages the fund, for every
fund manager alike. A fund's code and name identify it; the manager's name is not needed to read a balance-sheet line.

What is left out: the words of the manager's name, up to and including «Portföy», and a following «Yönetimi A.Ş.» or
«Yönetim A.Ş.» when printed. The code comes first when the row prints one («KOD - Fon adı»), wherever in the label it
stands. A label read from a table with several text columns («<manager's short name>- KOD / <manager> Portföy <fund>»)
prints the same «KOD - Fon adı»: the other columns repeat the manager or name a distributor, and the row sits under its
caption anyway. A label without «Portföy», or one whose «Portföy» is not preceded by a name (e.g. «Portföy yönetim
ücretleri»), or one where nothing names a fund after it, is printed unchanged.

Display only: the measurement reads the label as printed (the lexicon classifies the row by its full words, so a
participation bank's portfolio company still decides the row's class) and this module runs after it, in the export
(engine/export.py), on the company row's ``olcum`` block. It changes strings only; no number is touched.
"""
from __future__ import annotations

import re
from typing import Any

_KELIME = r"[0-9A-Za-zÇĞİÖŞÜçğıöşü&.'’+-]+"
# the manager's name: one to five words, the first capitalised, right before «Portföy»
_YONETICI = re.compile(
    r"(?P<on>^|(?<=[\s(/]))"
    r"(?P<ad>[A-ZÇĞİÖŞÜ0-9][0-9A-Za-zÇĞİÖŞÜçğıöşü&.'’+-]*(?:\s+" + _KELIME + r"){0,4}?)"
    r"\s+Portf[öo]y(?![a-zçğıöşü])"
    r"(?:\s+Y[öo]netim(?:i)?\s+A\.?\s?[ŞS]\.?)?"
)
# a fund's code: three letters or digits at a part's edge, beside a dash or in parentheses
_KOD_SONDA = re.compile(r"\s*[-–]\s*(?P<kod>[A-Z0-9]{3})\s*$")                    # «… - PUR», «… -PVK», «…- KKT»
_KOD_BASTA = re.compile(r"^\s*[-–]?\s*(?P<kod>[A-Z0-9]{3})\s*[-–]\s*\(?\s*")      # «KKT - (…», «KKT - …»
_KOD_PARANTEZ = re.compile(r"\s*\((?P<kod>[A-Z0-9]{3})\)\s*$")                   # «… (PUR)»


def _kod(parca: str) -> str | None:
    for desen in (_KOD_SONDA, _KOD_PARANTEZ, _KOD_BASTA):
        m = desen.search(parca)
        if m:
            return m.group("kod")
    return None


def _fon_adi(parca: str) -> tuple[str, str | None] | None:
    """(the fund's own name, a code printed in the same part) when this part names a fund after its manager."""
    m = _YONETICI.search(parca)
    if not m:
        return None
    ad = re.sub(r"^[\s\-–]+", "", parca[m.end():])
    if not ad or not re.match(r"[A-ZÇĞİÖŞÜ0-9]", ad) or _KOD_SONDA.fullmatch(" -" + ad):
        return None                                          # nothing, or only a code, after the manager's words
    kod = None
    for desen in (_KOD_SONDA, _KOD_PARANTEZ):
        ms = desen.search(ad)
        if ms:
            kod, ad = ms.group("kod"), ad[: ms.start()]
            break
    mb = _KOD_BASTA.match(parca[: m.start("ad")])
    if mb:
        kod = kod or mb.group("kod")
        if ad.endswith(")") and ad.count(")") > ad.count("("):
            ad = ad[:-1]                                     # «KKT - (… Fonu)»: the code group's closing parenthesis
    ad = re.sub(r"\s*[-–]\s*$", "", ad).strip()           # an empty code slot «… Fonu - »
    return (ad, kod) if ad else None


def fon_etiketi(etiket: str) -> str:
    """The label a page prints for a row: unchanged unless it names a fund under its managing company; then the fund's
    code (when printed anywhere in the label) and the fund's own name, «KOD - Fon adı». The label's other parts (a
    column that repeats the manager's short name beside the code, a distributor, a parent caption) are not printed."""
    if not etiket or not re.search(r"Portf[öo]y", etiket):
        return etiket
    parcalar = etiket.split(" / ")
    for i in range(len(parcalar) - 1, -1, -1):
        bulunan = _fon_adi(parcalar[i])
        if bulunan:
            ad, kod = bulunan
            if kod is None:
                kod = next((k for k in (_kod(p) for p in parcalar) if k), None)
            return f"{kod} - {ad}" if kod else ad
    # a row that prints only the manager and the fund's code (no fund name): the code alone
    for parca in parcalar:
        m = _YONETICI.search(parca)
        if m:
            yalniz_kod = _KOD_SONDA.fullmatch(" -" + re.sub(r"^[\s\-–]+", "", parca[m.end():]))
            if yalniz_kod:
                return yalniz_kod.group("kod")
    return etiket


def _satir_etiketleri(o: Any, acc: dict[str, str]) -> None:
    if isinstance(o, dict):
        for k, v in o.items():
            if k == "rows" and isinstance(v, list):
                for r in v:
                    if isinstance(r, dict) and isinstance(r.get("label"), str):
                        yeni = fon_etiketi(r["label"])
                        if yeni != r["label"]:
                            acc[r["label"]] = yeni
            _satir_etiketleri(v, acc)
    elif isinstance(o, list):
        for v in o:
            _satir_etiketleri(v, acc)


def _degistir(o: Any, eslem: list[tuple[str, str]]) -> Any:
    if isinstance(o, dict):
        return {k: _degistir(v, eslem) for k, v in o.items()}
    if isinstance(o, list):
        return [_degistir(v, eslem) for v in o]
    if isinstance(o, str):
        for eski, yeni in eslem:
            if eski in o:
                o = o.replace(eski, yeni)
        return o
    return o


def fon_etiketlerini_uygula(olcum: dict[str, Any] | None) -> tuple[dict[str, Any] | None, dict[str, str]]:
    """Apply :func:`fon_etiketi` to every note row label of an ``olcum`` block, and to every text of the block that
    quotes such a label (numerator notes). Returns the new block and the labels it changed (printed -> shown)."""
    if not olcum:
        return olcum, {}
    acc: dict[str, str] = {}
    _satir_etiketleri(olcum, acc)
    if not acc:
        return olcum, {}
    eslem = sorted(acc.items(), key=lambda kv: -len(kv[0]))   # longest first: a label inside a longer one
    return _degistir(olcum, eslem), acc
