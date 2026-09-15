"""Sağlama recompute engine.

Modules:
* ``rulesets``   — typed loader for ``saglama/rulesets/*.yaml`` (quoted-clause law)
* ``statements`` — parsed financial-statement input contract (KAFİF §7 captions)
* ``screens``    — the three-ratio calculator with the BOUNDED mechanic + grace band
* ``dipnot``     — note-row lexicon (``gelir_kalemleri.yaml``) + note evidence -> lower/upper bounds
* ``arindirma``  — purification oran + temettü-method helper
* ``pit``        — append-only point-in-time sqlite store
* ``export``     — one rule of the site exporter: a declared ratio against limit and band
"""

from .dipnot import (  # noqa: F401
    DipnotEvidence,
    Lexicon,
    build_evidence,
    load_evidence,
    load_lexicon,
    load_notes,
    normalise_label,
)
from .errors import (  # noqa: F401
    DipnotError,
    EngineError,
    InconsistentAdjustmentError,
    MarketCapError,
    RulesetError,
    StatementError,
    ZeroDenominatorError,
)
from .rulesets import Ruleset, Screen, load_all, load_ruleset  # noqa: F401
from .screens import (  # noqa: F401
    MissingKafifVerdict,
    OlcumResult,
    ScreenResult,
    apply_grace_history,
    compute_olcum,
    compute_screen,
    conservative_missing_verdict,
)
from .statements import (  # noqa: F401
    MarketCap,
    ParsedStatement,
    load_statement,
    parse_statement,
)
