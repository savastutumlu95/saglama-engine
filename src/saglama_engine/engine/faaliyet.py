"""Faaliyet eleği bekçisi (activity-screen guard), 04.11.2026.

tkbb_current.yaml puts the Standart 1.2 list under ``activity_exclusions``
(«oran öncesi mutlak elekler»): the activity screen comes BEFORE the three
ratios. The engine measures only the ratios (engine/screens.py); the only
activity evidence it ever had was the company's own KAFİF answers (the four
yes/no questions, read into ``beyan.faaliyet``), and those fed the period call
(engine/cagri.py), never the record's headline. A record without a form could
therefore show «Üç oran eşik içinde» with no activity evidence at all, and a
record whose statement prints casino revenue (NTHOL 2026/6A p.69) would show it
as well.

This module gives the export three things, behind the owner's one switch
``faaliyet_kaniti_sarti`` in ``curated/kayit_kurallari.json`` (default true):

* :func:`kafif_cevap_seti`: the company's KAFİF activity answers, only when all
  four questions carry a readable EVET/HAYIR (a partial set is no evidence).
* :func:`load_notlar`: ``curated/faaliyet_notlari.json``, an explicit, sourced
  activity note read from the company's own statement (URL, sha256, page and the
  quoted words; never an amount). A malformed row stops the run.
* :func:`satirlari_tara`: lines of the measured statement (the same PDF bytes
  the parser read, sha256-checked) that resemble an activity the ruleset lists,
  by the lexicon ``rulesets/faaliyet_kalemleri.yaml``; every category quotes the
  ruleset verbatim, or the lexicon does not load.

:func:`faaliyet_blogu` then decides the record's additive ``olcum.faaliyet``
block. Only the two ratio-only positive headlines (``uygun``, ``yakin``) are
held; the status itself, the ratios, the certainty, the PIT rows, the
divergence and the period call are never touched. The block is written only
where it applies, so every other record (and its page date) stays as it was:

* ``faaliyet_isareti``: a statement line or an adverse curated note shows an
  activity the ruleset lists. A flag is not a ruling: it stops the ratio-only
  headline and leaves the line, with its page, to a human reader.
* ``faaliyet_beyani_yok``: neither a full KAFİF answer set nor a sourced
  activity note exists.

A full KAFİF answer set with an EVET answer is evidence and is left as it is
(Rehber 3.2 revenue such as tobacco retail is counted inside the 5 % income
ratio, and Rehber 1.A lets financing methods in the articles stand); the run
report lists those records for the owner.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import subprocess
import tempfile
import unicodedata
import zipfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Iterable, Mapping

import yaml

from .errors import EngineError, RulesetError

LEXICON_FILE = "faaliyet_kalemleri.yaml"
NOTLAR_FILE = "faaliyet_notlari.json"
SART_ANAHTARI = "faaliyet_kaniti_sarti"

SORULAR = ("q1", "q2", "q3", "q4")
# the ratio-only headlines that claim the ratios pass («Üç oran eşik içinde», «Eşiğe yakın»)
TUTULAN_DURUMLAR = ("uygun", "yakin")

DURUM_ISARET = "faaliyet_isareti"
DURUM_BEYAN_YOK = "faaliyet_beyani_yok"
DURUMLAR = (DURUM_ISARET, DURUM_BEYAN_YOK)

SINIF_GELIR = "gelir_satiri"
SINIF_TANIM = "faaliyet_tanimi"

NOT_SONUCLARI = ("aykiri_faaliyet", "aykiri_faaliyet_gorulmedi")
_NOT_ALANLARI = ("ticker", "period_end", "sonuc", "alinti", "sayfa", "kaynak_url", "sha256", "okundu")
_SHA = re.compile(r"[0-9a-f]{64}")
_TUTAR_SIL = re.compile(r"\(?[-–]?\d[\d.,]*\)?")
_SATIR_SINIRI = 240


def _ws(s: str) -> str:
    return " ".join(str(s).split())


def tr_kucuk(s: str) -> str:
    """Turkish lower case: «I» is «ı» and «İ» is «i» (Python's ``lower`` gives
    «i» and «i̇»). NFC first, so a decomposed «ş» from a PDF text layer matches."""
    s = unicodedata.normalize("NFC", s)
    return s.replace("I", "ı").replace("İ", "i").lower()


# --------------------------------------------------------------------------- #
# lexicon
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Kategori:
    id: str
    alinti: str          # the ruleset's own words, verbatim
    kaynak: str          # clause label
    kalip: tuple[re.Pattern[str], ...]
    yalniz_tanim: tuple[re.Pattern[str], ...]
    haric: tuple[str, ...]

    def eslesir(self, metinler: Iterable[str], sinif: str) -> bool:
        metinler = tuple(metinler)
        if any(h in m for h in self.haric for m in metinler):
            return False
        kaliplar = self.kalip + (self.yalniz_tanim if sinif == SINIF_TANIM else ())
        return any(p.search(m) for p in kaliplar for m in metinler)


@dataclass(frozen=True)
class Sozluk:
    version: int
    kategoriler: tuple[Kategori, ...]
    gelir_sozcugu: re.Pattern[str]
    tutar: re.Pattern[str]
    tanim_ipucu: re.Pattern[str]
    izleyen_satir: int
    path: str

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(k.id for k in self.kategoriler)


def is_faaliyet_sozlugu(raw: Any) -> bool:
    """A rulesets-dir YAML that is the activity lexicon, not a ruleset (the
    publication audit validates it as rule data, like the note lexicon)."""
    return isinstance(raw, dict) and raw.get("dataset") == "faaliyet_kalemleri" and "screens" not in raw


def _ruleset_metinleri(ruleset: Any) -> list[str]:
    raw = getattr(ruleset, "raw", None) or {}
    block = raw.get("activity_exclusions") or {}
    texts = [_ws((block.get("quote") or {}).get("text") or "")]
    texts += [_ws(n) for n in block.get("notes") or [] if isinstance(n, str)]
    return [t for t in texts if t]


def load_sozluk(rulesets_dir: Path, ruleset: Any) -> Sozluk:
    """Load ``faaliyet_kalemleri.yaml`` next to the rulesets. Every category's
    ``alinti`` must be found verbatim in ``activity_exclusions`` (its Standart
    1.2 quote or one of its notes): a category the ruleset does not list cannot
    load. A missing or broken lexicon is a hard error (never a silent pass)."""
    path = Path(rulesets_dir) / LEXICON_FILE
    if not path.is_file():
        raise RulesetError(f"{LEXICON_FILE} missing under {rulesets_dir}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise RulesetError(f"{LEXICON_FILE}: unreadable ({exc})") from exc
    if not isinstance(data, dict) or data.get("dataset") != "faaliyet_kalemleri":
        raise RulesetError(f"{LEXICON_FILE}: not the faaliyet_kalemleri dataset")
    sources = _ruleset_metinleri(ruleset)
    if not sources:
        raise RulesetError(f"{LEXICON_FILE}: the ruleset has no activity_exclusions quote to check against")
    cats: list[Kategori] = []
    seen: set[str] = set()
    for row in data.get("kategoriler") or []:
        cid = str((row or {}).get("id") or "")
        alinti = _ws((row or {}).get("alinti") or "")
        if not re.fullmatch(r"[a-z_]+", cid) or cid in seen:
            raise RulesetError(f"{LEXICON_FILE}: bad or repeated category id {cid!r}")
        seen.add(cid)
        if not alinti or not any(alinti in s for s in sources):
            raise RulesetError(
                f"{LEXICON_FILE}: category {cid!r} quotes {alinti!r}, which tkbb_current.yaml "
                "activity_exclusions does not contain verbatim")
        try:
            kalip = tuple(re.compile(p) for p in row.get("kalip") or [])
            tanim = tuple(re.compile(p) for p in row.get("yalniz_tanim") or [])
        except re.error as exc:
            raise RulesetError(f"{LEXICON_FILE}: category {cid!r} pattern does not compile ({exc})") from exc
        if not kalip and not tanim:
            raise RulesetError(f"{LEXICON_FILE}: category {cid!r} has no pattern")
        haric = tuple(tr_kucuk(str(h)) for h in row.get("haric") or [])
        cats.append(Kategori(cid, alinti, str(row.get("kaynak") or ""), kalip, tanim, haric))
    if not cats:
        raise RulesetError(f"{LEXICON_FILE}: no categories")
    sinif = data.get("satir_siniflari") or {}
    gelir = sinif.get("gelir_satiri") or {}
    tanim = sinif.get("faaliyet_tanimi") or {}
    try:
        return Sozluk(
            version=int(data.get("version") or 0),
            kategoriler=tuple(cats),
            gelir_sozcugu=re.compile(str(gelir["gelir_sozcugu"])),
            tutar=re.compile(str(gelir["tutar"])),
            tanim_ipucu=re.compile(str(tanim["ipucu"])),
            izleyen_satir=int(tanim.get("izleyen_satir", 1)),
            path=str(path),
        )
    except (KeyError, TypeError, ValueError, re.error) as exc:
        raise RulesetError(f"{LEXICON_FILE}: satir_siniflari incomplete ({exc})") from exc


# --------------------------------------------------------------------------- #
# the statement scan
# --------------------------------------------------------------------------- #
def etiket(satir: str) -> str:
    """The words of a statement line without its amounts (what the site may
    quote: a public number needs two blind readers, a label does not)."""
    out = _ws(_TUTAR_SIL.sub(" ", satir)).strip(" .:;-–")
    if len(out) <= _SATIR_SINIRI:
        return out
    return out[:_SATIR_SINIRI].rsplit(" ", 1)[0].rstrip(" ,;:") + " …"


def satirlari_tara(sayfalar: list[str], sozluk: Sozluk) -> list[dict[str, Any]]:
    """Lines resembling a listed activity, page by page (1-based).

    * ``gelir_satiri``: the line names income (gelir/satış/hasılat …) and prints
      a thousands-grouped amount, e.g. «Şans oyunları işletmeciliği gelirleri
      11.541.821» (NTHOL 2026/6A p.69).
    * ``faaliyet_tanimi``: the company describing its own business («faaliyet
      konusu», «faaliyet göstermektedir» …), read with the next line, e.g.
      «ana faaliyet konusu … bira ve malt üretimi» (TBORG 2026/6A p.11).
    """
    out: list[dict[str, Any]] = []
    seen: set[tuple[int, str, str]] = set()
    for no, sayfa in enumerate(sayfalar, start=1):
        satirlar = [_ws(s) for s in sayfa.splitlines()]
        satirlar = [s for s in satirlar if s]
        for i, satir in enumerate(satirlar):
            tr = tr_kucuk(satir)
            siniflar: list[tuple[str, str]] = []
            if sozluk.gelir_sozcugu.search(tr) and sozluk.tutar.search(satir):
                siniflar.append((SINIF_GELIR, satir))
            if sozluk.tanim_ipucu.search(tr) or sozluk.tanim_ipucu.search(satir.lower()):
                ek = " ".join(satirlar[i + 1: i + 1 + sozluk.izleyen_satir])
                siniflar.append((SINIF_TANIM, _ws(f"{satir} {ek}")))
            for sinif, metin in siniflar:
                metinler = (tr_kucuk(metin), metin.lower())
                for kat in sozluk.kategoriler:
                    if not kat.eslesir(metinler, sinif):
                        continue
                    key = (no, kat.id, metin)
                    if key in seen:
                        continue
                    seen.add(key)
                    out.append({"kategori": kat.id, "alinti": kat.alinti, "kaynak": kat.kaynak,
                                "sinif": sinif, "sayfa": no, "satir": metin[:_SATIR_SINIRI],
                                "etiket": etiket(metin)})
    return out


_METIN_ONBELLEK: dict[str, list[str] | None] = {}


def pdf_sayfalari(pdf: Path) -> list[str] | None:
    """Pages of a PDF's text layer (poppler ``pdftotext -layout``, the parser's
    own documented fallback), or None when poppler is missing or reads nothing."""
    exe = shutil.which("pdftotext")
    if exe is None:
        return None
    try:
        run = subprocess.run([exe, "-layout", "-enc", "UTF-8", str(pdf), "-"],
                             capture_output=True, timeout=180)
    except (OSError, subprocess.SubprocessError):
        return None
    if run.returncode != 0:
        return None
    text = run.stdout.decode("utf-8", errors="replace")
    if not text.strip():
        return None
    return text.split("\f")


def _pdf_govdesi(body: bytes) -> bytes | None:
    """The PDF in ``body``: from its «%PDF-» header when that header sits in the
    first kilobyte (CLEBI's ZIP members carry a Java serialisation envelope before
    it), else None."""
    i = body.find(b"%PDF-", 0, 1024)
    return body[i:] if i >= 0 else None


def belgeyi_tara(raw_ir: Path, ticker: str, source: Mapping[str, Any],
                 sozluk: Sozluk) -> tuple[list[dict[str, Any]] | None, str | None]:
    """Scan the measured document: ``raw_ir/<TICKER>/<file>``, only when its
    bytes are the sha256 the measurement cites. Returns (flags, None) or
    (None, reason) when the document cannot be scanned (reported, never guessed)."""
    name = str(source.get("file") or "")
    want = str(source.get("sha256") or "")
    if not name or not _SHA.fullmatch(want):
        return None, "kaynakta dosya adı ya da sha256 yok"
    path = Path(raw_ir) / ticker / name
    if not path.is_file():
        return None, f"arşivde yok: {ticker}/{name}"
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != want:
        return None, f"arşivdeki dosyanın sha256'sı ölçümün kaynağıyla aynı değil: {name}"
    # the bytes decide, not the file name («192.aspx» can be a PDF): a PDF, or the
    # PDF members of a ZIP the company published (each flag then names its member)
    parcalar: list[tuple[str | None, bytes]] = []
    # a ZIP first: a stored (uncompressed) member puts «%PDF-» in the ZIP's first kilobyte
    if zipfile.is_zipfile(io.BytesIO(data)):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for info in sorted(z.infolist(), key=lambda i: i.filename):
                if info.is_dir():
                    continue
                body = _pdf_govdesi(z.read(info))
                if body is not None:
                    parcalar.append((info.filename, body))
        if not parcalar:
            return None, f"ZIP içinde PDF yok: {name}"
    elif _pdf_govdesi(data) is not None:
        parcalar.append((None, _pdf_govdesi(data)))
    else:
        return None, f"PDF ya da ZIP değil: {name}"
    out: list[dict[str, Any]] = []
    for uye, body in parcalar:
        key = hashlib.sha256(body).hexdigest()
        if key not in _METIN_ONBELLEK:
            with tempfile.TemporaryDirectory() as tmp:
                gecici = Path(tmp) / "belge.pdf"
                gecici.write_bytes(body)
                _METIN_ONBELLEK[key] = pdf_sayfalari(gecici)
        sayfalar = _METIN_ONBELLEK[key]
        if sayfalar is None:
            return None, f"metin katmanı okunamadı (pdftotext): {name}" + (f" / {uye}" if uye else "")
        for f in satirlari_tara(sayfalar, sozluk):
            out.append({**f, "belge": uye} if uye else f)
    return out, None


# --------------------------------------------------------------------------- #
# evidence: KAFİF answers and curated notes
# --------------------------------------------------------------------------- #
def kafif_cevap_seti(faaliyet: Mapping[str, Any] | None) -> dict[str, str] | None:
    """The four KAFİF activity answers when every one reads EVET or HAYIR;
    otherwise None (a partial or unreadable set is no evidence)."""
    if not isinstance(faaliyet, Mapping):
        return None
    out: dict[str, str] = {}
    for q in SORULAR:
        # the same reading as the period call (engine/cagri.py): «Hayır».upper() == «HAYIR»
        v = str(faaliyet.get(q) or "").strip().upper()
        if v.startswith("EVET"):
            out[q] = "EVET"
        elif v.startswith("HAYIR"):
            out[q] = "HAYIR"
        else:
            return None
    return out


def load_notlar(curated_dir: Path, kategori_ids: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
    """``curated/faaliyet_notlari.json``: {"notlar": [row, ...]}, rows keyed by
    ticker. Each row is read from the company's OWN statement: ``kaynak_url``
    (https), ``sha256`` of that document, ``period_end``, ``sayfa``, ``alinti``
    (its words, no amount), ``okundu`` (date read) and ``sonuc``
    (``aykiri_faaliyet`` with a lexicon ``kategori``, or
    ``aykiri_faaliyet_gorulmedi``). Absent file = no notes; any malformed row is
    a hard error, so a typo can never turn into evidence."""
    path = Path(curated_dir) / NOTLAR_FILE
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise EngineError(f"{NOTLAR_FILE}: unreadable ({exc})") from exc
    ids = set(kategori_ids)
    out: dict[str, list[dict[str, Any]]] = {}
    for row in (data.get("notlar") if isinstance(data, dict) else None) or []:
        if not isinstance(row, dict):
            raise EngineError(f"{NOTLAR_FILE}: row is not an object: {row!r}")
        missing = [k for k in _NOT_ALANLARI if row.get(k) in (None, "")]
        if missing:
            raise EngineError(f"{NOTLAR_FILE}: row {row.get('ticker')!r} lacks {missing}")
        t = str(row["ticker"]).upper()
        if not re.fullmatch(r"[A-Z0-9]{3,6}", t):
            raise EngineError(f"{NOTLAR_FILE}: bad ticker {row['ticker']!r}")
        if row["sonuc"] not in NOT_SONUCLARI:
            raise EngineError(f"{NOTLAR_FILE}: {t} sonuc must be one of {NOT_SONUCLARI}")
        if row["sonuc"] == "aykiri_faaliyet" and row.get("kategori") not in ids:
            raise EngineError(f"{NOTLAR_FILE}: {t} needs a kategori from {LEXICON_FILE} ({sorted(ids)})")
        if not str(row["kaynak_url"]).startswith("https://"):
            raise EngineError(f"{NOTLAR_FILE}: {t} kaynak_url must be an https link to the company's document")
        if not _SHA.fullmatch(str(row["sha256"])):
            raise EngineError(f"{NOTLAR_FILE}: {t} sha256 must be 64 lowercase hex characters")
        if not isinstance(row["sayfa"], int) or isinstance(row["sayfa"], bool) or row["sayfa"] < 1:
            raise EngineError(f"{NOTLAR_FILE}: {t} sayfa must be a page number")
        if re.search(r"\d{1,3}(?:[.,]\d{3})+", str(row["alinti"])):
            raise EngineError(f"{NOTLAR_FILE}: {t} alinti quotes an amount; notes carry words, never figures")
        for k in ("period_end", "okundu"):
            try:
                date.fromisoformat(str(row[k]))
            except ValueError as exc:
                raise EngineError(f"{NOTLAR_FILE}: {t} {k} is not an ISO date") from exc
        out.setdefault(t, []).append({**row, "ticker": t})
    return out


# --------------------------------------------------------------------------- #
# the decision
# --------------------------------------------------------------------------- #
def _site_isareti(f: Mapping[str, Any]) -> dict[str, Any]:
    out = {"kategori": f["kategori"], "alinti": f["alinti"], "kaynak": f["kaynak"],
           "sinif": f["sinif"], "sayfa": f["sayfa"], "etiket": f["etiket"]}
    if f.get("belge"):
        out["belge"] = f["belge"]   # the ZIP member the page belongs to
    return out


def faaliyet_blogu(
    status: str,
    *,
    cevaplar: Mapping[str, str] | None,
    notlar: list[dict[str, Any]] | None,
    isaretler: list[dict[str, Any]] | None,
    period_end: str,
    sozluk: Sozluk,
) -> dict[str, Any] | None:
    """The additive ``olcum.faaliyet`` block of one record, or None when the
    record's headline stands as it is. Only ``uygun`` and ``yakin`` are held."""
    if status not in TUTULAN_DURUMLAR:
        return None
    gecerli = [n for n in notlar or [] if str(n.get("period_end")) == period_end]
    by_id = {k.id: k for k in sozluk.kategoriler}
    flags = [_site_isareti(f) for f in isaretler or []]
    for n in gecerli:
        if n["sonuc"] == "aykiri_faaliyet":
            kat = by_id[n["kategori"]]
            flags.append({"kategori": kat.id, "alinti": kat.alinti, "kaynak": kat.kaynak,
                          "sinif": "kayitli_not", "sayfa": n["sayfa"], "etiket": etiket(str(n["alinti"]))})
    if flags:
        return {"durum": DURUM_ISARET, "isaretler": flags}
    if cevaplar is not None or gecerli:
        return None
    return {"durum": DURUM_BEYAN_YOK}
