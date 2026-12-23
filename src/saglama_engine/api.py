"""The engine in plain English: measure one company, read the answer.

The modules under ``engine/`` keep the Turkish terms of the rule texts they carry out
(``docs/glossary.md`` explains them). This module gives them English names and nothing else:
no figure is computed here.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from .engine import compute_olcum, load_all, load_lexicon
from .engine.dipnot import DipnotEvidence, build_evidence, load_notes
from .engine.okuma import okuma_durumu
from .engine.rulesets import Ruleset
from .engine.screens import OlcumResult
from .engine.statements import ParsedStatement, load_statement

PACKAGE = Path(__file__).resolve().parent
_REPOSITORY = PACKAGE.parents[1]

# our name for each of the three ratios -> the name the rule texts use
RATIOS = {"debt": "borc", "assets": "varlik", "income": "gelir"}
VERDICTS = {
    "uygun": "within the limits",
    "yakin": "near a limit",
    "beyana_bagli": "depends on the company's declaration",
    "degil": "above a limit",
}


def data_dir(name: str) -> Path:
    """``rulesets`` or ``companies``: beside the source in a clone, inside the package once installed."""
    packaged = PACKAGE / name
    return packaged if packaged.is_dir() else _REPOSITORY / name


@dataclass(frozen=True)
class Ratio:
    """One ratio in percent. The true figure lies between ``lower`` and ``upper``."""

    name: str
    lower: Decimal
    upper: Decimal
    limit: Decimal
    verdict: str
    read_complete: bool
    numerator: Decimal
    denominator: Decimal


@dataclass(frozen=True)
class Measurement:
    ticker: str
    period_end: str
    unit: str
    verdict: str
    read_complete: bool
    ratios: dict[str, Ratio]
    document: dict[str, Any]
    statement: ParsedStatement
    notes: DipnotEvidence | None
    result: OlcumResult


def rules(name: str = "tkbb_current") -> Ruleset:
    """One rule set. ``tkbb_current`` is in force; ``bmd_legacy`` and ``aaoifi_ss21`` need a market value."""
    return load_all(data_dir("rulesets"))[name]


def measure(folder: Path) -> Measurement:
    """Measure the company whose ``statement.json`` and ``notes.json`` lie in ``folder``."""
    statement = load_statement(folder / "statement.json")
    notes = None
    if (folder / "notes.json").is_file():
        lexicon = load_lexicon(data_dir("rulesets") / "gelir_kalemleri.yaml")
        notes = build_evidence(statement, load_notes(folder / "notes.json"), lexicon)
    reading = okuma_durumu(statement)
    result = compute_olcum(statement, rules(), dipnot=notes, okuma_tam=reading.okuma_tam)
    ratios = {}
    for name, kind in RATIOS.items():
        screen = result.screens[kind]
        ratios[name] = Ratio(
            name=name,
            lower=screen.lower_pct_effective,
            upper=screen.upper_pct,
            limit=screen.threshold_pct,
            verdict=VERDICTS[screen.status],
            read_complete=screen.okuma_tam,
            numerator=screen.numerator,
            denominator=screen.denominator,
        )
    return Measurement(
        ticker=result.ticker,
        period_end=result.period_end,
        unit=statement.unit,
        verdict=VERDICTS[result.status],
        read_complete=all(r.read_complete for r in ratios.values()),
        ratios=ratios,
        document=dict(statement.sources[0]),
        statement=statement,
        notes=notes,
        result=result,
    )


def companies(root: Path | None = None) -> list[Path]:
    """The company folders of this repository, in alphabetical order."""
    base = root or data_dir("companies")
    return sorted(p for p in base.iterdir() if (p / "statement.json").is_file())


def published(folder: Path) -> dict[str, Any]:
    """What saglama.com printed for this company on the day ``read_at`` names."""
    data: dict[str, Any] = json.loads((folder / "published.json").read_text(encoding="utf-8"))
    return data
