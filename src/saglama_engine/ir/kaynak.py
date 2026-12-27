"""Where a statement's source document came from, and how the record names it.

Until 4 Nov 2026 the engine gave every IR-parser source the label
«<T> finansal rapor <date> (şirket IR sitesi)», whatever its URL. A review
found that this would be false for a copy read elsewhere, before any such copy was
published under it. The label now follows the document's provenance, and every source carries the kind (``kaynak_turu``):

``kap``         the archive manifest entry is tagged ``source: "kap.org.tr"`` (written
                when the file is archived), or the document's URL, its
                final URL or the URL of a file it was derived from is on
                kap.org.tr (or the old kap.gov.tr). Label
                «<T> finansal rapor <date> (KAP bildirimi <no>)», with the
                disclosure number when the manifest note or the URL states exactly
                one number; otherwise «… (KAP bildirimi)».
``ir``          the document's URL (for a file derived from other files: every
                parent's URL) is on the company's own surface as the target book
                (``ir/targets.yaml``) records it for that ticker: the host of one of
                the row's URLs, or a host under the same registrable domain unless
                that domain is a shared hosting platform. Label
                «<T> finansal rapor <date> (şirket IR sitesi)», as before.
``bilinmiyor``  anything else: no URL, a host the book does not tie to the
                company, a ticker the book does not list. This fails closed: the
                label «<T> finansal rapor <date>» names no publisher and never says
                «şirket IR sitesi».

KAP evidence always wins: a KAP copy is never presented as the company's site.
A kind already recorded on a source can only make it more cautious
(``kap`` > ``bilinmiyor`` > ``ir``), never less. A hand-built (curated) statement
keeps its curator's label; its «(şirket IR sitesi)» wording counts as the
curator's claim unless KAP evidence contradicts it, and a contradiction refuses
the statement (engine/statements.py).

The site export keeps a company-site record exactly as before: ``kaynak_turu``
and the manifest evidence are written only for ``kap`` and ``bilinmiyor``
records (``site_kaynagi``). An absent ``kaynak_turu`` in the site JSON therefore
means ``ir``; every record exported before this change was a company-site record.

``python -m saglama_engine.ir.kaynak denetle --site <dir>`` checks an exported
site for the false label (a KAP document named «şirket IR sitesi») and lists the
KAP-sourced records for the release notes; ``--kap-yok`` also fails when any
KAP-sourced record is present (a release made with the switch off).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

IR = "ir"
KAP = "kap"
BILINMIYOR = "bilinmiyor"
KAYNAK_TURLERI = (IR, KAP, BILINMIYOR)
# caution order: a recorded kind may raise a source's kind, never lower it
_TEMKIN = {IR: 0, BILINMIYOR: 1, KAP: 2}

IR_IBARESI = "şirket IR sitesi"
DEFAULT_TARGETS_PATH = Path(__file__).with_name("targets.yaml")

# KAP's own hosts (kap.gov.tr is its former domain)
KAP_ALANLARI = ("kap.org.tr", "kap.gov.tr")
# never a company's own surface, even when a target row lists such a URL
_ASLA_SIRKET = KAP_ALANLARI + ("mkk.com.tr", "borsaistanbul.com", "spk.gov.tr")
# registrable domains that unrelated parties share (cloud storage, CDNs, site
# builders): there, only a host listed in the ticker's row counts as the company's
PAYLASIMLI_ALANLAR = frozenset({
    "amazonaws.com", "cloudfront.net", "azureedge.net", "azurewebsites.net", "windows.net",
    "googleapis.com", "googleusercontent.com", "google.com", "appspot.com", "web.app",
    "firebaseapp.com", "vercel-storage.com", "vercel.app", "netlify.app", "pages.dev",
    "workers.dev", "r2.dev", "herokuapp.com", "github.io", "githubusercontent.com", "gitlab.io",
    "blogspot.com", "wordpress.com", "wixsite.com", "wixstatic.com", "wix.com",
    "squarespace.com", "weebly.com", "webflow.io", "site123.me", "jimdo.com", "jimdofree.com",
    "sharepoint.com", "live.com", "office.com", "dropbox.com", "dropboxusercontent.com",
    "box.com", "akamaized.net", "akamaihd.net", "fastly.net", "b-cdn.net", "cdn77.org",
    "digitaloceanspaces.com", "yandex.ru", "yandex.net", "yandex.com", "yandex.com.tr",
    "issuu.com", "scribd.com", "yumpu.com",
})
# second-level labels under a country code (aselsan.com.tr, dogusotomotiv.com.tr)
_IKINCI_DUZEY = frozenset({
    "com", "org", "net", "gov", "edu", "gen", "biz", "info", "av", "bel", "web", "tv",
    "name", "k12", "pol", "tsk", "dr", "bbs", "tel", "kep", "co", "ac",
})

# keys of the manifest evidence a parse's ``source`` may carry (ir/parse.py);
# with ``kaynak_turu`` they stay out of a company-site record's site JSON
KANIT_ALANLARI = ("kaynak", "kap_bildirim", "final_url", "derived_from")
_SITEDE_KALAN = ("kaynak", "kap_bildirim")   # written for kap/bilinmiyor records

_BILDIRIM_URL = re.compile(r"/Bildirim/(\d{4,})(?!\d)", re.IGNORECASE)
_BILDIRIM_METIN = re.compile(
    r"KAP bildirimi\s*(?:no\.?|numarası)?\s*:?\s*(\d{4,})(?!\d)", re.IGNORECASE)
_RAKAM = re.compile(r"\d{4,}")


class KaynakHatasi(ValueError):
    """The target book cannot be read, so no document can be tied to a company."""


# --------------------------------------------------------------------------- #
# hosts
# --------------------------------------------------------------------------- #
def alan_adi(url: Any) -> str:
    """Lower-case host of ``url``; "" for anything that is not an absolute URL."""
    if not isinstance(url, str) or not url.strip():
        return ""
    try:
        host = urlsplit(url.strip()).hostname
    except ValueError:
        return ""
    return (host or "").rstrip(".").lower()


def _altinda(host: str, alanlar: Iterable[str]) -> bool:
    return any(host == a or host.endswith("." + a) for a in alanlar)


def kap_alani_mi(host: str) -> bool:
    return bool(host) and _altinda(host, KAP_ALANLARI)


def kap_isareti_mi(deger: Any) -> bool:
    """A manifest provenance tag that names KAP («kap.org.tr», written when the file is archived)."""
    if not isinstance(deger, str):
        return False
    d = deger.strip().casefold()
    return d == "kap" or any(a in d for a in KAP_ALANLARI)


def kayitli_alan(host: str) -> str:
    """Registrable domain, enough for company hosts: «fs.dogusotomotiv.com.tr» ->
    «dogusotomotiv.com.tr», «cdn.aselsan.com» -> «aselsan.com»."""
    parts = host.split(".")
    if len(parts) < 2 or re.fullmatch(r"[0-9.]+", host) or ":" in host:
        return host
    if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in _IKINCI_DUZEY:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def _satir_urlleri(row: Mapping[str, Any]) -> list[str]:
    """The URL fields of a target row (ir_url, report_url, report_url_2026q1,
    faaliyet_url, extra_urls ...); never free text such as discovered_via."""
    out: list[str] = []
    for key, value in row.items():
        k = str(key)
        if (k == "url" or k.endswith("_url") or k.startswith("report_url")) and isinstance(value, str):
            out.append(value)
        elif k.endswith("_urls"):
            values = value.values() if isinstance(value, Mapping) else value if isinstance(value, list) else []
            out.extend(v for v in values if isinstance(v, str))
    return out


_KITAP: dict[tuple[str, int, int], dict[str, frozenset[str]]] = {}
_ETKIN_KITAP: Path | None = None   # set by hedef_kitabi(); None = the repository's book


@contextmanager
def hedef_kitabi(targets_path: Path | None) -> Iterator[None]:
    """Name sources against the target book at ``targets_path`` inside the block
    (the export's own ``targets_path``); ``None`` keeps the current book."""
    global _ETKIN_KITAP
    previous = _ETKIN_KITAP
    if targets_path is not None:
        _ETKIN_KITAP = Path(targets_path)
    try:
        yield
    finally:
        _ETKIN_KITAP = previous


def hedef_hostlari(targets_path: Path | None = None) -> dict[str, frozenset[str]]:
    """Ticker -> the hosts its target-book row names (KAP, MKK, BIST and SPK hosts
    removed). Raises :class:`KaynakHatasi` when the book cannot be read."""
    if targets_path is not None:
        path = Path(targets_path)
    else:
        path = _ETKIN_KITAP if _ETKIN_KITAP is not None else DEFAULT_TARGETS_PATH
    try:
        st = path.stat()
        key = (str(path.resolve()), st.st_mtime_ns, st.st_size)
    except OSError as exc:
        raise KaynakHatasi(f"target book {path} unreadable ({exc}); no document can be "
                           "tied to a company's own site") from exc
    if key not in _KITAP:
        try:
            doc = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
            raise KaynakHatasi(f"target book {path} unreadable ({exc})") from exc
        rows = doc.get("targets") if isinstance(doc, Mapping) else None
        if not isinstance(rows, Mapping):
            raise KaynakHatasi(f"target book {path} has no 'targets' mapping")
        table: dict[str, frozenset[str]] = {}
        for ticker, row in rows.items():
            if isinstance(row, Mapping):
                hosts = {alan_adi(u) for u in _satir_urlleri(row)}
                table[str(ticker).upper()] = frozenset(
                    h for h in hosts if h and not _altinda(h, _ASLA_SIRKET))
        _KITAP.clear()   # one book at a time; a changed file is read again
        _KITAP[key] = table
    return _KITAP[key]


def sirket_alani_mi(host: str, sirket: Iterable[str]) -> bool:
    """``host`` is on the company's own surface given the hosts its row names."""
    if not host or _altinda(host, _ASLA_SIRKET):
        return False
    sirket = set(sirket)
    if host in sirket:
        return True
    alan = kayitli_alan(host)
    if alan in PAYLASIMLI_ALANLAR:
        return False
    return any(kayitli_alan(s) == alan for s in sirket)


# --------------------------------------------------------------------------- #
# the kind of a source
# --------------------------------------------------------------------------- #
def _ebeveynler(source: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    parents = source.get("derived_from")
    if isinstance(parents, Mapping):
        parents = [parents]
    return [p for p in parents if isinstance(p, Mapping)] if isinstance(parents, list) else []


def ir_ibareli(label: Any) -> bool:
    """The label says «şirket IR sitesi» (any case)."""
    return isinstance(label, str) and IR_IBARESI.casefold() in label.casefold()


def en_temkinli(turler: Iterable[Any]) -> str:
    """The most cautious kind among ``turler`` (unknown values count as
    ``bilinmiyor``); ``bilinmiyor`` for an empty list."""
    sirali = [t if t in _TEMKIN else BILINMIYOR for t in turler]
    return max(sirali, key=_TEMKIN.__getitem__) if sirali else BILINMIYOR


def kap_kaniti_var(source: Mapping[str, Any]) -> bool:
    """Any sign that the document is a KAP copy: a KAP provenance tag, or a KAP
    host in the URL, the final URL or a parent's URL."""
    if kap_isareti_mi(source.get("kaynak")) or kap_isareti_mi(source.get("source")):
        return True
    urls = [source.get("url"), source.get("final_url")] + [p.get("url") for p in _ebeveynler(source)]
    return any(kap_alani_mi(alan_adi(u)) for u in urls)


def kaynak_turu(source: Mapping[str, Any], ticker: str, *, targets_path: Path | None = None,
                etiket_beyani: bool = False) -> str:
    """``kap`` | ``ir`` | ``bilinmiyor`` for one source mapping (rules: module doc).

    ``etiket_beyani``: the source belongs to a hand-built statement, whose label
    «… (şirket IR sitesi)» is the curator's claim about the document."""
    if kap_kaniti_var(source):
        turu = KAP
    else:
        sirket = hedef_hostlari(targets_path).get(str(ticker).upper(), frozenset())
        if source.get("url"):
            belge = [alan_adi(source.get("url"))]
        else:   # a file built from other files (DARDL: two company PDFs merged)
            belge = [alan_adi(p.get("url")) for p in _ebeveynler(source)]
        if belge and all(sirket_alani_mi(h, sirket) for h in belge):
            turu = IR
        elif etiket_beyani and ir_ibareli(source.get("label")):
            turu = IR
        else:
            turu = BILINMIYOR
    kayitli = source.get("kaynak_turu")
    return en_temkinli([turu, kayitli]) if kayitli is not None else turu


# --------------------------------------------------------------------------- #
# disclosure number and label
# --------------------------------------------------------------------------- #
def kap_bildirim_no(*metinler: Any) -> str | None:
    """The one KAP disclosure number the texts state («KAP bildirimi 1691928»,
    «…/tr/Bildirim/1691928»); None when there is none or more than one."""
    found: set[str] = set()
    for metin in metinler:
        if isinstance(metin, str):
            found.update(_BILDIRIM_URL.findall(metin))
            found.update(_BILDIRIM_METIN.findall(metin))
    return found.pop() if len(found) == 1 else None


def kaynak_bildirimi(source: Mapping[str, Any]) -> str | None:
    """Disclosure number of a KAP source: the recorded ``kap_bildirim``, else the
    one a disclosure-page URL states. Never guessed from a file name."""
    recorded = source.get("kap_bildirim")
    if isinstance(recorded, (str, int)) and not isinstance(recorded, bool) \
            and _RAKAM.fullmatch(str(recorded)):
        return str(recorded)
    return kap_bildirim_no(source.get("url"), source.get("final_url"))


def kaynak_etiketi(ticker: str, period_end: str, turu: str, bildirim: str | None = None) -> str:
    """The record's TR source label (web/lib/i18n/motor.ts translates each form)."""
    bas = f"{ticker} finansal rapor {period_end}"
    if turu == IR:
        return f"{bas} ({IR_IBARESI})"
    if turu == KAP:
        return f"{bas} (KAP bildirimi {bildirim})" if bildirim else f"{bas} (KAP bildirimi)"
    return bas


# --------------------------------------------------------------------------- #
# manifest evidence (ir/parse.py writes it; the engine fills it for older parses)
# --------------------------------------------------------------------------- #
def manifest_kaniti(entry: Mapping[str, Any], entries: Iterable[Any] = ()) -> dict[str, Any]:
    """Provenance evidence of one archive-manifest entry for a parse's ``source``
    mapping. Only what the manifest states; keys without a value are left out."""
    out: dict[str, Any] = {}
    url = entry.get("url")
    final = entry.get("final_url")
    if isinstance(final, str) and final and final != url:
        out["final_url"] = final
    tag = entry.get("source")
    if isinstance(tag, str) and tag.strip():
        out["kaynak"] = tag.strip()
    others = [e for e in entries if isinstance(e, Mapping)]
    raw_parents = entry.get("derived_from")
    if isinstance(raw_parents, Mapping):
        raw_parents = [raw_parents]
    parents: list[dict[str, Any]] = []
    for p in raw_parents if isinstance(raw_parents, list) else []:
        if not isinstance(p, Mapping):
            continue
        hit = next((e for e in others if e.get("file") == p.get("file")
                    and (p.get("sha256") is None or e.get("sha256") == p.get("sha256"))), None)
        parents.append({"file": p.get("file"), "sha256": p.get("sha256"),
                        "url": hit.get("url") if hit is not None else None})
    if parents:
        out["derived_from"] = parents
    urls = [url, final] + [p["url"] for p in parents]
    if kap_isareti_mi(tag) or any(kap_alani_mi(alan_adi(u)) for u in urls):
        number = kap_bildirim_no(entry.get("note"), url, final)
        if number:
            out["kap_bildirim"] = number
    return out


_MANIFESTLER: dict[str, tuple[tuple[int, int], list[Any]]] = {}


def _manifest_girdileri(path: Path) -> list[Any]:
    try:
        st = path.stat()
    except OSError:
        return []
    stamp = (st.st_mtime_ns, st.st_size)
    cached = _MANIFESTLER.get(str(path))
    if cached is None or cached[0] != stamp:
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            entries = doc.get("entries", []) if isinstance(doc, Mapping) else []
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            entries = []
        cached = (stamp, entries if isinstance(entries, list) else [])
        _MANIFESTLER[str(path)] = cached
    return cached[1]


ADRES_YOLU = Path(__file__).resolve().parents[2] / "data" / "curated" / "kaynak_adresi.json"


def adres_duzelt(source: Mapping[str, Any], ticker: str, yol: Path | None = None) -> dict[str, Any]:
    """``source`` with the address a visitor may open, where the file at the recorded one has changed since it was read (data/curated/kaynak_adresi.json;
    ENKAI 30.09.2026: the company exchanged its own copy after it was read, the record points to the KAP disclosure). The fingerprint stays that
    of the copy the program read; the earlier address stands in the curated file."""
    yol = yol or ADRES_YOLU
    out = dict(source)
    if not source.get("sha256") or not yol.is_file():
        return out
    for e in json.loads(yol.read_text(encoding="utf-8"))["entries"]:
        if e["ticker"] == str(ticker).upper() and e["sha256"] == source["sha256"]:
            if kap_alani_mi(alan_adi(e["url"])) and not re.search(rf"/Bildirim/{e.get('kap_bildirim')}$", e["url"]):
                raise KaynakHatasi(f"{yol.name} {ticker}: the address and the disclosure number differ")
            out.update(url=e["url"], **({"kaynak": "kap.org.tr", "kap_bildirim": str(e["kap_bildirim"])} if e.get("kap_bildirim") else {}))
            out.pop("final_url", None)
    return out


def manifestten_tamamla(source: Mapping[str, Any], ticker: str, raw_root: Path | None) -> dict[str, Any]:
    """``source`` with the manifest evidence of its file added for a parse written
    before the parser recorded it (``raw_root/<TICKER>/manifest.json``, entry
    matched by file name and SHA-256). Recorded keys are never replaced."""
    out = dict(source)
    name = source.get("file")
    if raw_root is None or not isinstance(name, str) or not name:
        return adres_duzelt(out, ticker)
    name = Path(name).name
    sha = source.get("sha256")
    entries = _manifest_girdileri(Path(raw_root) / str(ticker).upper() / "manifest.json")
    entry = None
    for e in entries:
        if isinstance(e, Mapping) and e.get("file") == name and (not sha or e.get("sha256") == sha):
            entry = e
    if entry is None:
        return adres_duzelt(out, ticker)
    for key, value in manifest_kaniti(entry, entries).items():
        out.setdefault(key, value)
    return adres_duzelt(out, ticker)


# --------------------------------------------------------------------------- #
# site contract
# --------------------------------------------------------------------------- #
def site_kaynagi(source: Mapping[str, Any]) -> dict[str, Any]:
    """A source as the site JSON carries it. A company-site source keeps exactly
    its earlier keys (its record page and sitemap date do not move); a KAP or
    unknown source also says ``kaynak_turu`` and, when recorded, ``kaynak`` and
    ``kap_bildirim``. ``final_url`` and ``derived_from`` stay internal."""
    out = {k: v for k, v in source.items() if k not in KANIT_ALANLARI and k != "kaynak_turu"}
    turu = source.get("kaynak_turu")
    if turu is not None and turu != IR:
        out["kaynak_turu"] = turu
        for key in _SITEDE_KALAN:
            if source.get(key) is not None:
                out[key] = source[key]
    return out


# --------------------------------------------------------------------------- #
# release check: python -m saglama_engine.ir.kaynak denetle --site DIR
# --------------------------------------------------------------------------- #
def denetle(site_dir: Path, *, kap_yok: bool = False) -> dict[str, Any]:
    """Check an exported site for false source labels; list KAP-sourced records."""
    bulgular: list[dict[str, Any]] = []
    kap_kayitlari: list[dict[str, Any]] = []
    bilinmeyen: list[dict[str, Any]] = []
    sayim = {IR: 0, KAP: 0, BILINMIYOR: 0}
    pages = sorted((Path(site_dir) / "hisse").glob("*.json"))
    if not pages:
        bulgular.append({"kod": "SITE_BOS", "dosya": str(site_dir), "aciklama": "no hisse/*.json"})
    for page in pages:
        try:
            data = json.loads(page.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            bulgular.append({"kod": "SAYFA_OKUNAMADI", "dosya": page.name, "aciklama": str(exc)})
            continue
        ticker = str(data.get("ticker") or page.stem)
        olcum = data.get("olcum") if isinstance(data.get("olcum"), Mapping) else None
        belgeler: list[Mapping[str, Any]] = []
        if olcum is not None:
            belgeler.extend(s for s in olcum.get("sources") or [] if isinstance(s, Mapping))
        for event in data.get("timeline") or []:
            src = event.get("source") if isinstance(event, Mapping) else None
            belge = src.get("belge") if isinstance(src, Mapping) else None
            if isinstance(belge, Mapping):
                belgeler.append(belge)
        for s in belgeler:
            turu = s.get("kaynak_turu")
            if turu is not None and turu not in KAYNAK_TURLERI:
                bulgular.append({"kod": "KAYNAK_TURU_GECERSIZ", "dosya": page.name, "ticker": ticker,
                                 "aciklama": f"kaynak_turu={turu!r}"})
            if ir_ibareli(s.get("label")) and (turu in (KAP, BILINMIYOR) or kap_kaniti_var(s)):
                bulgular.append({"kod": "KAP_BELGESI_IR_ETIKETLI" if turu != BILINMIYOR else
                                 "BILINMEYEN_BELGE_IR_ETIKETLI", "dosya": page.name, "ticker": ticker,
                                 "aciklama": f"{s.get('label')!r} on {s.get('url')!r}"})
        if olcum is None:
            continue
        turu = olcum.get("kaynak_turu", IR)
        if turu not in KAYNAK_TURLERI:
            continue   # reported above through its sources, or a malformed record
        if turu == IR and any(kap_kaniti_var(s) for s in olcum.get("sources") or []
                              if isinstance(s, Mapping)):
            bulgular.append({"kod": "KAP_KAYDI_ISARETSIZ", "dosya": page.name, "ticker": ticker,
                             "aciklama": "a KAP document without kaynak_turu=kap on the record"})
            turu = KAP
        sayim[turu] += 1
        first = next((s for s in olcum.get("sources") or [] if isinstance(s, Mapping)), {})
        satir = {"ticker": ticker, "period": olcum.get("period"), "period_end": olcum.get("period_end"),
                 "url": first.get("url"), "label": first.get("label")}
        if turu == KAP:
            kap_kayitlari.append({**satir, "kap_bildirim": first.get("kap_bildirim") or kaynak_bildirimi(first)})
            if kap_yok:
                bulgular.append({"kod": "KAP_KAYDI_VAR", "dosya": page.name, "ticker": ticker,
                                 "aciklama": "a KAP-sourced measurement in a release made without them"})
        elif turu == BILINMIYOR:
            bilinmeyen.append(satir)
    return {"site": str(site_dir), "kaynak_turu_sayim": sayim, "kap_kaynakli_olcumler": kap_kayitlari,
            "kaynagi_bilinmeyen_olcumler": bilinmeyen, "bulgular": bulgular, "gecti": not bulgular}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="saglama_engine.ir.kaynak",
                                 description="Source-label check of an exported site")
    sub = ap.add_subparsers(dest="komut", required=True)
    d = sub.add_parser("denetle", help="fail on a KAP document labelled «şirket IR sitesi»")
    d.add_argument("--site", required=True, help="exported site dir (holds hisse/*.json)")
    d.add_argument("--kap-yok", action="store_true",
                   help="also fail when any KAP-sourced measurement is present")
    args = ap.parse_args(argv)
    sonuc = denetle(Path(args.site), kap_yok=args.kap_yok)
    print(json.dumps(sonuc, ensure_ascii=False, indent=1))
    return 0 if sonuc["gecti"] else 1


if __name__ == "__main__":
    sys.exit(main())
