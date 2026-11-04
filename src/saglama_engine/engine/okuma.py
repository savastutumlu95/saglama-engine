"""Is a screen's statement read proven complete? (17.10.2026)

The varlık and borç notes call the ratio an upper bound for the items in the
financial statement (screens.BOUND_SENTENCE and its extension twin) after
saying the suspect items were «kamuya açık tablodan tam alındı»; the gelir note
says the same of 4C. Both claims hold only when the read took every suspect
item the statement prints. This module decides, per screen, whether that is
proven; the screens print the claims only then and otherwise say that the
ratio rests on the items read and that the statement will be read again
(screens.READ_PENDING_SENTENCE), naming no direction.

A screen's read counts as proven complete when all of these hold:

* computed, the reader: the statement was read by 0.4.17 or later, the first
  reader that reads each liability section as a tree and refuses a financial
  liability row it cannot place. An older read is re-read in its own round
  (44 published records on 17.10.2026; a fresh read of the same documents
  moved 12 of them). Applies to all three screens.
* computed, the balance sheet reconciles: the read found TOPLAM KAYNAKLAR equal
  to TOPLAM VARLIKLAR (varlık and borç), and found both liability subtotals
  and each one can be the printed section total: it is at least the debt rows
  the read placed in its section (borç). PETKM 30.06.2026 p5: the read took 278.822 bin TL from a wrapped line
  for a section that prints 70.382.383 (recheck 17.10.2026, finding 9). The
  stored read keeps no printed total to compare with, so the census of
  17.10.2026 read every current statement's printed totals and lists any other
  mismatch in the curated file.
* computed, the stored section proofs: every row printed beside the debt rows
  in a stored section proof whose wording names a financial liability («…
  kiralama …», «finansal yükümlülük», «kredi», «borçlanma» …) was counted
  (borç).
* curated, what computation cannot tell: no row of ``curated/okuma_eksikleri.json``
  names the statement (ticker and source SHA-256) and the screen. Each row
  gives the statement page, the rows the read left out and their amounts:
  wordings outside the reader's families (parser review 17.10.2026, F1), a
  wrapped caption (EGPRO), asset captions (BUCIM, BASGZ, DOFER, KARSN),
  BASGZ's equity-method income, net-only income lines (YUNSA, CELHA, ARENA),
  a misspelt lease row (KOCMT) and borrowings that a note prices with interest
  rates the read did not take (HEKTS, SASA, KLSER, KMPUR; fix round
  17.10.2026). A round that re-reads such a statement removes its row.

A hand-built statement (no reader version) is outside the computed checks.
Nothing here changes a ratio, a bound or a status. On a pending screen the
note says the ratio rests on the items read, and the certainty is
``okuma_bekliyor`` instead of ``kesin`` (owner's decision, 17.10.2026: no page
says «kesin» before the statement is read again); the publication audit
recomputes both with the same curated file.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from .dipnot import SCREEN_KINDS
from .errors import EngineError
from .statements import ParsedStatement

OKUMA_EKSIKLERI_FILE = "okuma_eksikleri.json"
# the first reader whose reads count as proven when nothing else is known
# against them (ir/parse.py 0.4.17: section trees, refusal of an unplaced
# financial liability, the KV/UV subtotal proof of every standalone row)
MIN_READER_VERSION = (0, 4, 17)
# a row beside the debt rows of a section proof that names a financial
# liability (the parser review's F1 wordings fall outside the reader's own
# families: «faaliyet kiralamasından borçlar», «Diğer Uzun Vadeli Finansal
# Yükümlülükler»; «Kısa Vadeli Kiralama Borçları» is a lease row since parser
# 0.4.20)
_FINANCIAL_WORDING = re.compile(
    r"kiralama|leasing|finansal (?:borc|yukum)|kredi|borclanma|tahvil|\bbono|"
    r"kira sertifika|sukuk|faktoring|factoring")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_ROW_KEYS = ("etiket", "bolum", "tutar", "birim")


class OkumaError(EngineError):
    """The curated list of incomplete reads is malformed."""


@dataclass(frozen=True)
class OkumaEksigi:
    """One statement read known to leave out rows the statement prints."""

    ticker: str
    ekran: str                     # gelir | varlik | borc
    donem_sonu: str                # statement period end (ISO)
    belge: str                     # source file name
    sha256: str                    # source SHA-256: the row applies to this read only
    sayfa: tuple[int, ...]         # PDF pages of the rows
    satirlar: tuple[dict[str, str], ...]
    gerekce: str
    kaynak: str                    # which review or census found it
    eklendi: str                   # ISO date


@dataclass(frozen=True)
class OkumaDurumu:
    """Per screen, the reasons its read is not proven complete (none = proven)."""

    bekleyen: dict[str, tuple[str, ...]] = field(default_factory=dict)

    def tam(self, kind: str) -> bool:
        return not self.bekleyen.get(kind)

    @property
    def okuma_tam(self) -> dict[str, bool]:
        return {kind: self.tam(kind) for kind in SCREEN_KINDS}

    def to_report(self) -> dict[str, list[str]]:
        return {kind: list(reasons) for kind, reasons in self.bekleyen.items() if reasons}


def _text(row: Mapping[str, Any], key: str, where: str) -> str:
    value = row.get(key)
    if not isinstance(value, str) or not value.strip():
        raise OkumaError(f"{where}.{key}: non-empty text required")
    if "—" in value:
        raise OkumaError(f"{where}.{key}: no em dash in curated text")
    return value.strip()


def load_okuma_eksikleri(curated_dir: Path) -> list[OkumaEksigi]:
    """The curated rows; an absent file is an empty list, a malformed one an error."""
    path = Path(curated_dir) / OKUMA_EKSIKLERI_FILE
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise OkumaError(f"{path.name}: invalid JSON: {exc}") from exc
    rows = data.get("kayitlar") if isinstance(data, Mapping) else None
    if not isinstance(rows, list):
        raise OkumaError(f"{path.name}: 'kayitlar' must be a list")
    out: list[OkumaEksigi] = []
    seen: set[tuple[str, str, str]] = set()
    for n, row in enumerate(rows):
        where = f"{path.name}.kayitlar[{n}]"
        if not isinstance(row, Mapping):
            raise OkumaError(f"{where}: mapping required")
        ticker = _text(row, "ticker", where).upper()
        ekran = _text(row, "ekran", where)
        if ekran not in SCREEN_KINDS:
            raise OkumaError(f"{where}.ekran: one of {SCREEN_KINDS}")
        sha = _text(row, "sha256", where)
        if not _SHA256.fullmatch(sha):
            raise OkumaError(f"{where}.sha256: 64 lowercase hex characters required")
        donem_sonu = _text(row, "donem_sonu", where)
        eklendi = _text(row, "eklendi", where)
        for key, value in (("donem_sonu", donem_sonu), ("eklendi", eklendi)):
            try:
                date.fromisoformat(value)
            except ValueError as exc:
                raise OkumaError(f"{where}.{key}: ISO date required") from exc
        pages = row.get("sayfa")
        if not isinstance(pages, list) or not pages or any(
                not isinstance(p, int) or isinstance(p, bool) or p < 1 for p in pages):
            raise OkumaError(f"{where}.sayfa: non-empty list of page numbers required")
        lines = row.get("satirlar")
        if not isinstance(lines, list) or not lines:
            raise OkumaError(f"{where}.satirlar: non-empty list required")
        parsed_lines: list[dict[str, str]] = []
        for m, line in enumerate(lines):
            if not isinstance(line, Mapping):
                raise OkumaError(f"{where}.satirlar[{m}]: mapping required")
            parsed_lines.append({key: _text(line, key, f"{where}.satirlar[{m}]") for key in _ROW_KEYS})
        key = (ticker, ekran, sha)
        if key in seen:
            raise OkumaError(f"{where}: duplicate row for {ticker} {ekran}")
        seen.add(key)
        out.append(OkumaEksigi(
            ticker=ticker, ekran=ekran, donem_sonu=donem_sonu, belge=_text(row, "belge", where),
            sha256=sha, sayfa=tuple(pages), satirlar=tuple(parsed_lines),
            gerekce=_text(row, "gerekce", where), kaynak=_text(row, "kaynak", where), eklendi=eklendi,
        ))
    return out


def _version(text: str) -> tuple[int, ...] | None:
    if not re.fullmatch(r"\d+(?:\.\d+)*", text or ""):
        return None
    return tuple(int(p) for p in text.split("."))


def _uncounted_financial_rows(stmt: ParsedStatement) -> list[str]:
    """Rows of the stored section proofs that print a financial-liability
    wording beside the debt rows and carry no retained code."""
    from ..ir.parse import norm   # the reader's own Turkish-safe folding

    items = (stmt.liability_evidence or {}).get("line_items") or {}
    found: list[str] = []
    for item in items.values():
        if not isinstance(item, Mapping):
            continue
        for key in ("liability_component", "borrowing_component"):
            component = item.get(key)
            proof = component.get("section_reconciliation") if isinstance(component, Mapping) else None
            for row in (proof if isinstance(proof, Mapping) else {}).get("sibling_rows") or []:
                if not isinstance(row, Mapping) or row.get("retained_code") is not None:
                    continue
                if not row.get("value") or row.get("blank_current"):
                    continue
                caption = str(row.get("caption_text") or "")
                if _FINANCIAL_WORDING.search(norm(caption)):
                    found.append(f"p{item.get('page')} {item.get('section')}: {caption.strip()}")
    return list(dict.fromkeys(found))


_SECTION_TR = {"kv": "kısa vadeli", "uv": "uzun vadeli"}


def _subtotal_mismatches(stmt: ParsedStatement) -> list[str]:
    """A liability subtotal counts as the printed section total only when it
    can be one: it is at least the debt rows the read placed in its own
    section. PETKM 30.06.2026 p5: the read took 278.822 bin TL from the wrapped line
    «Diğer Kısa Vadeli Yükümlülükler», while the section prints TOPLAM KISA
    VADELİ YÜKÜMLÜLÜKLER 70.382.383 and its debt rows alone are 36.381.277
    (recheck 17.10.2026, finding 9)."""
    out: list[str] = []
    for section, subtotal in sorted(stmt.section_subtotals.items()):
        debt = stmt.section_debt.get(section)
        if debt is not None and subtotal < debt:
            out.append(f"{_SECTION_TR[section]} yükümlülük ara toplamı ({subtotal}) bölümün okunan borç "
                       f"satırlarından ({debt}) küçük; tablodaki toplamla eşleşmiyor")
    # (the two subtotals may exceed TOPLAM KAYNAKLAR: equity can be negative,
    # TKNSA and NETAS 30.06.2026 print theirs as printed)
    return out


def okuma_durumu(stmt: ParsedStatement, eksikler: Sequence[OkumaEksigi] = ()) -> OkumaDurumu:
    """Which screens of ``stmt`` rest on a read not proven complete, and why."""
    reasons: dict[str, list[str]] = {kind: [] for kind in SCREEN_KINDS}
    if stmt.parser_version:   # a reader's output; hand-built statements are outside the computed checks
        version = _version(stmt.parser_version)
        if version is None or version < MIN_READER_VERSION:
            for kind in SCREEN_KINDS:
                reasons[kind].append(f"eski okuma aracı v{stmt.parser_version}")
        if stmt.balance_identity is not True:
            for kind in ("varlik", "borc"):
                reasons[kind].append("bilanço denkliği okumada doğrulanmadı (toplam kaynaklar bulunamadı ya da tutmadı)")
        if stmt.liability_subtotals is not True:
            reasons["borc"].append("kısa ve uzun vadeli yükümlülük ara toplamları okunmadı")
        for reason in _subtotal_mismatches(stmt):
            reasons["borc"].append(reason)
        for row in _uncounted_financial_rows(stmt):
            reasons["borc"].append(f"bölüm kanıtında sayılmayan finansal yükümlülük satırı: {row}")
    sha = str((stmt.sources[0] if stmt.sources else {}).get("sha256") or "")
    for eksik in eksikler:
        if eksik.ticker == stmt.ticker and eksik.sha256 == sha:
            reasons[eksik.ekran].append(f"liste: {eksik.gerekce} (sayfa {', '.join(map(str, eksik.sayfa))})")
    return OkumaDurumu({kind: tuple(r) for kind, r in reasons.items() if r})


def unmatched(eksikler: Iterable[OkumaEksigi], statements: Iterable[ParsedStatement]) -> list[dict[str, str]]:
    """Curated rows that name no chosen statement (a newer statement replaced
    the read, or the row is stale): reported, never applied."""
    current = {(s.ticker, str((s.sources[0] if s.sources else {}).get("sha256") or "")) for s in statements}
    return [{"ticker": e.ticker, "ekran": e.ekran, "sha256": e.sha256, "belge": e.belge}
            for e in eksikler if (e.ticker, e.sha256) not in current]
