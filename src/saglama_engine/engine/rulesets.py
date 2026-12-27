"""Ruleset loader — parses ``saglama/rulesets/*.yaml`` into typed rule objects.

Doctrine (rulesets/README.md): the YAML files are the SINGLE source of rulings —
thresholds, comparators, and the grace band live there with their primary-text
quotes. This loader carries them into typed objects and validates that every
screen the engine will compute has: an id, a quoted clause, a numeric threshold,
a comparator, and a mechanically recognizable denominator. A screen without a
quote does not enter the engine (doctrine #1); a screen whose denominator cannot
be recognized from its own text raises instead of guessing.

``method_version`` is the ruleset version id (``<ruleset_id>@<version>``) and is
stamped on every computation result and every export row.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path
import re
from typing import Any

import yaml

from .errors import RulesetError

# saglama/pipeline/saglama_engine/engine/rulesets.py -> saglama/
_SAGLAMA_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_RULESETS_DIR = _SAGLAMA_ROOT / "rulesets"

KNOWN_RULESET_FILES = ("tkbb_current.yaml", "bmd_legacy.yaml", "aaoifi_ss21.yaml")

# Semantic kind of each screen id — used to align the three regimes' differently
# named screens onto the export contract's {gelir, varlik, borc} axes. This is a
# naming map, not a ruling: thresholds/comparators still come from the YAML.
KIND_BY_SCREEN_ID: dict[str, str] = {
    # tkbb_current
    "mahzurlu_gelir": "gelir",
    "faizli_varliklar": "varlik",
    "faizli_borclar": "borc",
    # bmd_legacy
    "faizli_krediler": "borc",
    "faiz_getirili_nakit_menkul": "varlik",
    # aaoifi_ss21
    "interest_debt": "borc",
    "interest_deposits": "varlik",
    "impure_income": "gelir",
}

VALID_COMPARATORS = ("<=", "<")
DENOMINATOR_KINDS = ("total_income", "total_assets", "market_cap")


def _texts_of(node: Any) -> str:
    """Flatten a YAML subtree to a searchable lowercase string."""
    parts: list[str] = []

    def walk(x: Any) -> None:
        if isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
        elif x is not None:
            parts.append(str(x))

    walk(node)
    # casefold handles the Turkish text we search for (the keywords below appear
    # lowercase in the YAML prose already; casefold is belt-and-braces).
    return " ".join(parts).casefold()


def _denominator_kind(screen: dict[str, Any]) -> str:
    """Recognize the denominator from the screen's own text — never guessed.

    Priority: market cap > total assets > total income (a gelir screen's name
    also contains the word "gelir", so income is checked last).
    """
    hay = " ".join(
        [
            str(screen.get("name", "")),
            str(screen.get("kafif_formula", "")),
            _texts_of(screen.get("denominator", {})),
        ]
    ).casefold()
    if "piyasa değeri" in hay or "market capitalization" in hay:
        return "market_cap"
    if "toplam varlıklar" in hay or "aktif toplamı" in hay or "/ 5h" in hay:
        return "total_assets"
    if "toplam gelir" in hay:
        return "total_income"
    raise RulesetError(
        f"screen {screen.get('id')!r}: denominator not recognizable from the "
        "ruleset text (expected 'piyasa değeri' / 'toplam varlıklar' / 'toplam "
        "gelir') — refusing to guess"
    )


@dataclass(frozen=True)
class Screen:
    id: str
    kind: str                 # gelir | varlik | borc
    name: str
    threshold: Decimal        # e.g. Decimal("0.05")
    comparator: str           # "<=" (eşitlik uygun) or "<" (kesin küçüktür)
    denominator_kind: str     # total_income | total_assets | market_cap
    kafif_formula: str | None
    raw: dict[str, Any] = field(repr=False)

    @property
    def threshold_pct(self) -> Decimal:
        return self.threshold * 100


@dataclass(frozen=True)
class Ruleset:
    ruleset_id: str
    version: str
    status: str
    screens: dict[str, Screen]              # by kind: gelir/varlik/borc
    grace_tolerance: Decimal | None         # e.g. 0.10 (share of threshold); None = no band
    source_path: Path
    raw: dict[str, Any] = field(repr=False)

    @property
    def method_version(self) -> str:
        return f"{self.ruleset_id}@{self.version}"

    @property
    def has_grace_band(self) -> bool:
        return self.grace_tolerance is not None

    def grace_limit_pct(self, screen: Screen) -> Decimal | None:
        """Band ceiling in percent (eşik + eşiğin %10'u => 36.30 / 5.50)."""
        if self.grace_tolerance is None:
            return None
        return screen.threshold_pct * (Decimal(1) + self.grace_tolerance)


def _require(d: dict[str, Any], key: str, ctx: str) -> Any:
    if key not in d or d[key] is None:
        raise RulesetError(f"{ctx}: required field {key!r} missing")
    return d[key]


def _parse_screen(raw: dict[str, Any], ctx: str) -> Screen:
    sid = str(_require(raw, "id", ctx))
    sctx = f"{ctx} screen {sid!r}"
    name = str(_require(raw, "name", sctx))
    threshold_raw = _require(raw, "threshold", sctx)
    try:
        threshold = Decimal(str(threshold_raw))
    except Exception as exc:  # noqa: BLE001
        raise RulesetError(f"{sctx}: threshold {threshold_raw!r} is not numeric") from exc
    if not (Decimal(0) < threshold < Decimal(1)):
        raise RulesetError(f"{sctx}: threshold {threshold} outside (0,1)")
    comparator = str(_require(raw, "comparator", sctx))
    if comparator not in VALID_COMPARATORS:
        raise RulesetError(f"{sctx}: comparator {comparator!r} not in {VALID_COMPARATORS}")
    # doctrine #1: no quote, no engine entry
    quote = raw.get("quote")
    if not quote:
        raise RulesetError(f"{sctx}: no quoted clause — alıntısız kural motora giremez")
    if sid not in KIND_BY_SCREEN_ID:
        raise RulesetError(
            f"{sctx}: unknown screen id — add its semantic kind to "
            "KIND_BY_SCREEN_ID consciously (no silent default)"
        )
    return Screen(
        id=sid,
        kind=KIND_BY_SCREEN_ID[sid],
        name=name,
        threshold=threshold,
        comparator=comparator,
        denominator_kind=_denominator_kind(raw),
        kafif_formula=raw.get("kafif_formula"),
        raw=raw,
    )


def _validate_primary_quotes(quote: Any, sources: Any, ctx: str) -> None:
    """Require a locatable primary quotation; secondary reports are not rules.

    This validates the citation contract. Byte/hash verification belongs to the
    publication audit. Reading the actual primary text remains a separate
    research acceptance requirement; neither metadata nor hashes prove a quote.
    """
    quotes = quote if isinstance(quote, list) else [quote]
    if not quotes or not isinstance(sources, dict):
        raise RulesetError(f"{ctx}: primary quoted sources are required")
    for entry in quotes:
        if not isinstance(entry, dict) or not str(entry.get("text", "")).strip():
            raise RulesetError(f"{ctx}: empty or malformed primary quote")
        source = sources.get(entry.get("source"))
        web_page = isinstance(source, dict) and str(source.get("file", "")).endswith(".html")      # the exchange's calendar page has no page number
        if not entry.get("clause") or not (entry.get("pdf_page") or web_page):
            raise RulesetError(f"{ctx}: quote requires clause and pdf_page")
        if not isinstance(source, dict):
            raise RulesetError(f"{ctx}: quote source is not defined in sources")
        if not source.get("url") or not source.get("file"):
            raise RulesetError(f"{ctx}: primary source requires URL and archived file")
        if not re.fullmatch(r"[0-9a-fA-F]{64}", str(source.get("sha256", ""))):
            raise RulesetError(f"{ctx}: primary source requires SHA-256")
        if source.get("evidence_status", "VERIFIED") != "VERIFIED":
            raise RulesetError(f"{ctx}: primary source is not VERIFIED")
        try:
            fetched = datetime.fromisoformat(str(source.get("fetched_at", "")))
            if fetched.utcoffset() is None:
                raise ValueError("timezone missing")
        except ValueError as exc:
            raise RulesetError(f"{ctx}: source fetched_at requires an aware timestamp") from exc


# blocks of the method in force that state TKBB's or the exchange's rule: each stands on its quotation or the file is refused. The two
# comparison rulesets never answer on a page; there every quote that is present is checked, none is demanded beyond the screens'.
QUOTED_BLOCKS = {"tkbb_current": frozenset({"rate_rule", "activity_exclusions", "grace_band", "committee_override", "missing_form_rule", "purification"})}


def _validate_all_quotes(node: Any, sources: Any, ctx: str, required: frozenset[str]) -> None:
    """Every block that carries a quote, at any depth, and every block of :data:`QUOTED_BLOCKS` (the outside review of
    24.12.2026, no. 8: only the three screens and the band were checked; an emptied quote of the rate rule loaded)."""
    if isinstance(node, dict):
        if "quote" in node:
            _validate_primary_quotes(node["quote"], sources, ctx)
        for key, value in node.items():
            if key in required and value is not None and not (isinstance(value, dict) and value.get("quote")):
                raise RulesetError(f"{ctx}.{key}: no quoted clause — alıntısız kural motora giremez")
            if key != "quote":
                _validate_all_quotes(value, sources, f"{ctx}.{key}", required)
    elif isinstance(node, list):
        for i, value in enumerate(node):
            _validate_all_quotes(value, sources, f"{ctx}[{i}]", required)


def parse_ruleset(raw: dict[str, Any], source_path: Path) -> Ruleset:
    ctx = f"ruleset {source_path.name}"
    ruleset_id = str(_require(raw, "ruleset_id", ctx))
    version = str(_require(raw, "version", ctx))
    status = str(_require(raw, "status", ctx))
    screens_raw = _require(raw, "screens", ctx)
    if not isinstance(screens_raw, list) or not screens_raw:
        raise RulesetError(f"{ctx}: 'screens' must be a non-empty list")

    screens: dict[str, Screen] = {}
    for s in screens_raw:
        screen = _parse_screen(s, ctx)
        _validate_primary_quotes(s.get("quote"), raw.get("sources"), f"{ctx} {screen.id}")
        if screen.kind in screens:
            raise RulesetError(
                f"{ctx}: duplicate screen kind {screen.kind!r} "
                f"({screens[screen.kind].id!r} vs {screen.id!r})"
            )
        screens[screen.kind] = screen
    missing_kinds = {"gelir", "varlik", "borc"} - set(screens)
    if missing_kinds:
        raise RulesetError(f"{ctx}: missing screen kinds {sorted(missing_kinds)}")

    grace_tolerance: Decimal | None = None
    grace = raw.get("grace_band")
    if grace is not None:
        if "exceedance_tolerance" not in grace:
            raise RulesetError(
                f"{ctx}: grace_band present but without machine-readable "
                "'exceedance_tolerance' — add the numeric mirror of the quote"
            )
        _validate_primary_quotes(grace.get("quote"), raw.get("sources"), f"{ctx} grace_band")
        grace_tolerance = Decimal(str(grace["exceedance_tolerance"]))
        if not (Decimal(0) < grace_tolerance < Decimal(1)):
            raise RulesetError(f"{ctx}: exceedance_tolerance {grace_tolerance} outside (0,1)")

    _validate_all_quotes(raw, raw.get("sources"), ctx, QUOTED_BLOCKS.get(ruleset_id, frozenset()))
    return Ruleset(
        ruleset_id=ruleset_id,
        version=version,
        status=status,
        screens=screens,
        grace_tolerance=grace_tolerance,
        source_path=source_path,
        raw=raw,
    )


def load_ruleset(path: Path) -> Ruleset:
    if not path.is_file():
        raise RulesetError(f"ruleset file not found: {path}")
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise RulesetError(f"ruleset {path.name}: YAML parse failed: {exc}") from exc
    if not isinstance(raw, dict):
        raise RulesetError(f"ruleset {path.name}: top level must be a mapping")
    return parse_ruleset(raw, path)


def load_all(rulesets_dir: Path | None = None) -> dict[str, Ruleset]:
    """Load the three known regime files; missing file = hard error (no silent
    subset — PIT computations depend on knowing which regimes exist)."""
    d = rulesets_dir or DEFAULT_RULESETS_DIR
    out: dict[str, Ruleset] = {}
    for name in KNOWN_RULESET_FILES:
        rs = load_ruleset(d / name)
        out[rs.ruleset_id] = rs
    return out
