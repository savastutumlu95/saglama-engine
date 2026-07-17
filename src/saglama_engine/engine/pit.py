"""PIT (point-in-time) store v1 — sqlite, append-only by construction.

Every row records WHAT we knew WHEN, with the source bytes' sha256. Corrections
are NEW rows (the product's own correction doctrine: "hata sessizce silinmez");
UPDATE and DELETE are physically blocked by sqlite triggers on every table, so
even buggy future code cannot rewrite history.

Tables
------
* ``statements_seen``               — every parsed statement the engine ingested
* ``olcum_runs``                    — every computation result (full JSON kept)
* ``official_membership_snapshots`` — BIST katılım constituent rows per fetch
* ``divergence_cases``              — official-vs-ölçüm divergences per run

Default location: ``saglama/pipeline/data/pit/saglama.db``.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable

_PIPELINE_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = _PIPELINE_ROOT / "data" / "pit" / "saglama.db"

_TABLES = ("statements_seen", "olcum_runs", "official_membership_snapshots", "divergence_cases")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS statements_seen (
    id INTEGER PRIMARY KEY,
    ticker TEXT NOT NULL,
    period_end TEXT NOT NULL,
    unit TEXT,
    source_url TEXT,
    source_sha256 TEXT NOT NULL,
    parsed_file TEXT,
    seen_at TEXT NOT NULL,
    note TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS olcum_runs (
    id INTEGER PRIMARY KEY,
    ticker TEXT NOT NULL,
    period_end TEXT NOT NULL,
    period_label TEXT NOT NULL,
    ruleset_id TEXT NOT NULL,
    method_version TEXT NOT NULL,
    computed_at TEXT NOT NULL,
    status TEXT NOT NULL,
    gelir_pct REAL,
    varlik_pct REAL,
    borc_pct REAL,
    bounded INTEGER NOT NULL,
    statement_sha256 TEXT NOT NULL DEFAULT '',
    result_json TEXT NOT NULL,
    note TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS official_membership_snapshots (
    id INTEGER PRIMARY KEY,
    as_of TEXT NOT NULL,
    index_code TEXT NOT NULL,
    ticker TEXT NOT NULL,
    source_sha256 TEXT NOT NULL,
    snapshot_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS divergence_cases (
    id INTEGER PRIMARY KEY,
    ticker TEXT NOT NULL,
    computed_at TEXT NOT NULL,
    case_type TEXT NOT NULL,
    official_in INTEGER NOT NULL,
    official_as_of TEXT,
    olcum_status TEXT NOT NULL,
    olcum_period TEXT,
    method_version TEXT,
    detail TEXT DEFAULT '',
    source_sha256s TEXT DEFAULT '[]'
);
"""

_TRIGGER_TMPL = """
CREATE TRIGGER IF NOT EXISTS {t}_no_update BEFORE UPDATE ON {t}
BEGIN SELECT RAISE(ABORT, 'append-only: updates forbidden on {t}'); END;
CREATE TRIGGER IF NOT EXISTS {t}_no_delete BEFORE DELETE ON {t}
BEGIN SELECT RAISE(ABORT, 'append-only: deletes forbidden on {t}'); END;
"""


def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _jsonable(x: Any) -> Any:
    if isinstance(x, Decimal):
        return float(x)
    if isinstance(x, dict):
        return {k: _jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_jsonable(v) for v in x]
    return x


class PitStore:
    """Append-only sqlite store. All writes are INSERTs; triggers enforce it."""

    def __init__(self, path: Path | str = DEFAULT_DB_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(_SCHEMA)
        for t in _TABLES:
            self.conn.executescript(_TRIGGER_TMPL.format(t=t))
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "PitStore":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- statements ---------------------------------------------------------
    def record_statement(
        self,
        *,
        ticker: str,
        period_end: str,
        unit: str,
        source_url: str,
        source_sha256: str,
        parsed_file: str = "",
        note: str = "",
    ) -> int:
        cur = self.conn.execute(
            "INSERT INTO statements_seen (ticker, period_end, unit, source_url,"
            " source_sha256, parsed_file, seen_at, note)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (ticker.upper(), period_end, unit, source_url, source_sha256,
             parsed_file, _now_utc(), note),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    # -- olcum runs ---------------------------------------------------------
    def record_olcum(self, olcum: Any, statement_sha256: str = "", note: str = "") -> int:
        """Persist an :class:`~..engine.screens.OlcumResult` (full JSON kept)."""
        screens = {k: s for k, s in olcum.screens.items()}
        result = {
            "ticker": olcum.ticker,
            "period_end": olcum.period_end,
            "period_label": olcum.period_label,
            "ruleset_id": olcum.ruleset_id,
            "method_version": olcum.method_version,
            "computed_at": olcum.computed_at,
            "status": olcum.status,
            "bounded": olcum.bounded,
            "failing_screens": list(olcum.failing_screens),
            "notes": list(olcum.notes),
            "sources": [dict(s) for s in olcum.sources],
            "screens": {
                k: {
                    "screen_id": s.screen_id,
                    "numerator": str(s.numerator),
                    "denominator": str(s.denominator),
                    "ratio": str(s.ratio),
                    "value_pct": str(s.value_pct),
                    "threshold_pct": str(s.threshold_pct),
                    "grace_limit_pct": str(s.grace_limit_pct) if s.grace_limit_pct is not None else None,
                    "comparator": s.comparator,
                    "status": s.status,
                    "band_state": s.band_state,
                    "bounded": s.bounded,
                    "numerator_note": s.numerator_note,
                    "components": _jsonable(s.components),
                }
                for k, s in screens.items()
            },
        }
        cur = self.conn.execute(
            "INSERT INTO olcum_runs (ticker, period_end, period_label, ruleset_id,"
            " method_version, computed_at, status, gelir_pct, varlik_pct, borc_pct,"
            " bounded, statement_sha256, result_json, note)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                olcum.ticker, olcum.period_end, olcum.period_label,
                olcum.ruleset_id, olcum.method_version, olcum.computed_at,
                olcum.status,
                float(screens["gelir"].value_pct),
                float(screens["varlik"].value_pct),
                float(screens["borc"].value_pct),
                int(olcum.bounded), statement_sha256,
                json.dumps(result, ensure_ascii=False), note,
            ),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def previous_run_breached(
        self, ticker: str, ruleset_id: str, before_period_end: str
    ) -> bool | None:
        """Did the latest run BEFORE the given period breach any screen?

        Feeds :func:`..engine.screens.apply_grace_history`. Returns None when no
        earlier run exists (unknown ≠ False).
        """
        row = self.conn.execute(
            "SELECT result_json FROM olcum_runs WHERE ticker=? AND ruleset_id=?"
            " AND period_end < ? ORDER BY period_end DESC, id DESC LIMIT 1",
            (ticker.upper(), ruleset_id, before_period_end),
        ).fetchone()
        if row is None:
            return None
        result = json.loads(row["result_json"])
        return any(
            s.get("band_state") in ("asim_bant_ici", "asim_bant_ustu", "asim")
            for s in result.get("screens", {}).values()
        )

    # -- official membership -------------------------------------------------
    def record_membership_snapshot(
        self, rows: Iterable[tuple[str, str, str]], source_sha256: str
    ) -> int:
        """``rows`` = (as_of, index_code, ticker) triples from the BIST CSV."""
        ts = _now_utc()
        n = 0
        for as_of, index_code, ticker in rows:
            self.conn.execute(
                "INSERT INTO official_membership_snapshots (as_of, index_code,"
                " ticker, source_sha256, snapshot_at) VALUES (?,?,?,?,?)",
                (as_of, index_code, ticker.upper(), source_sha256, ts),
            )
            n += 1
        self.conn.commit()
        return n

    # -- divergences ---------------------------------------------------------
    def record_divergence(
        self,
        *,
        ticker: str,
        computed_at: str,
        case_type: str,
        official_in: bool,
        official_as_of: str,
        olcum_status: str,
        olcum_period: str,
        method_version: str,
        detail: str,
        source_sha256s: list[str],
    ) -> int:
        cur = self.conn.execute(
            "INSERT INTO divergence_cases (ticker, computed_at, case_type,"
            " official_in, official_as_of, olcum_status, olcum_period,"
            " method_version, detail, source_sha256s) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (ticker.upper(), computed_at, case_type, int(official_in),
             official_as_of, olcum_status, olcum_period, method_version, detail,
             json.dumps(source_sha256s)),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    # -- introspection --------------------------------------------------------
    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for t in _TABLES:
            out[t] = int(self.conn.execute(f"SELECT COUNT(*) c FROM {t}").fetchone()["c"])
        return out
