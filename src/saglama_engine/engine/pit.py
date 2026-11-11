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
import re
import sqlite3
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable

from .fon_etiketi import fon_etiketlerini_uygula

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
    fetched_at TEXT,
    published_at TEXT,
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
    recorded_at TEXT,
    fetched_at TEXT,
    published_at TEXT,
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

# SQLite presents an unallocated rowid as -1 in BEFORE INSERT. Check ordinary
# collisions there, then reject explicit nonpositive IDs after allocation. The
# AFTER abort also rolls back the implicit deletion of a legacy id=-1 REPLACE.
_TRIGGER_TMPL = """
CREATE TRIGGER IF NOT EXISTS {t}_no_update BEFORE UPDATE ON {t}
BEGIN SELECT RAISE(ABORT, 'append-only: updates forbidden on {t}'); END;
CREATE TRIGGER IF NOT EXISTS {t}_no_delete BEFORE DELETE ON {t}
BEGIN SELECT RAISE(ABORT, 'append-only: deletes forbidden on {t}'); END;
CREATE TRIGGER IF NOT EXISTS {t}_no_replace BEFORE INSERT ON {t}
WHEN NEW.id != -1 AND EXISTS (SELECT 1 FROM {t} WHERE id = NEW.id)
BEGIN SELECT RAISE(ABORT, 'append-only: replacements forbidden on {t}'); END;
CREATE TRIGGER IF NOT EXISTS {t}_positive_id AFTER INSERT ON {t}
WHEN NEW.id <= 0
BEGIN SELECT RAISE(ABORT, 'append-only: positive ids required on {t}'); END;
"""

# Additive migration only. A legacy row's missing evidence stays NULL: insertion
# time cannot be reconstructed from computation time, publication, or file dates.
_ADDED_COLUMNS = {
    "statements_seen": ("fetched_at", "published_at"),
    "olcum_runs": ("recorded_at", "fetched_at", "published_at"),
}


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _utc(value: str, field: str) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"{field}: expected an aware ISO timestamp")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{field}: expected an aware ISO timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field}: timezone is required")
    return parsed.astimezone(timezone.utc)


def _utc_stamp(value: str, field: str) -> str:
    return _utc(value, field).isoformat().replace("+00:00", "Z")


def _sha256(value: str, field: str = "source_sha256") -> str:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-fA-F]{64}", value) is None:
        raise ValueError(f"{field}: a full SHA-256 document hash is required")
    return value.lower()


def _period(value: str) -> date:
    if not isinstance(value, str) or re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) is None:
        raise ValueError("period_end: expected YYYY-MM-DD")
    return date.fromisoformat(value)


def _source_times(
    fetched_at: str | None, published_at: str | None, *, no_later_than: str,
    period_end: str | None,
) -> tuple[str | None, str | None]:
    """Preserve missing evidence, normalize known stamps, reject future inputs."""
    cutoff = _utc(no_later_than, "no_later_than")
    period = _period(period_end) if period_end is not None else None
    if period is not None and period > cutoff.date():
        raise ValueError("period_end: statement period ends after the observation")
    fetched = _utc_stamp(fetched_at, "fetched_at") if fetched_at is not None else None
    published = _utc_stamp(published_at, "published_at") if published_at is not None else None
    for field, value in (("fetched_at", fetched), ("published_at", published)):
        if value is not None:
            instant = _utc(value, field)
            if instant > cutoff:
                raise ValueError(f"{field}: source evidence is after the observation")
            if period is not None and instant.date() < period:
                raise ValueError(f"{field}: source evidence precedes the statement period end")
    if fetched is not None and published is not None:
        if _utc(published, "published_at") > _utc(fetched, "fetched_at"):
            raise ValueError("published_at: publication cannot be after fetched_at")
    return fetched, published


def _source_time(source: dict[str, Any], field: str, explicit: str | None) -> str | None:
    existing = source.get(field)
    if existing is not None and explicit is not None:
        if _utc(existing, field) != _utc(explicit, field):
            raise ValueError(f"{field}: explicit timestamp conflicts with source evidence")
    return existing if explicit is None else explicit


def run_okuma_bekliyor(result_json: Any) -> bool:
    """Was a stored run's statement read pending? The same test as the page
    (web lib/okuma.ts kayitOkumaBekliyor, engine/okuma.py): the record's
    certainty is «okuma_bekliyor», or, unless it is «kesin», a screen's read is
    not proven complete (``okuma_tam`` false; results stored without that field
    say so by the screen's certainty «okuma_bekliyor» or by the pending sentence
    in its note). An unreadable result counts as not pending (the line keeps
    the status it always printed)."""
    try:
        d = json.loads(result_json) if isinstance(result_json, str) else result_json
    except (TypeError, ValueError):
        return False
    if not isinstance(d, dict):
        return False
    if d.get("certainty") == "okuma_bekliyor":
        return True
    if d.get("certainty") == "kesin":
        return False
    for s in (d.get("screens") or {}).values():
        if not isinstance(s, dict):
            continue
        if isinstance(s.get("okuma_tam"), bool):
            if not s["okuma_tam"]:
                return True
            continue
        if s.get("certainty") == "okuma_bekliyor" or "tablo yeniden okunacaktır" in str(s.get("numerator_note") or ""):
            return True
    return False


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
        for table, names in _ADDED_COLUMNS.items():
            existing = {r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})")}
            for name in names:
                if name not in existing:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} TEXT")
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
        fetched_at: str | None = None,
        published_at: str | None = None,
    ) -> int:
        seen_at = _now_utc()
        source_sha256 = _sha256(source_sha256)
        fetched_at, published_at = _source_times(
            fetched_at, published_at, no_later_than=seen_at, period_end=period_end,
        )
        cur = self.conn.execute(
            "INSERT INTO statements_seen (ticker, period_end, unit, source_url,"
            " source_sha256, parsed_file, seen_at, note, fetched_at, published_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (ticker.upper(), period_end, unit, source_url, source_sha256,
             parsed_file, seen_at, note, fetched_at, published_at),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    # -- olcum runs ---------------------------------------------------------
    def record_olcum(
        self, olcum: Any, statement_sha256: str = "", note: str = "", *,
        fetched_at: str | None = None, published_at: str | None = None,
    ) -> int:
        """Persist an :class:`~..engine.screens.OlcumResult` (full JSON kept)."""
        recorded_at = _now_utc()
        computed_at = _utc_stamp(olcum.computed_at, "computed_at")
        if _utc(computed_at, "computed_at") > _utc(recorded_at, "recorded_at"):
            raise ValueError("computed_at: measurement is in the future")
        source = olcum.sources[0] if olcum.sources else {}
        statement_sha256 = _sha256(statement_sha256 or source.get("sha256"), "statement_sha256")
        fetched_at, published_at = _source_times(
            _source_time(source, "fetched_at", fetched_at),
            _source_time(source, "published_at", published_at),
            no_later_than=computed_at, period_end=olcum.period_end,
        )
        for additional in olcum.sources[1:]:
            _sha256(additional.get("sha256"))
            _source_times(
                additional.get("fetched_at"), additional.get("published_at"),
                no_later_than=computed_at, period_end=None,
            )
        screens = {k: s for k, s in olcum.screens.items()}
        result = {
            "ticker": olcum.ticker,
            "period_end": olcum.period_end,
            "period_label": olcum.period_label,
            "ruleset_id": olcum.ruleset_id,
            "method_version": olcum.method_version,
            "computed_at": computed_at,
            "recorded_at": recorded_at,
            "fetched_at": fetched_at,
            "published_at": published_at,
            "statement_sha256": statement_sha256,
            "status": olcum.status,
            "bounded": olcum.bounded,
            "failing_screens": list(olcum.failing_screens),
            "notes": list(olcum.notes),
            "sources": [dict(s) for s in olcum.sources],
            "screens": {
                k: {
                    "screen_id": s.screen_id,
                    "denominator_kind": s.denominator_kind,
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
                    # interval side (v0.2): lower/upper bound, certainty, note evidence
                    "lower_pct": str(s.lower_pct_effective),
                    "upper_pct": str(s.value_pct),
                    "certainty": s.certainty,
                    "dipnot": _jsonable(s.dipnot),
                }
                for k, s in screens.items()
            },
            "certainty": olcum.certainty,
            "beyana_bagli_screens": list(olcum.beyana_bagli_screens),
        }
        # release 1o: the stored run carries fund-row labels the way the site prints them, without the fund's managing
        # company (engine/fon_etiketi.py; strings only, every number as computed). Rows recorded before stay as written
        result, _ = fon_etiketlerini_uygula(result)
        cur = self.conn.execute(
            "INSERT INTO olcum_runs (ticker, period_end, period_label, ruleset_id,"
            " method_version, computed_at, status, gelir_pct, varlik_pct, borc_pct,"
            " bounded, statement_sha256, result_json, note, recorded_at, fetched_at, published_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                olcum.ticker, olcum.period_end, olcum.period_label,
                olcum.ruleset_id, olcum.method_version, computed_at,
                olcum.status,
                float(screens["gelir"].value_pct),
                float(screens["varlik"].value_pct),
                float(screens["borc"].value_pct),
                int(olcum.bounded), statement_sha256,
                json.dumps(result, ensure_ascii=False), note, recorded_at, fetched_at, published_at,
            ),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def runs_for(self, ticker: str, ruleset_id: str) -> list[dict[str, Any]]:
        """Every recorded run for one ticker and ruleset, oldest first, as plain
        dicts of the summary columns (the page history is built from these; the
        full result_json stays in the store), plus ``okuma_bekliyor``: whether the
        run's statement read was pending (:func:`run_okuma_bekliyor`, release 1j,
        05.11.2026), so the history line can name the state the page showed."""
        rows = self.conn.execute(
            "SELECT computed_at, period_end, period_label, method_version, status,"
            " gelir_pct, varlik_pct, borc_pct, bounded, statement_sha256, result_json"
            " FROM olcum_runs WHERE ticker=? AND ruleset_id=?"
            " ORDER BY computed_at ASC, id ASC",
            (ticker.upper(), ruleset_id),
        )
        out = []
        for r in rows:
            d = dict(r)
            d["okuma_bekliyor"] = run_okuma_bekliyor(d.pop("result_json"))
            out.append(d)
        return out

    def previous_run_breached(
        self, ticker: str, ruleset_id: str, before_period_end: str, *,
        known_at: str | None = None,
    ) -> bool | None:
        """Did the latest run BEFORE the given period breach any screen?

        Feeds :func:`..engine.screens.apply_grace_history`. Returns None when no
        earlier run exists (unknown ≠ False). Pass ``known_at`` for historical
        decisions: both the source fetch and our insertion must be evidenced at
        or before that instant. Legacy rows with unknown times are excluded.
        Omitting it retains the current-history lookup, not a historical replay.
        """
        _period(before_period_end)
        cutoff = _utc(known_at, "known_at") if known_at is not None else None
        rows = self.conn.execute(
            "SELECT * FROM olcum_runs WHERE ticker=? AND ruleset_id=?"
            " AND period_end < ? ORDER BY period_end DESC, id DESC",
            (ticker.upper(), ruleset_id, before_period_end),
        )
        for row in rows:
            if cutoff is not None:
                try:
                    if any(
                        _utc(row[field], field) > cutoff
                        for field in ("computed_at", "recorded_at", "fetched_at")
                    ):
                        continue
                    if row["published_at"] is not None:
                        if _utc(row["published_at"], "published_at") > cutoff:
                            continue
                    _sha256(row["statement_sha256"], "statement_sha256")
                    if _utc(row["computed_at"], "computed_at") > _utc(row["recorded_at"], "recorded_at"):
                        continue
                    _source_times(
                        row["fetched_at"], row["published_at"],
                        no_later_than=row["computed_at"], period_end=row["period_end"],
                    )
                except ValueError:
                    continue
            try:
                result = json.loads(row["result_json"])
                if cutoff is not None:
                    sources = result["sources"]
                    if not isinstance(sources, list) or not sources:
                        return None
                    for index, source in enumerate(sources):
                        if not isinstance(source, dict):
                            return None
                        _sha256(source.get("sha256"))
                        fetched = (
                            _source_time(source, "fetched_at", row["fetched_at"])
                            if index == 0 else source.get("fetched_at")
                        )
                        published = (
                            _source_time(source, "published_at", row["published_at"])
                            if index == 0 else source.get("published_at")
                        )
                        if fetched is None:
                            return None
                        _source_times(
                            fetched, published, no_later_than=row["computed_at"], period_end=None,
                        )
                screens = result["screens"]
                states = [screens[k]["band_state"] for k in ("gelir", "varlik", "borc")]
            except (ValueError, TypeError, KeyError):
                return None
            # interval states (beyana_bagli / asim_kesin_bant_belirsiz) are KNOWN but
            # "breach not established": they neither start nor end the grace wait
            known_states = {"uygun", "yaklasiyor", "asim_bant_ici", "asim_bant_ustu", "asim",
                            "beyana_bagli", "asim_kesin_bant_belirsiz"}
            if any(not isinstance(state, str) or state not in known_states for state in states):
                return None
            return any(state in ("asim_bant_ici", "asim_bant_ustu", "asim") for state in states)
        return None

    # -- official membership -------------------------------------------------
    def record_membership_snapshot(
        self, rows: Iterable[tuple[str, str, str]], source_sha256: str
    ) -> int:
        """``rows`` = (as_of, index_code, ticker) triples from the BIST CSV."""
        source_sha256 = _sha256(source_sha256)
        ts = _now_utc()
        n = 0
        with self.conn:
            for as_of, index_code, ticker in rows:
                self.conn.execute(
                    "INSERT INTO official_membership_snapshots (as_of, index_code,"
                    " ticker, source_sha256, snapshot_at) VALUES (?,?,?,?,?)",
                    (as_of, index_code, ticker.upper(), source_sha256, ts),
                )
                n += 1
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
        computed_at = _utc_stamp(computed_at, "computed_at")
        if _utc(computed_at, "computed_at") > _utc(_now_utc(), "recorded_at"):
            raise ValueError("computed_at: divergence is in the future")
        source_sha256s = [_sha256(value) for value in source_sha256s]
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
