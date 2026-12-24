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

Release 1p (11.11.2026), extended: the same rule reaches a row's footnote and the correction log's quote of a
fund row, so no fund manager's name is printed there either. A footnote that is itself a fund label («IRP - <manager>
Portföy Yönetimi A.Ş. Agro … Fonu») prints as a label; in a footnote that is a sentence, each manager's name («<name>
Portföy», with a following «Yönetimi A.Ş.») is left out and marked «[…]», the way a quotation marks an omission, so the
reader sees that the company's text was shortened. In a log entry, a quoted fund row «<manager's short name>- KOD
<amount>» (s. N) of a fund whose code the record's own rows print keeps «[…]- KOD <amount>».

Release 1q (11.11.2026, after a review): a record page names no fund manager, by
construction. In a footnote sentence every portfolio management company's name («… Portföy», «… Portföy Yönetimi
A.Ş.») prints as «[…]», whatever it stands for, exactly as in 1p; it prints as written only in a role on a closed list
(``ACIK_ROLLER``). Today the list has one entry: the author of a valuation or expert report («… Portföy Yönetimi A.Ş.
tarafından 15 Aralık 2025 tarihinde hazırlanmış değerleme raporuna göre», GENIL). A second role is one more entry with
its own test, never a looser pattern.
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


# 24.12.2026 (UCAYM p28): the manager printed once more after the fund, with the fund's ISIN («… Fonu (<manager> Portföy
# Yönetimi A.Ş., TRY…)»), and the one row whose manager a reading instruction left out («portföy şirketi … Serbest Fon»): the
# seven rows print alike, so that none of them stands out
_YONETICI_AYRACI = re.compile(r"(?P<fon>Fon(?:u|ı)?)\s*\([^()]*Portf[öo]y[^()]*\)")
_ADSIZ = re.compile(r"portföy şirketi\s+(?P<ad>[A-ZÇĞİÖŞÜ].*Fon)")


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
    if not etiket or not re.search(r"[Pp]ortf[öo]y", etiket):
        return etiket
    m = _ADSIZ.fullmatch(etiket)
    if m:
        return m.group("ad") + "u"
    etiket = _YONETICI_AYRACI.sub(r"\g<fon>", etiket)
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
    """Apply :func:`fon_etiketi` to every note row label of an ``olcum`` block, :func:`dipnot_metni` to every row
    footnote (release 1p), and the same replacements to every text of the block that quotes such a label or footnote
    (numerator notes). Returns the new block and the texts it changed (printed -> shown)."""
    if not olcum:
        return olcum, {}
    acc: dict[str, str] = {}
    _satir_etiketleri(olcum, acc)
    for eski, yeni in _dipnot_eslemesi(olcum).items():
        acc.setdefault(eski, yeni)
    if not acc:
        return olcum, {}
    eslem = sorted(acc.items(), key=lambda kv: -len(kv[0]))   # longest first: a label inside a longer one
    return _degistir(olcum, eslem), acc


# --------------------------------------------------------------------------------------------- release 1p: footnotes
_ATLANAN = "[…]"
_CUMLE = re.compile(r"[.:;!?](?:\s|$)")
_BUYUK = r"[A-ZÇĞİÖŞÜ][0-9A-Za-zÇĞİÖŞÜçğıöşü&'’+-]*"
# in a sentence a manager's name is a proper name: one to five capitalised words (a «ve» may join two), right before
# «Portföy»; no word crosses a sentence end (a label's pattern, _YONETICI, would take «TL tutarındaki … oluşmaktadır.
# İstanbul» as the name)
_YONETICI_CUMLEDE = re.compile(
    r"(?<![0-9A-Za-zÇĞİÖŞÜçğıöşü])(?P<ad>" + _BUYUK + r"(?:\s+(?:ve\s+)?" + _BUYUK + r"){0,4})"
    r"\s+Portf[öo]y(?![a-zçğıöşü])(?:\s+Y[öo]netim(?:i)?\s+A\.?\s?[ŞS]\.?)?"
)


# release 1q: the closed list of roles in which a portfolio management company's name prints in a footnote sentence.
# Each entry: (role, what must follow the name). A new role is a new entry with its own test, never a looser pattern.
_AYLAR = "Ocak|Şubat|Mart|Nisan|Mayıs|Haziran|Temmuz|Ağustos|Eylül|Ekim|Kasım|Aralık"
ACIK_ROLLER: tuple[tuple[str, re.Pattern[str]], ...] = (
    # the author of a valuation or expert report, dated: «… tarafından 15 Aralık 2025 tarihinde hazırlanmış değerleme
    # raporuna göre» (GENIL, two footnotes)
    ("degerleme_raporu_yazari", re.compile(
        r"\s+tarafından\s+\d{1,2}\s+(?:" + _AYLAR + r")\s+\d{4}\s+tarihinde\s+hazırlanmış\s+(?:değerleme|ekspertiz)\s+"
        r"rapor(?:u|una|unda|unu)(?![0-9A-Za-zÇĞİÖŞÜçğıöşü])")),
)


def _rolde_yazilir(m: re.Match[str]) -> str:
    """A portfolio management company's name in a sentence: as written in a role on :data:`ACIK_ROLLER`, else «[…]»."""
    return m.group(0) if any(desen.match(m.string, m.end()) for _, desen in ACIK_ROLLER) else _ATLANAN


def dipnot_metni(metin: str) -> str:
    """The text a page prints for a row's footnote: unchanged unless it names a fund manager («… Portföy …»). A
    footnote that is a fund label prints as :func:`fon_etiketi` prints the label; in a sentence each portfolio
    management company's name is replaced by «[…]» (adjacent omissions «[…], […]» print once), except in a role on the
    closed list :data:`ACIK_ROLLER` (release 1q)."""
    if not metin or not (_YONETICI.search(metin) or _YONETICI_CUMLEDE.search(metin)):
        return metin
    kisa = re.sub(r"A\.?\s?[ŞS]\.", "", metin)
    m = _YONETICI.search(metin)
    once = metin[: m.start("ad")] if m else ""
    # a label: no sentence, and nothing but a fund code before the manager's name («IRP - <manager> Portföy … Fonu»)
    if m and not _CUMLE.search(kisa) and (not once.strip() or _KOD_BASTA.fullmatch(once)):
        etiket = fon_etiketi(metin)
        if etiket != metin and not _YONETICI.search(etiket):
            return etiket
    out = _YONETICI_CUMLEDE.sub(_rolde_yazilir, metin)
    return re.sub(re.escape(_ATLANAN) + r"(?:\s*,\s*" + re.escape(_ATLANAN) + r")+", _ATLANAN, out)


def _dipnot_eslemesi(olcum: Any) -> dict[str, str]:
    acc: dict[str, str] = {}
    _dipnotlar(olcum, acc)
    return acc


def _dipnotlar(o: Any, acc: dict[str, str]) -> None:
    if isinstance(o, dict):
        for k, v in o.items():
            if k == "rows" and isinstance(v, list):
                for r in v:
                    if isinstance(r, dict) and isinstance(r.get("footnote"), str):
                        yeni = dipnot_metni(r["footnote"])
                        if yeni != r["footnote"]:
                            acc[r["footnote"]] = yeni
            _dipnotlar(v, acc)
    elif isinstance(o, list):
        for v in o:
            _dipnotlar(v, acc)


_FON_ALINTISI = re.compile(r"«(?P<ad>[^«»]*?\S)\s*[-–]\s*(?P<kod>[A-Z0-9]{3})(?P<son>\s+[\d.,]+»\s*\(s\.\s*\d+\))")


def fon_kodlari(degisen: dict[str, str]) -> set[str]:
    """The fund codes a record's rows print after the rule («KOD - Fon adı» or «KOD»)."""
    return {m.group(1) for v in degisen.values() for m in [re.match(r"^([A-Z0-9]{3})(?: - |$)", v)] if m}


def log_metni(metin: str, kodlar: set[str]) -> str:
    """A correction-log text as the site prints it: a quoted fund row «<manager's short name>- KOD <amount>» (s. N)
    whose code is one the record's own rows print keeps «[…]- KOD <amount>»; everything else is unchanged."""
    if not metin or not kodlar:
        return metin
    return _FON_ALINTISI.sub(lambda m: f"«{_ATLANAN}- {m.group('kod')}{m.group('son')}" if m.group("kod") in kodlar
                             else m.group(0), metin)


def log_girdisi(girdi: dict[str, Any], kodlar: set[str]) -> dict[str, Any]:
    """A log entry for the site's pages: its three texts through :func:`log_metni`; every other field as written."""
    yeni = {k: (log_metni(v, kodlar) if k in ("ozet", "gerekce", "kapanis") and isinstance(v, str) else v)
            for k, v in girdi.items()}
    return yeni if yeni != girdi else girdi

