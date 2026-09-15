"""Dipnot kanıtı — dipnot satırlarını sözlükle sınıflar; ekran başına ispatlı
mahzurlu, ispatlı uygun ve belirsiz toplamlarını üretir.

THE INTERVAL MECHANIC (why this module exists). The statement captions give the
UPPER bound of each screen: every suspect caption is counted whole (Rehber 4.1
son cümle: unexplained income stays impure). The notes give the two things that
tighten it:

* rows PROVEN impure (``faiz``: Rehber 4.1 / 5.1 / 6.1) form the LOWER bound;
* rows PROVEN permissible (``uygun``: Rehber 4.2 / 5.2 / 6.2) are deducted from
  the upper bound as a partial 4D / 5G / 6J adjustment (basis ``dipnot``,
  ``exhaustive=False``), so the existing bounded machinery keeps working;
* rows the label cannot decide (``belirsiz``) stay inside the upper bound and
  outside the lower bound — that residue is exactly what the company's KAFİF
  declaration would settle.

Inputs
------
* ``saglama/rulesets/gelir_kalemleri.yaml`` — the lexicon (Turkish, every rule
  quoted from the Rehber). Loaded by :func:`load_lexicon`.
* ``data/parsed/notes/<TICKER>.json`` — the notes reader's output (NOTES_CONTRACT
  v0.1): ``notes`` keyed by the IR parser's ``line_items`` keys, each with
  ``rows`` (label / value / footnote), ``statement_value`` and ``reconciles``.

Gates (evidence is refused, never guessed)
-----------------------------------------
* a notes file for another ticker raises :class:`DipnotError`; another period or
  another source document makes the whole file unusable (warning recorded);
* a note with ``reconciles: false`` is ignored;
* a note whose ``statement_value`` disagrees with the statement caption, or whose
  rows do not add up to it, is ignored;
* a note whose classification would break ``0 <= lower <= upper`` is ignored.

Label matching is substring search over a Turkish-aware normalised form
(:func:`normalise_label`): ``İ`` becomes ``i`` and ``I`` becomes ``ı`` before
case folding, diacritics are kept, whitespace is collapsed. ``unless`` tokens are
searched in the label AND the row's footnote (a footnote saying the interest is
a participation-account profit share flips a ``faiz`` row to ``uygun``);
declaration phrases (a bare compliance claim by the company) never change the
class: the claim is written into the row note as a documented question for the
Committee, because a claim is not evidence and the Rehber's reading of the
label stands.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import yaml

from .errors import DipnotError, RulesetError
from .rulesets import DEFAULT_RULESETS_DIR
from .statements import (
    BORC_SUSPECTS,
    GELIR_SUSPECTS,
    VARLIK_SUSPECTS,
    AdjustmentItem,
    ParsedStatement,
    _CAPTION_ALIASES,
    _IR_PARSER_MAP,
    _exact_sum,
)

LEXICON_FILENAME = "gelir_kalemleri.yaml"
CATEGORIES = ("faiz", "uygun", "belirsiz")
SCREEN_KINDS = ("gelir", "varlik", "borc")
CATEGORY_LABEL_TR = {
    "faiz": "ispatlı mahzurlu",
    "uygun": "ispatlı uygun",
    "belirsiz": "etiketten karar verilemedi",
}
MIXED_RULE_ID = "karisik"
TOTAL_ROW_LABELS = frozenset({"toplam", "genel toplam", "toplam (net)", "net toplam", "ara toplam"})

# which engine captions feed which screen (KAFİF 4C / 5F / 6I sides)
SCREEN_CAPTIONS: dict[str, tuple[str, ...]] = {
    "gelir": GELIR_SUSPECTS,
    "varlik": VARLIK_SUSPECTS,
    "borc": BORC_SUSPECTS,
}
_CAPTION_SCREEN: dict[str, str] = {
    cap: kind for kind, caps in SCREEN_CAPTIONS.items() for cap in caps
}

# notes-file key (IR parser line_items key, engine key or alias) -> engine caption
NOTE_KEY_TO_CAPTION: dict[str, str] = {
    **{code: eng for eng, codes in _IR_PARSER_MAP.items() for code in codes},
    **{eng: eng for eng in _IR_PARSER_MAP},
    **_CAPTION_ALIASES,
}


# --------------------------------------------------------------------------- #
# Turkish-aware normalisation + display helpers
# --------------------------------------------------------------------------- #
_TR_CASE = str.maketrans({"İ": "i", "I": "ı"})
_QUOTE_MARKS = str.maketrans({"’": "'", "‘": "'", "`": "'", "´": "'"})


def normalise_label(text: Any) -> str:
    """Casefold with the Turkish dotted/dotless i handled, diacritics kept,
    whitespace collapsed: ``"Kâr Payı  GELİRLERİ"`` -> ``"kâr payı gelirleri"``."""
    s = unicodedata.normalize("NFC", str(text if text is not None else ""))
    s = s.translate(_TR_CASE).casefold().translate(_QUOTE_MARKS)
    return re.sub(r"\s+", " ", s).strip()


def format_amount_tr(value: Decimal, unit: str | None) -> str:
    """``1790729`` + ``"TL"`` -> ``"1.790.729 TL"`` (Turkish separators)."""
    if value == value.to_integral_value():
        body = f"{int(value):,}".replace(",", ".")
    else:
        body = f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    if unit and unit != "belirtilmemiş":
        return f"{body} {unit}"
    return f"{body} (birim belirtilmemiş)"


def format_pct_tr(value: Decimal) -> str:
    """``Decimal("96.12")`` -> ``"96,12"``."""
    return f"{value:.2f}".replace(".", ",")


# --------------------------------------------------------------------------- #
# lexicon
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Basis:
    source: str
    clause: str
    quote: str
    pdf_page: Any = None
    screens: tuple[str, ...] = ()   # empty = every screen of the rule


@dataclass(frozen=True)
class Rule:
    id: str
    category: str
    screens: tuple[str, ...]
    match: tuple[str, ...]          # normalised
    unless: tuple[str, ...]         # normalised
    priority: int
    bases: tuple[Basis, ...]
    note: str = ""

    def basis_for(self, screen: str) -> Basis:
        for b in self.bases:
            if not b.screens or screen in b.screens:
                return b
        return self.bases[0]


@dataclass(frozen=True)
class Classification:
    category: str
    rule_id: str | None
    basis_clause: str | None
    basis_quote: str | None
    note: str                       # Turkish: how the decision was reached
    matched: tuple[str, ...] = ()   # every rule id that matched the label


@dataclass(frozen=True)
class Lexicon:
    lexicon_id: str
    version: str
    rules: tuple[Rule, ...]
    declaration_phrases: tuple[str, ...]
    default_category: str
    source_path: Path
    raw: dict[str, Any] = field(repr=False)

    def classify(self, label: Any, footnote: Any, screen: str) -> Classification:
        """Classify one note row for one screen (see module docstring)."""
        if screen not in SCREEN_KINDS:
            raise ValueError(f"unknown screen kind {screen!r}")
        lab = normalise_label(label)
        both = (lab + " " + normalise_label(footnote)).strip()
        candidates: list[tuple[Rule, str, bool]] = []
        for rule in self.rules:
            if screen not in rule.screens:
                continue
            if not any(tok in lab for tok in rule.match):
                continue
            category, overridden = rule.category, False
            if rule.unless and any(tok in both for tok in rule.unless):
                category, overridden = "uygun", True
            candidates.append((rule, category, overridden))
        matched = tuple(r.id for r, _, _ in candidates)
        if not candidates:
            return Classification(
                self.default_category, None, None, None,
                "Sözlükte karşılığı bulunmadı; belirsiz sayıldı.", matched,
            )
        top = max(r.priority for r, _, _ in candidates)
        winners = [c for c in candidates if c[0].priority == top]
        categories = {c[1] for c in winners}
        if len(categories) > 1:
            ids = ", ".join(sorted(r.id for r, _, _ in winners))
            return Classification(
                "belirsiz", MIXED_RULE_ID, None, None,
                f"Satır birden fazla sınıfla eşleşti ({ids}); karışık satır belirsiz sayıldı.",
                matched,
            )
        rule, category, overridden = winners[0]
        basis = rule.basis_for(screen)
        note = f"{rule.id}: {CATEGORY_LABEL_TR[category]} (Rehber {basis.clause})"
        if overridden:
            note += "; açıklama kalemin katılım esaslı olduğunu söylüyor"
        elif category == "faiz" and any(p in both for p in self.declaration_phrases):
            # A bare compliance claim by the company is recorded, never counted:
            # the Rehber's own reading of the label stands and the claim becomes
            # a documented question for the Committee.
            note += ("; şirket dipnotunda uygunluk iddiası var, iddia kanıt sayılmadı "
                     "ve sınıf değişmedi")
        return Classification(category, rule.id, basis.clause, basis.quote, note, matched)


def _tokens(raw: Any, ctx: str) -> tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or any(not isinstance(t, str) or not t.strip() for t in raw):
        raise RulesetError(f"{ctx}: expected a list of non-empty strings")
    return tuple(normalise_label(t) for t in raw)


def _parse_basis(raw: Any, sources: dict[str, Any], ctx: str) -> Basis:
    if not isinstance(raw, dict):
        raise RulesetError(f"{ctx}: basis must be a mapping")
    source = raw.get("source")
    if not isinstance(source, str) or source not in sources:
        raise RulesetError(f"{ctx}: basis source {source!r} is not defined in sources")
    clause = raw.get("clause")
    quote = raw.get("quote")
    if not clause or not isinstance(quote, str) or not quote.strip():
        raise RulesetError(f"{ctx}: basis requires clause and a verbatim quote")
    screens = raw.get("screens") or ()
    if screens and (not isinstance(screens, list) or any(s not in SCREEN_KINDS for s in screens)):
        raise RulesetError(f"{ctx}: basis screens must be a subset of {SCREEN_KINDS}")
    return Basis(source=source, clause=str(clause), quote=quote.strip(),
                 pdf_page=raw.get("pdf_page"), screens=tuple(screens))


def parse_lexicon(raw: dict[str, Any], source_path: Path) -> Lexicon:
    ctx = f"lexicon {source_path.name}"
    lexicon_id = raw.get("sozluk_id")
    if not isinstance(lexicon_id, str) or not lexicon_id:
        raise RulesetError(f"{ctx}: sozluk_id missing")
    sources = raw.get("sources")
    if not isinstance(sources, dict) or not sources:
        raise RulesetError(f"{ctx}: sources missing")
    for name, src in sources.items():
        if not isinstance(src, dict) or not src.get("url") or not src.get("file") \
                or not re.fullmatch(r"[0-9a-fA-F]{64}", str(src.get("sha256", ""))):
            raise RulesetError(f"{ctx}: source {name!r} requires url, file and SHA-256")
    default_category = str(raw.get("default_category", "belirsiz"))
    if default_category not in CATEGORIES:
        raise RulesetError(f"{ctx}: default_category {default_category!r} not in {CATEGORIES}")
    rules_raw = raw.get("rules")
    if not isinstance(rules_raw, list) or not rules_raw:
        raise RulesetError(f"{ctx}: rules must be a non-empty list")
    rules: list[Rule] = []
    seen: set[str] = set()
    for n, r in enumerate(rules_raw, 1):
        rctx = f"{ctx} rule #{n}"
        if not isinstance(r, dict):
            raise RulesetError(f"{rctx}: must be a mapping")
        rid = r.get("id")
        if not isinstance(rid, str) or not re.fullmatch(r"[a-z0-9_]+", rid):
            raise RulesetError(f"{rctx}: id must be a lowercase ascii identifier")
        if rid in seen:
            raise RulesetError(f"{rctx}: duplicate id {rid!r}")
        seen.add(rid)
        rctx = f"{ctx} rule {rid!r}"
        category = r.get("category")
        if category not in CATEGORIES:
            raise RulesetError(f"{rctx}: category {category!r} not in {CATEGORIES}")
        screens_raw = r.get("screens") or list(SCREEN_KINDS)
        if not isinstance(screens_raw, list) or not screens_raw \
                or any(s not in SCREEN_KINDS for s in screens_raw):
            raise RulesetError(f"{rctx}: screens must be a non-empty subset of {SCREEN_KINDS}")
        match = _tokens(r.get("match"), f"{rctx} match")
        if not match:
            raise RulesetError(f"{rctx}: match must list at least one token")
        unless = _tokens(r.get("unless"), f"{rctx} unless")
        priority = r.get("priority", 0)
        if isinstance(priority, bool) or not isinstance(priority, int):
            raise RulesetError(f"{rctx}: priority must be an integer")
        basis_raw = r.get("basis")
        basis_list = basis_raw if isinstance(basis_raw, list) else [basis_raw]
        if not basis_list or basis_raw is None:
            raise RulesetError(f"{rctx}: basis missing; alıntısız kural sözlüğe giremez")
        bases = tuple(_parse_basis(b, sources, f"{rctx} basis") for b in basis_list)
        rules.append(Rule(
            id=rid, category=category, screens=tuple(screens_raw), match=match,
            unless=unless, priority=priority, bases=bases,
            note=" ".join(str(r.get("note", "")).split()),
        ))
    phrases = _tokens(raw.get("declaration_phrases"), f"{ctx} declaration_phrases")
    return Lexicon(
        lexicon_id=lexicon_id,
        version=str(raw.get("version") or "belirtilmemiş"),
        rules=tuple(rules),
        declaration_phrases=phrases,
        default_category=default_category,
        source_path=source_path,
        raw=raw,
    )


def is_lexicon_file(raw: Any) -> bool:
    """A rulesets-dir YAML that is the lexicon, not a ruleset (loader/audit skip)."""
    return isinstance(raw, dict) and "sozluk_id" in raw and "screens" not in raw


def load_lexicon(path: Path | None = None) -> Lexicon:
    """Load ``gelir_kalemleri.yaml``; ``path`` may be the file or its directory."""
    p = Path(path) if path is not None else DEFAULT_RULESETS_DIR
    if p.is_dir():
        p = p / LEXICON_FILENAME
    if not p.is_file():
        raise RulesetError(f"lexicon file not found: {p}")
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise RulesetError(f"lexicon {p.name}: YAML parse failed: {exc}") from exc
    if not isinstance(raw, dict):
        raise RulesetError(f"lexicon {p.name}: top level must be a mapping")
    return parse_lexicon(raw, p)


# --------------------------------------------------------------------------- #
# notes file (NOTES_CONTRACT v0.1)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class NoteRow:
    label: str
    value: Decimal
    footnote: str = ""


@dataclass(frozen=True)
class Note:
    key: str                       # key as written in the file
    caption: str | None            # engine caption key; None = outside the screens
    dipnot_ref: str
    pages: tuple[int, ...]
    heading: str
    statement_value: Decimal | None
    total_row: Decimal | None
    rows: tuple[NoteRow, ...]
    reconciles: bool
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class NotesDocument:
    ticker: str
    period_end: str
    source: dict[str, Any]
    extractor_version: str
    extracted_at: str
    notes: dict[str, Note]
    path: str = ""


def _amount(x: Any, ctx: str, *, optional: bool = False) -> Decimal | None:
    if x is None:
        if optional:
            return None
        raise DipnotError(f"{ctx}: amount missing")
    if isinstance(x, bool) or not isinstance(x, (int, float, str, Decimal)):
        raise DipnotError(f"{ctx}: not numeric: {x!r}")
    try:
        value = Decimal(str(x))
    except (InvalidOperation, ValueError) as exc:
        raise DipnotError(f"{ctx}: not numeric: {x!r}") from exc
    if not value.is_finite():
        raise DipnotError(f"{ctx}: amount must be finite")
    return value


def parse_notes(data: dict[str, Any], origin: str = "<dict>") -> NotesDocument:
    ctx = f"notes {origin}"
    if not isinstance(data, dict):
        raise DipnotError(f"{ctx}: top level must be a mapping")
    ticker = str(data.get("ticker") or "").upper()
    if not ticker:
        raise DipnotError(f"{ctx}: ticker missing")
    period_end = data.get("period_end")
    if not isinstance(period_end, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", period_end):
        raise DipnotError(f"{ctx}: period_end must be YYYY-MM-DD")
    source = data.get("source") or {}
    if not isinstance(source, dict):
        raise DipnotError(f"{ctx}: source must be a mapping")
    notes_raw = data.get("notes")
    if not isinstance(notes_raw, dict):
        raise DipnotError(f"{ctx}: notes must be a mapping")
    notes: dict[str, Note] = {}
    for key, n in notes_raw.items():
        nctx = f"{ctx} note {key!r}"
        if not isinstance(n, dict):
            raise DipnotError(f"{nctx}: must be a mapping")
        rows_raw = n.get("rows")
        if not isinstance(rows_raw, list):
            raise DipnotError(f"{nctx}: rows must be a list")
        reconciles = n.get("reconciles", False)
        if not isinstance(reconciles, bool):
            raise DipnotError(f"{nctx}: reconciles must be a boolean")
        rows: list[NoteRow] = []
        for i, r in enumerate(rows_raw, 1):
            if not isinstance(r, dict) or not isinstance(r.get("label"), str) or not r["label"].strip():
                raise DipnotError(f"{nctx} row {i}: label required")
            foot = r.get("footnote")
            # A note the extractor already refused (reconciles false) may carry a
            # row it could not read; that row is evidence of nothing and must not
            # invalidate the other notes of the same company. A reconciled note
            # still requires every amount.
            value = _amount(r.get("value"), f"{nctx} row {i}", optional=not reconciles)
            if value is None:
                continue
            rows.append(NoteRow(
                label=" ".join(r["label"].split()),
                value=value,
                footnote=" ".join(str(foot).split()) if foot else "",
            ))
        pages_raw = n.get("pages") or []
        if not isinstance(pages_raw, list) or any(isinstance(p, bool) or not isinstance(p, int) for p in pages_raw):
            raise DipnotError(f"{nctx}: pages must be a list of integers")
        warnings = n.get("warnings") or []
        if not isinstance(warnings, list):
            raise DipnotError(f"{nctx}: warnings must be a list")
        notes[str(key)] = Note(
            key=str(key),
            caption=NOTE_KEY_TO_CAPTION.get(str(key)),
            dipnot_ref=str(n.get("dipnot_ref") or "?"),
            pages=tuple(pages_raw),
            heading=str(n.get("heading") or ""),
            statement_value=_amount(n.get("statement_value"), f"{nctx} statement_value", optional=True),
            total_row=_amount(n.get("total_row"), f"{nctx} total_row", optional=True),
            rows=tuple(rows),
            reconciles=reconciles,
            warnings=tuple(str(w) for w in warnings),
        )
    return NotesDocument(
        ticker=ticker,
        period_end=period_end,
        source=dict(source),
        extractor_version=str(data.get("extractor_version") or ""),
        extracted_at=str(data.get("extracted_at") or ""),
        notes=notes,
        path=origin,
    )


def load_notes(path: Path) -> NotesDocument:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise DipnotError(f"notes {path}: invalid JSON: {exc}") from exc
    except OSError as exc:
        raise DipnotError(f"notes {path}: unreadable: {exc}") from exc
    return parse_notes(data, origin=str(path))


# --------------------------------------------------------------------------- #
# evidence (notes x lexicon x statement)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class RowEvidence:
    label: str
    value: Decimal
    category: str
    rule_id: str | None
    basis_clause: str | None
    note: str
    footnote: str = ""

    def to_contract(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "value": float(self.value),
            "category": self.category,
            "rule_id": self.rule_id,
            "basis_clause": self.basis_clause,
            "note": self.note,
            "footnote": self.footnote,
        }


@dataclass(frozen=True)
class CaptionEvidence:
    caption: str
    dipnot_ref: str
    pages: tuple[int, ...]
    reconciles: bool
    usable: bool
    statement_value: Decimal          # amount the usable notes cover
    rows: tuple[RowEvidence, ...]
    proven_impure: Decimal
    proven_clean: Decimal
    warnings: tuple[str, ...]

    def to_contract(self) -> dict[str, Any]:
        return {
            "dipnot_ref": self.dipnot_ref,
            "pages": list(self.pages),
            "reconciles": self.reconciles,
            "usable": self.usable,
            "statement_value": float(self.statement_value),
            "rows": [r.to_contract() for r in self.rows],
            "proven_impure": float(self.proven_impure),
            "proven_clean": float(self.proven_clean),
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True)
class ScreenEvidence:
    kind: str
    captions: dict[str, CaptionEvidence]
    warnings: tuple[str, ...] = ()
    source: dict[str, Any] = field(default_factory=dict)

    @property
    def usable_captions(self) -> list[CaptionEvidence]:
        return [c for c in self.captions.values() if c.usable]

    @property
    def proven_impure(self) -> Decimal:
        return _exact_sum((c.proven_impure for c in self.usable_captions), f"{self.kind} dipnot")

    @property
    def proven_clean(self) -> Decimal:
        return _exact_sum((c.proven_clean for c in self.usable_captions), f"{self.kind} dipnot")

    @property
    def has_usable(self) -> bool:
        return bool(self.usable_captions)

    def clean_items(self) -> tuple[AdjustmentItem, ...]:
        """Positive ``uygun`` rows as partial-adjustment items (basis dipnot)."""
        return tuple(
            AdjustmentItem(
                label=r.label, value=r.value,
                note=f"dipnot {c.dipnot_ref}: {r.rule_id}, Rehber {r.basis_clause}",
            )
            for c in self.usable_captions for r in c.rows
            if r.category == "uygun" and r.value > 0
        )

    def to_contract(self, undecided: Decimal, unit: str | None) -> dict[str, Any]:
        return {
            "unit": unit,
            "source": dict(self.source),
            "captions": {cap: ev.to_contract() for cap, ev in self.captions.items()},
            "proven_impure_total": float(self.proven_impure),
            "proven_clean_total": float(self.proven_clean),
            "undecided_total": float(undecided),
            "warnings": list(self.warnings),
        }


def empty_dipnot_block(undecided: Decimal, unit: str | None, reason: str) -> dict[str, Any]:
    """The ratio block's ``dipnot`` field when no usable note evidence exists."""
    return {
        "unit": unit,
        "source": {},
        "captions": {},
        "proven_impure_total": 0.0,
        "proven_clean_total": 0.0,
        "undecided_total": float(undecided),
        "warnings": [reason],
    }


@dataclass(frozen=True)
class DipnotEvidence:
    ticker: str
    period_end: str
    source_sha256: str
    extractor_version: str
    path: str
    screens: dict[str, ScreenEvidence]
    usable: bool
    warnings: tuple[str, ...] = ()

    def for_screen(self, kind: str) -> ScreenEvidence | None:
        if not self.usable:
            return None
        return self.screens.get(kind)


def _row_evidence(row: NoteRow, kind: str, lexicon: Lexicon) -> RowEvidence:
    cls = lexicon.classify(row.label, row.footnote, kind)
    return RowEvidence(
        label=row.label, value=row.value, category=cls.category, rule_id=cls.rule_id,
        basis_clause=cls.basis_clause, note=cls.note, footnote=row.footnote,
    )


def _caption_evidence(
    caption: str, kind: str, notes: list[Note], stmt: ParsedStatement, lexicon: Lexicon,
) -> CaptionEvidence:
    caption_value = stmt.caption(caption)
    warnings: list[str] = []
    refs = ", ".join(sorted({n.dipnot_ref for n in notes}))
    pages = tuple(sorted({p for n in notes for p in n.pages}))
    usable_notes: list[Note] = []
    for n in notes:
        tag = f"Dipnot {n.dipnot_ref} ({caption})"
        if not n.reconciles:
            warnings.append(f"{tag}: not tablo kalemiyle mutabık değil; kullanılmadı.")
            continue
        if n.statement_value is None:
            warnings.append(f"{tag}: tablo tutarı yazılmamış; kullanılmadı.")
            continue
        if n.rows and all(normalise_label(r.label) in TOTAL_ROW_LABELS for r in n.rows):
            # A note whose only rows are total lines decomposes nothing; using it
            # would print "Toplam" as an undecided item on the page.
            warnings.append(f"{tag}: dipnot yalnız toplam satırı taşıyor, ayrıştırma yok; kullanılmadı.")
            continue
        rows_sum = _exact_sum((r.value for r in n.rows), tag)
        if rows_sum != n.statement_value:
            warnings.append(
                f"{tag}: satır toplamı ({rows_sum}) tablo tutarına ({n.statement_value}) "
                "eşit değil; mutabakat doğrulanamadı, kullanılmadı."
            )
            continue
        usable_notes.append(n)
    covered = _exact_sum((n.statement_value for n in usable_notes), caption)  # type: ignore[misc]
    single_code = len(_IR_PARSER_MAP.get(caption, (caption,))) == 1
    if usable_notes and covered > caption_value:
        warnings.append(
            f"Dipnot {refs} ({caption}): dipnot tutarı ({covered}) tablo kalemini "
            f"({caption_value}) aşıyor; kullanılmadı."
        )
        usable_notes = []
    elif usable_notes and single_code and covered != caption_value:
        warnings.append(
            f"Dipnot {refs} ({caption}): dipnot tutarı ({covered}) tablo kalemine "
            f"({caption_value}) eşit değil; kullanılmadı."
        )
        usable_notes = []
    rows = tuple(_row_evidence(r, kind, lexicon) for n in usable_notes for r in n.rows)
    impure = _exact_sum((r.value for r in rows if r.category == "faiz" and r.value > 0), caption)
    clean = _exact_sum((r.value for r in rows if r.category == "uygun" and r.value > 0), caption)
    usable = bool(usable_notes)
    if usable and (clean > caption_value or impure > caption_value - clean):
        warnings.append(
            f"Dipnot {refs} ({caption}): netleştirilmiş satırlar alt ve üst sınırı "
            "tutarsız kılıyor; kullanılmadı."
        )
        usable, rows, impure, clean = False, (), Decimal(0), Decimal(0)
    return CaptionEvidence(
        caption=caption, dipnot_ref=refs, pages=pages,
        reconciles=all(n.reconciles for n in notes), usable=usable,
        statement_value=covered if usable else Decimal(0), rows=rows,
        proven_impure=impure if usable else Decimal(0),
        proven_clean=clean if usable else Decimal(0),
        warnings=tuple(warnings),
    )


def build_evidence(stmt: ParsedStatement, doc: NotesDocument, lexicon: Lexicon) -> DipnotEvidence:
    """Cross the notes document with the statement and the lexicon.

    A ticker mismatch raises (the file is simply not this company's). A period or
    source-document mismatch keeps the object but marks it unusable: the notes
    describe another statement, so no screen may consume them.
    """
    if doc.ticker != stmt.ticker.upper():
        raise DipnotError(f"notes {doc.path}: ticker {doc.ticker} != statement {stmt.ticker}")
    warnings: list[str] = []
    usable = True
    if doc.period_end != stmt.period_end:
        usable = False
        warnings.append(
            f"Dipnot dosyası {doc.period_end} dönemine ait, tablo {stmt.period_end}; "
            "kanıt kullanılmadı."
        )
    doc_sha = str(doc.source.get("sha256") or "").lower()
    stmt_sha = str((stmt.sources[0] if stmt.sources else {}).get("sha256") or "").lower()
    if doc_sha and stmt_sha and doc_sha != stmt_sha:
        usable = False
        warnings.append("Dipnot dosyası başka bir belgeden çıkarılmış (SHA-256 farklı); kanıt kullanılmadı.")
    by_caption: dict[str, list[Note]] = {}
    for note in doc.notes.values():
        if note.caption is None or note.caption not in _CAPTION_SCREEN:
            warnings.append(f"Dipnot {note.dipnot_ref} ({note.key}): ekran kalemi değil; dikkate alınmadı.")
            continue
        by_caption.setdefault(note.caption, []).append(note)
    source = {"sha256": doc_sha or None, "extractor_version": doc.extractor_version,
              "file": str(doc.source.get("file") or "")}
    screens: dict[str, ScreenEvidence] = {}
    for kind in SCREEN_KINDS:
        caps = {
            cap: _caption_evidence(cap, kind, notes, stmt, lexicon)
            for cap, notes in sorted(by_caption.items()) if _CAPTION_SCREEN[cap] == kind
        }
        if caps:
            screens[kind] = ScreenEvidence(
                kind=kind, captions=caps,
                warnings=tuple(w for c in caps.values() for w in c.warnings),
                source=source,
            )
    return DipnotEvidence(
        ticker=doc.ticker, period_end=doc.period_end, source_sha256=doc_sha,
        extractor_version=doc.extractor_version, path=doc.path, screens=screens,
        usable=usable, warnings=tuple(warnings),
    )


def notes_path_for(notes_dir: Path, ticker: str) -> Path:
    return Path(notes_dir) / f"{ticker.upper()}.json"


def load_evidence(stmt: ParsedStatement, notes_dir: Path | None, lexicon: Lexicon) -> DipnotEvidence | None:
    """``None`` when no notes file exists for the statement's ticker."""
    if notes_dir is None:
        return None
    path = notes_path_for(notes_dir, stmt.ticker)
    if not path.is_file():
        return None
    return build_evidence(stmt, load_notes(path), lexicon)
