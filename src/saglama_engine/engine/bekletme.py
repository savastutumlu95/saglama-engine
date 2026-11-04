"""Yayın bekletmesi: a published screen keeps its figure until its correction is confirmed.

The 04.11.2026 fix round (red team) changed three engine rules that
apply to every record, re-parsed or not:

- ``turev_alt_sinir``: the face «Türev Araçlar» line enters the lower bound
  (``screens._face_derivatives``, class U01);
- ``kiralama_alt_satir``: lease sub-rows of a borrowing caption are found with a
  counterparty / maturity prefix, in the singular and among the leaves of an
  amount-less caption (``statements._lease_candidate_rows`` and
  ``statements.is_lease_caption``, class U02);
- ``iki_kalem``: a note row whose label joins two items is undecided
  (``dipnot.Lexicon.classify``, gelir_kalemleri v3).

A fourth kind came with the second corrections round (duzeltme-2, 04.11.2026):

- ``dipnot_ekran``: the record's notes evidence is not used on the named screen,
  so the screen keeps the figure published from the statement alone
  (``dipnot.build_evidence``). It exists for a record whose re-read is confirmed
  on its other screens while on this one it moves a bound only part of the way
  (SASA 30.06.2026: the re-read moves the borç lower bound to 3,70 % from the
  issued bonds alone, while both blind readers also count the «Faiz tahakkuku»
  rows of the bank-loan detail table on p.20, 4,25 %; the reader does not read
  that table yet).

A fifth kind came with release 1f (decision 57):

- ``kademe_okuma``: the heading / sub-line reading of the notes lexicon
  (``dipnot._across_levels``, «Bankalar / - Vadeli» read as a time deposit), now
  ON, is not applied on the named screen of the named document. It exists for
  ALFAS 30.06.2026: the reading moves its varlık lower bound to 5,96, while both
  blind readers and the adjudicator find 7,99 (the face
  derivatives line is still missing from the engine's count).

- ``kiralama_aciklama``: the lease rule of the notes lexicon keeps its sürüm 4
  reading on the named screen of the named document: without the sürüm 5
  fragments («kullanım hakkı yükümlülü») and without reading a row's own
  explanation (``dipnot.LEASE_SURUM_5_FRAGMENTS``; decision 58).
  It exists for records the new reading moves to a figure no blind reader has
  verified yet.

On most records the new figure is exactly the corrected value two blind readers
derived. On a few the rule moves a bound only part of the way (the rest of the
correction still needs a reader fix), or moves a bound no reader has checked.
The two-reader rule forbids publishing such a figure. ``data/curated/yayin_bekletme.json``
lists those screens: for the record measured on the named source document
(sha256), the named rule keeps its published behaviour on the named screen. A
hold never applies to another document of the same company (a newer period is
measured with every rule), so it lapses by itself when the record is refreshed.

A missing file means no hold. A present but invalid file stops the run: a hold
silently dropped would publish the unconfirmed figure it exists to keep out.
``SAGLAMA_YAYIN_BEKLETME`` names another file (tests); the default is the
curated file of this pipeline.
"""
from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

RULES = ("turev_alt_sinir", "kiralama_alt_satir", "iki_kalem", "dipnot_ekran", "kademe_okuma", "kiralama_aciklama")
SCREENS = ("gelir", "varlik", "borc")
PATH_ENV = "SAGLAMA_YAYIN_BEKLETME"
DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "curated" / "yayin_bekletme.json"


class HoldError(ValueError):
    """A present hold file cannot be read safely."""


def _path() -> Path:
    override = os.environ.get(PATH_ENV)
    return Path(override) if override else DEFAULT_PATH


def _text(entry: dict[str, Any], key: str, where: str) -> str:
    value = entry.get(key)
    if not isinstance(value, str) or not value.strip():
        raise HoldError(f"{where}.{key}: nonempty string required")
    return value


@lru_cache(maxsize=8)
def _load(path_str: str) -> frozenset[tuple[str, str, str, str]]:
    path = Path(path_str)
    try:
        path.lstat()
    except FileNotFoundError:
        return frozenset()
    except OSError as exc:
        raise HoldError(f"hold file inaccessible: {path}") from exc
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise HoldError(f"hold file unreadable: {path}") from exc
    if not isinstance(data, dict) or data.get("dataset") != "yayin_bekletme":
        raise HoldError("hold file: yayin_bekletme dataset object required")
    entries = data.get("entries")
    if not isinstance(entries, list):
        raise HoldError("hold file.entries: list required")
    out: set[tuple[str, str, str, str]] = set()
    for index, entry in enumerate(entries):
        where = f"hold file.entries[{index}]"
        if not isinstance(entry, dict):
            raise HoldError(f"{where}: object required")
        ticker = _text(entry, "ticker", where)
        if not re.fullmatch(r"[A-Z0-9]{2,12}", ticker):
            raise HoldError(f"{where}.ticker: uppercase exchange ticker required")
        sha = _text(entry, "kaynak_sha256", where)
        if not re.fullmatch(r"[0-9a-f]{64}", sha):
            raise HoldError(f"{where}.kaynak_sha256: lowercase SHA-256 required")
        screen = _text(entry, "ekran", where)
        if screen not in SCREENS:
            raise HoldError(f"{where}.ekran: unknown screen {screen!r}")
        rule = _text(entry, "kural", where)
        if rule not in RULES:
            raise HoldError(f"{where}.kural: unknown rule {rule!r}")
        _text(entry, "donem", where)
        _text(entry, "gerekce", where)
        key = (ticker, sha, screen, rule)
        if key in out:
            raise HoldError(f"{where}: {key} listed twice")
        out.add(key)
    return frozenset(out)


def holds() -> frozenset[tuple[str, str, str, str]]:
    return _load(str(_path()))


def clear_cache() -> None:
    _load.cache_clear()


def held(ticker: str | None, source_sha256: str | None, screen: str, rule: str) -> bool:
    """True when ``rule`` keeps its published behaviour on ``screen`` of the
    record measured on the document with ``source_sha256``."""
    if rule not in RULES:
        raise HoldError(f"unknown rule {rule!r}")
    if not ticker or not source_sha256:
        return False
    return (ticker, str(source_sha256).lower(), screen, rule) in holds()


def held_screens(ticker: str | None, source_sha256: str | None, rule: str) -> frozenset[str]:
    return frozenset(s for s in SCREENS if held(ticker, source_sha256, s, rule))


def statement_sha256(stmt: Any) -> str | None:
    """The sha256 of the document a parsed statement was measured on."""
    for source in getattr(stmt, "sources", ()) or ():
        if isinstance(source, dict) and isinstance(source.get("sha256"), str):
            return source["sha256"]
    return None
