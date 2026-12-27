"""Düzeltme günlüğü: geri çekme ve notlar, kaynak bütünlüğüyle korunur.

Eksik günlük eski boş-günlük sözleşmesini korur. Mevcut fakat geçersiz günlük
yayını durdurur: bir geri çekme satırı sessizce atlanarak eski ölçüm yeniden
yayımlanamaz. ``kanit.file`` boru hattı köküne göre bağıl bir yoldur; belge
baytları SHA-256 ile doğrulanır, depo dışına çıkan yollar reddedilir.

``date`` yalnız günlüğün tarihli kaydını süzer. Kaynak belgenin yayın veya
indirilme zamanını ispatlamaz; bunlar ayrıca ölçümün kaynak zincirinde gerekir.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

ACTIONS = ("olcum_geri_cekildi", "not")
# The first sentence of a note's timeline row (engine/export.py). A note without ``baslik`` is headed «Düzeltme
# notu.»; ``baslik`` names another heading for a note that corrects nothing (release 1o, 11.11.2026: KRVGD's open
# note reports a verified reading that the record does not show yet). Closed list: the web translates each heading
# (web lib/i18n/motor.ts DUZELTME_CUMLELERI) and marks the row as a note (web lib/hisseView.ts).
NOT_BASLIKLARI = {"kayit_notu": "Kayıt notu."}
_REPO_ROOT = Path(__file__).resolve().parents[4]


def not_basi(entry: dict[str, Any]) -> str:
    """The first sentence of the timeline row for a log entry."""
    if entry["action"] == "olcum_geri_cekildi":
        return "Ölçüm ihtiyaten geri çekildi."
    return NOT_BASLIKLARI.get(entry.get("baslik"), "Düzeltme notu.")


class CorrectionIntegrityError(ValueError):
    """A present correction log cannot safely control publication."""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise CorrectionIntegrityError(f"duplicate JSON key: {key!r}")
        obj[key] = value
    return obj


def _invalid_constant(value: str) -> Any:
    raise CorrectionIntegrityError(f"non-finite JSON constant: {value}")


def _text(obj: dict[str, Any], key: str, where: str) -> str:
    value = obj.get(key)
    if not isinstance(value, str) or not value.strip():
        raise CorrectionIntegrityError(f"{where}.{key}: nonempty string required")
    return value


def _iso_date(value: Any, where: str) -> date:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise CorrectionIntegrityError(f"{where}: canonical ISO date required")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise CorrectionIntegrityError(f"{where}: invalid calendar date") from exc


def _verify_evidence(evidence: Any, repo_root: Path, where: str) -> None:
    if not isinstance(evidence, dict):
        raise CorrectionIntegrityError(f"{where}: object required")
    filename = _text(evidence, "file", where)
    claimed = evidence.get("sha256")
    if not isinstance(claimed, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", claimed):
        raise CorrectionIntegrityError(f"{where}.sha256: complete SHA-256 required")
    relative = PurePosixPath(filename)
    if (relative.is_absolute() or ".." in relative.parts or "\\" in filename
            or ":" in filename or "\x00" in filename or str(relative) != filename):
        raise CorrectionIntegrityError(f"{where}.file: canonical relative path required")
    root = repo_root.resolve()
    pipeline_root = root / "saglama" / "pipeline"
    try:
        source = (pipeline_root / filename).resolve(strict=True)
        if not source.is_relative_to(root) or not source.is_relative_to(pipeline_root):
            raise CorrectionIntegrityError(f"{where}.file: evidence escapes pipeline/repository root")
        if not source.is_file():
            raise CorrectionIntegrityError(f"{where}.file: regular evidence file required")
        content = source.read_bytes()
    except (OSError, RuntimeError) as exc:
        raise CorrectionIntegrityError(f"{where}.file: evidence unavailable: {filename}") from exc
    if not content or hashlib.sha256(content).hexdigest() != claimed.lower():
        raise CorrectionIntegrityError(f"{where}.sha256: evidence byte hash mismatch")
    if "pages" in evidence:
        pages = evidence["pages"]
        if (not isinstance(pages, list) or not pages
                or any(type(page) is not int or page < 1 for page in pages)
                or len(pages) != len(set(pages))):
            raise CorrectionIntegrityError(f"{where}.pages: unique positive page integers required")


SCREENS = ("gelir", "varlik", "borc")


def _verify_published_figure(figure: Any, where: str) -> None:
    """``yayimlanan``: the measurement a correction announces (screen, period
    label and upper bound in percent), checked against the export below."""
    if not isinstance(figure, dict) or set(figure) != {"ekran", "donem", "ust_sinir_pct"}:
        raise CorrectionIntegrityError(f"{where}: ekran, donem and ust_sinir_pct required")
    if figure["ekran"] not in SCREENS:
        raise CorrectionIntegrityError(f"{where}.ekran: unknown screen")
    _text(figure, "donem", where)
    value = figure["ust_sinir_pct"]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100:
        raise CorrectionIntegrityError(f"{where}.ust_sinir_pct: percentage required")


def _verify_purification(move: Any, where: str) -> None:
    """``arindirma`` (release 1k, 06.11.2026; 1j check #8): the record's purification rate before and after the
    publication this entry announces, in percent, read from the exports before and after it. The home page ranks a
    purification-rate change from these two figures, not from the closing line's wording (web lib/sonDuzeltmeler.ts).
    Optional; when present both figures are required and they differ."""
    if not isinstance(move, dict) or set(move) != {"once_pct", "sonra_pct"}:
        raise CorrectionIntegrityError(f"{where}: once_pct and sonra_pct required")
    for key in ("once_pct", "sonra_pct"):
        value = move[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100:
            raise CorrectionIntegrityError(f"{where}.{key}: percentage required")
    if round(float(move["once_pct"]), 2) == round(float(move["sonra_pct"]), 2):
        raise CorrectionIntegrityError(f"{where}: the rate does not move")


_DONEM = re.compile(r"(\d{4})/(?:([369])A|(Yıllık)|(?:\d{2}-)?(\d{2}))")


def donem_sonu(label: Any) -> tuple[int, int] | None:
    """(year, month) at which a period label ends: 2026/6A -> (2026, 6),
    2025/Yıllık -> (2025, 12), 2026/09 (``derive_period_label`` for a month that
    is no quarter end) and 2026/04-09 (``special_year_label``) -> (2026, 9). None for anything else (never guessed)."""
    m = _DONEM.fullmatch(str(label or "").strip())
    if not m:
        return None
    year = int(m.group(1))
    if m.group(2):
        return (year, int(m.group(2)))
    if m.group(3):
        return (year, 12)
    month = int(m.group(4))
    return (year, month) if 1 <= month <= 12 else None


def ayni_donem(a: Any, b: Any) -> bool:
    """The same period under two labels: a special fiscal year's «2026/06» of an entry written before 24.12.2026 is the
    page's «2026/04-06» today (``special_year_label``). A calendar label (2026/9A) equals only itself."""
    ay = re.compile(r"(\d{4})/(?:\d{2}-)?(\d{2})")
    x, y = ay.fullmatch(str(a or "")), ay.fullmatch(str(b or ""))
    return a == b or bool(x and y and x.groups() == y.groups() and ("-" in str(a)) != ("-" in str(b)))


def names_its_period(entry: dict[str, Any], donem: str) -> bool:
    """The entry's public text says which period it corrects: its summary or
    its closing line carries the period label («2026/6A»)."""
    return any(donem in str(entry.get(key) or "") for key in ("ozet", "kapanis"))


def _gun(iso: str) -> str:
    return ".".join(reversed(str(iso).split("-")))


def published_figure_mismatches(entries: list[dict[str, Any]],
                                measurements: dict[str, dict[str, Any]]) -> list[str]:
    """The entries whose announced figure (``yayimlanan``) the export does not
    publish. A correction note must never go out beside a measurement it does
    not describe: the 16.10.2026 notes describe parses that live in the
    git-ignored data folder, and an export run without them (or with the stale
    16.09 files) would print a dated note about a figure the page does not show.
    ``measurements``: ticker -> the exported «olcum» block.

    A newer period (04.11.2026 rule, release integration): when the record now
    shows a LATER period than the one the entry announces (a verified refresh
    moved it, e.g. 2026/6A -> 2026/9A), the entry is history. It stays in the log,
    because it corrects what was published for its own period, and it does not
    stop the export, provided its text names that period (``names_its_period``).
    The same period with another figure, an older period, an unreadable label or
    a text that does not name its period still stops the export. So does a note on a record without any measurement, unless
    the measurement was withdrawn on purpose and the note is closed.

    Corrected again on the same statement (26.12.2026): a closed entry whose figure a LATER dated entry of the same company and
    period corrects is history, when that later entry announces what the export publishes and the older one carries a closing
    line with the later date. The reader finds both, each with its day."""
    out: list[str] = []
    # a measurement withdrawn on purpose (an open «olcum_geri_cekildi») leaves its closed notes as history (YUNSA, 24.12.2026)
    geri = set(retraction_reasons(entries))
    for e in entries:
        figure = e.get("yayimlanan")
        if not isinstance(figure, dict):
            continue
        olcum = measurements.get(e["ticker"])
        if not olcum and e.get("status") == "kapandi" and e["ticker"] in geri and names_its_period(e, str(figure.get("donem"))):
            continue
        if not olcum:
            out.append(f"{e['ticker']} {e['date']}: the note announces {figure}, the export publishes no measurement")
            continue
        ayni = ayni_donem(olcum.get("period"), figure["donem"])
        if not ayni:
            announced, shown = donem_sonu(figure["donem"]), donem_sonu(olcum.get("period"))
            if announced is not None and shown is not None and shown > announced \
                    and names_its_period(e, figure["donem"]):
                continue
        ratio = (olcum.get("ratios") or {}).get(figure["ekran"]) or {}
        upper = ratio.get("upper_pct", ratio.get("value_pct"))
        if ayni and e.get("status") == "kapandi" and any(
                y["ticker"] == e["ticker"] and y["date"] > e["date"] and ayni_donem((y.get("yayimlanan") or {}).get("donem"), figure["donem"])
                and _gun(y["date"]) in str(e.get("kapanis") or "") for y in entries if isinstance(y.get("yayimlanan"), dict)):
            continue                    # the later entry is held to the published figure in its own turn of this loop
        if not ayni or upper is None \
                or round(float(upper), 2) != round(float(figure["ust_sinir_pct"]), 2):
            out.append(f"{e['ticker']} {e['date']}: the note announces {figure['ekran']} "
                       f"{figure['ust_sinir_pct']} for {figure['donem']}, the export publishes "
                       f"{upper} for {olcum.get('period')}")
    return out


def load_corrections(
    curated_dir: Path, *, as_of: date | None = None, repo_root: Path | None = None,
) -> list[dict[str, Any]]:
    """Validate the whole present log, then select known-by-date records.

    Invalid future rows still fail integrity; valid future rows are not exposed
    or used for retractions. A future requested date cannot reveal future rows.
    Original entry dictionaries (including additive fields) are returned intact.
    """
    today = datetime.now(timezone.utc).date()
    if as_of is not None and type(as_of) is not date:
        raise CorrectionIntegrityError("as_of: date required")
    cutoff = min(as_of or today, today)
    path = curated_dir / "duzeltmeler.json"
    # A missing path is legacy-empty; dangling links, devices and inaccessible
    # parents are present/configuration failures, never an empty correction log.
    try:
        path.lstat()
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise CorrectionIntegrityError(f"correction log inaccessible: {path}") from exc
    if not path.is_file():
        raise CorrectionIntegrityError(f"correction log requires a regular file: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object,
                          parse_constant=_invalid_constant)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise CorrectionIntegrityError(f"correction log unreadable: {path}") from exc
    # Retained additive values also cross the public UTF-8 JSON boundary. JSON
    # escape sequences may contain lone surrogates, and 1e10000 overflows float
    # without invoking parse_constant; reject both before any export/PIT work.
    try:
        json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (UnicodeError, ValueError) as exc:
        raise CorrectionIntegrityError("correction log is not finite UTF-8 JSON") from exc
    if not isinstance(data, dict) or data.get("dataset") != "duzeltmeler":
        raise CorrectionIntegrityError("correction log: duzeltmeler dataset object required")
    entries = data.get("entries")
    if not isinstance(entries, list):
        raise CorrectionIntegrityError("correction log.entries: list required")
    if "built_at" in data:
        _iso_date(data["built_at"], "correction log.built_at")
    root = repo_root if repo_root is not None else _REPO_ROOT
    out: list[dict[str, Any]] = []
    for index, entry in enumerate(entries):
        where = f"correction log.entries[{index}]"
        if not isinstance(entry, dict):
            raise CorrectionIntegrityError(f"{where}: object required")
        ticker = _text(entry, "ticker", where)
        if not re.fullmatch(r"[A-Z0-9]{2,12}", ticker):
            raise CorrectionIntegrityError(f"{where}.ticker: uppercase exchange ticker required")
        action = _text(entry, "action", where)
        if action not in ACTIONS:
            raise CorrectionIntegrityError(f"{where}.action: unknown correction action")
        for key in ("status", "ozet", "gerekce"):
            _text(entry, key, where)
        if "baslik" in entry and (not isinstance(entry["baslik"], str) or entry["baslik"] not in NOT_BASLIKLARI
                                  or action != "not"):
            raise CorrectionIntegrityError(f"{where}.baslik: a note's heading must be one of {sorted(NOT_BASLIKLARI)}")
        effective_date = _iso_date(entry.get("date"), f"{where}.date")
        _verify_evidence(entry.get("kanit"), root, f"{where}.kanit")
        if "yayimlanan" in entry:
            _verify_published_figure(entry["yayimlanan"], f"{where}.yayimlanan")
        if "arindirma" in entry:
            _verify_purification(entry["arindirma"], f"{where}.arindirma")
        if "geri_cekme_sonu" in entry and (action != "olcum_geri_cekildi" or entry["status"] == "acik"
                                           or _iso_date(entry["geri_cekme_sonu"], f"{where}.geri_cekme_sonu") <= effective_date):
            raise CorrectionIntegrityError(f"{where}.geri_cekme_sonu: only on a closed withdrawal, and after its own date")
        if effective_date <= cutoff:
            out.append(entry)
    return out


def geri_cekme_araliklari(entries: list[dict[str, Any]]) -> dict[str, list[tuple[str, str]]]:
    """ticker -> the spans [withdrawn, measured again) in which its measurement was off the site (24.12.2026).

    The store records a run at every export, a withdrawn measurement's too. Those runs were never on a page, so the
    page's history must not call them «Önceki ölçüm» (TMPOL: three lines with the very ratio the withdrawal calls
    wrong). The span's end is the entry's own field ``geri_cekme_sonu``; an entry closed before the field existed has
    none, and its page keeps the lines it already shows."""
    out: dict[str, list[tuple[str, str]]] = {}
    for e in entries:
        if e["action"] == "olcum_geri_cekildi" and e.get("geri_cekme_sonu"):
            out.setdefault(e["ticker"], []).append((e["date"], e["geri_cekme_sonu"]))
    return out


def _tr_tarih(iso: str) -> str:
    """2026-09-05 -> 05.09.2026 (metin içinde Türkçe tarih biçimi)."""
    parts = str(iso)[:10].split("-")
    return ".".join(reversed(parts)) if len(parts) == 3 else str(iso)


def retraction_reasons(entries: list[dict[str, Any]]) -> dict[str, str]:
    """ticker -> olcum_durum.detail metni (yalnız geri çekilenler)."""
    return {
        e["ticker"]: f"Ölçüm {_tr_tarih(e['date'])} tarihinde ihtiyaten geri çekildi. {e['ozet'] or e['gerekce']}"
        for e in entries
        if e.get("action") == "olcum_geri_cekildi" and e.get("status") not in ("geri_alindi", "kapandi")
    }


def notes_by_ticker(entries: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for e in entries:
        out.setdefault(e["ticker"], []).append(e)
    return out


def contract_block(entries: list[dict[str, Any]], built_at: str) -> dict[str, Any]:
    return {"built_at": built_at, "entries": entries}
