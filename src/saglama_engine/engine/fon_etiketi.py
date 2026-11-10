"""The printed label of a fund row: the fund's code and the fund's own name, never the managing company's name.

Release 1o (11.11.2026), one display rule for all: wherever a record prints a fund row read from a company's
notes, the label shows the fund's code and the fund's own name without the company that manages the fund, for every
fund manager alike. A fund's code and name identify it; the manager's name is not needed to read a balance-sheet line.

What is left out: the words of the manager's name, up to and including «Portföy», and a following «Yönetimi A.Ş.» or
«Yönetim A.Ş.» when printed. The code comes first when the row prints one («KOD - Fon adı»). A label without
«Portföy», or one whose «Portföy» is not preceded by a name (e.g. «Portföy yönetim ücretleri»), or one where nothing
names a fund after it, is printed unchanged.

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
_KOD_ON = re.compile(r"^\s*[-–]?\s*(?P<kod>[A-Z0-9]{3})\s*[-–]\s*\(?\s*")        # «KKT - (…» / «KKT - …»
_KOD_SON = re.compile(r"\s*[-–]\s*(?P<kod>[A-Z0-9]{3})\s*$")                     # «… - PUR»
_KOD_PARANTEZ = re.compile(r"\s*\((?P<kod>[A-Z0-9]{3})\)\s*$")                   # «… (PUR)»
_BOS_KOD_SON = re.compile(r"\s*[-–]\s*$")                                        # «… - » (no code printed)


def _bolum(s: str) -> str:
    """One « / »-separated part of a label."""
    m = _YONETICI.search(s)
    if not m:
        return s
    kalan = s[m.end():]
    ad = re.sub(r"^[\s\-–]+", "", kalan)
    # something must name a fund after the manager's words, starting like a name
    if not ad or not re.match(r"[A-ZÇĞİÖŞÜ0-9]", ad):
        return s
    on = s[: m.start("ad")]
    kod = None
    mk = _KOD_ON.match(on)
    if mk:
        kod = mk.group("kod")
        on = ""
    else:
        on = re.sub(r"^\s*[-–]\s*$", "", on)              # a list dash alone before the manager
        if on.strip() in ("(", "- (", "-("):
            on = ""
    for desen in (_KOD_SON, _KOD_PARANTEZ):
        ms = desen.search(ad)
        if ms and kod is None:
            kod = ms.group("kod")
            ad = ad[: ms.start()]
            break
    ad = _BOS_KOD_SON.sub("", ad)
    if kod and on == "" and ad.endswith(")") and ad.count(")") > ad.count("("):
        ad = ad[:-1]                                       # «KKT - (… Fonu)»: the closing parenthesis of the code's group
    ad = ad.strip()
    if not ad:
        return s
    return f"{on}{kod} - {ad}" if kod else f"{on}{ad}"


def fon_etiketi(etiket: str) -> str:
    """The label a page prints for a row: unchanged unless it names a fund's managing company (see the module)."""
    if not etiket or not re.search(r"Portf[öo]y", etiket):
        return etiket
    return " / ".join(_bolum(p) for p in etiket.split(" / "))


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
