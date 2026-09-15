"""Engine errors — every failure mode is named and explained, never swallowed.

Doctrine (rulesets/README.md): silent assumptions are forbidden. When the engine
cannot compute honestly it raises one of these with a message that names exactly
what was missing or inconsistent. Callers (exporter, PIT recorder) report the
failure as a failure; they never substitute a fabricated number.
"""

from __future__ import annotations


class EngineError(RuntimeError):
    """Base class for all recompute-engine failures."""


class RulesetError(EngineError):
    """A ruleset YAML is missing required fields or is internally inconsistent."""


class StatementError(EngineError):
    """A parsed financial statement is missing required captions or malformed."""


class ZeroDenominatorError(EngineError):
    """A screen denominator (toplam varlıklar / toplam gelirler / piyasa değeri)
    is zero or negative — the ratio is undefined; there is no honest number."""


class InconsistentAdjustmentError(EngineError):
    """A declared adjustment exceeds the captions it adjusts (e.g. 4D > 4C sum):
    arithmetically impossible under the KAFİF form structure — refuse to compute."""


class MarketCapError(EngineError):
    """A market-cap-denominated ruleset was invoked without a usable, source-noted
    market cap input (or with a unit that does not match the statement's)."""


class DipnotError(EngineError):
    """A note-extraction file (``data/parsed/notes/<TICKER>.json``) is malformed or
    belongs to another company/period/document — the evidence is refused, never
    silently merged into a measurement."""
