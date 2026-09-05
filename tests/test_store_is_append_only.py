"""Synthetic PIT regressions; every database is temporary, never production."""

from dataclasses import replace
from decimal import Decimal
from hashlib import sha256
import json
import sqlite3
import pytest
from saglama_engine.engine import pit
from saglama_engine.engine.screens import OlcumResult, ScreenResult

HASH = sha256(b"SYNTHETIC PIT regression document").hexdigest()
NOW = "2026-09-05T12:00:00Z"
FETCHED = "2026-01-15T12:00:00Z"
COMPUTED = "2026-01-16T12:00:00Z"


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(pit, "_now_utc", lambda: NOW)
    with pit.PitStore(tmp_path / "pit.db") as result:
        yield result


@pytest.fixture
def olcum():
    screens = {
        kind: ScreenResult(
            screen_id=kind, kind=kind, denominator_kind="toplam_varliklar",
            numerator=Decimal(40), denominator=Decimal(100),
            ratio=Decimal("0.4"), value_pct=Decimal(40), threshold_pct=Decimal(33),
            grace_limit_pct=Decimal("36.3"), comparator="<=", status="degil",
            band_state="asim_bant_ustu", bounded=True, numerator_note="SYNTHETIC fixture",
        )
        for kind in ("gelir", "varlik", "borc")
    }
    return OlcumResult(
        ticker="TEST", period_end="2025-12-31", period_label="2025/Yıllık",
        ruleset_id="test", method_version="test@1", computed_at=COMPUTED, status="degil",
        screens=screens, bounded=True, failing_screens=tuple(screens),
        sources=({"sha256": HASH, "fetched_at": FETCHED,
                  "published_at": "2026-01-14T12:00:00Z",
                  "url": "https://example.com/synthetic.pdf"},),
    )


def record_statement(store, **overrides):
    args = dict(ticker="TEST", period_end="2025-12-31", unit="TL",
                source_url="https://example.com/synthetic.pdf", source_sha256=HASH)
    args.update(overrides)
    return store.record_statement(**args)


def seed_tables(store, olcum):
    record_statement(store)
    store.record_olcum(olcum)
    store.record_membership_snapshot([("2026-01-01", "XKTUM", "TEST")], HASH)
    store.record_divergence(
        ticker="TEST", computed_at=COMPUTED, case_type="resmi_uye_olcum_degil",
        official_in=True, official_as_of="2026-01-01", olcum_status="degil",
        olcum_period="2025/Yıllık", method_version="test@1", detail="SYNTHETIC fixture",
        source_sha256s=[HASH],
    )


@pytest.mark.parametrize("table", pit._TABLES)
@pytest.mark.parametrize("verb", ["INSERT OR REPLACE", "REPLACE"])
def test_replacement_cannot_rewrite_history_through_another_connection(store, olcum, table, verb):
    seed_tables(store, olcum)
    before = dict(store.conn.execute(f"SELECT * FROM {table}").fetchone())
    changed = dict(before, ticker="REWRITTEN")
    with sqlite3.connect(store.path) as other:
        other.execute("PRAGMA recursive_triggers=OFF")
        placeholders = ",".join("?" for _ in changed)
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            other.execute(
                f"{verb} INTO {table} ({','.join(changed)}) VALUES ({placeholders})",
                tuple(changed.values()),
            )
    assert dict(store.conn.execute(f"SELECT * FROM {table}").fetchone()) == before
    assert store.counts()[table] == 1


@pytest.mark.parametrize("table", pit._TABLES)
@pytest.mark.parametrize("action", ["UPDATE {table} SET ticker='REWRITTEN'", "DELETE FROM {table}"])
def test_all_tables_keep_existing_update_and_delete_guards(store, olcum, table, action):
    seed_tables(store, olcum)
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        store.conn.execute(action.format(table=table))
    assert store.counts()[table] == 1


def test_default_and_explicit_null_ids_append_but_negative_ids_do_not(store):
    record_statement(store)
    sql = ("INSERT INTO statements_seen (id,ticker,period_end,source_sha256,seen_at) "
           "VALUES (?,'TEST','2025-12-31',?,?)")
    for value in (-1, 0, -2):
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            store.conn.execute(sql, (value, HASH, NOW))
    store.conn.execute(sql, (None, HASH, NOW))
    record_statement(store)
    assert [row[0] for row in store.conn.execute("SELECT id FROM statements_seen")] == [1, 2, 3]


def test_legacy_unset_id_sentinel_does_not_block_normal_appends(tmp_path):
    db = tmp_path / "legacy-negative-id.db"
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE statements_seen (id INTEGER PRIMARY KEY, ticker TEXT NOT NULL, "
                     "period_end TEXT NOT NULL, unit TEXT, source_url TEXT, source_sha256 TEXT NOT NULL, "
                     "parsed_file TEXT, seen_at TEXT NOT NULL, note TEXT DEFAULT '')")
        for row_id in (-1, 1):
            conn.execute("INSERT INTO statements_seen(id,ticker,period_end,source_sha256,seen_at) "
                         "VALUES (?,'ORIGINAL','2025-12-31',?,?)", (row_id, HASH, NOW))
    with pit.PitStore(db) as upgraded:
        assert record_statement(upgraded) == 2
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            upgraded.conn.execute(
                "INSERT OR REPLACE INTO statements_seen(id,ticker,period_end,source_sha256,seen_at) "
                "VALUES (-1,'REWRITTEN','2025-12-31',?,?)", (HASH, NOW),
            )
        assert upgraded.conn.execute("SELECT ticker FROM statements_seen WHERE id=-1").fetchone()[0] == "ORIGINAL"


def test_multirow_replace_rolls_back_earlier_insert_when_later_row_collides(store):
    record_statement(store)
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        store.conn.execute(
            "INSERT OR REPLACE INTO statements_seen(id,ticker,period_end,source_sha256,seen_at) "
            "VALUES (2,'NEW','2025-12-31',?,?),(1,'REWRITTEN','2025-12-31',?,?)",
            (HASH, NOW, HASH, NOW),
        )
    assert store.counts()["statements_seen"] == 1
    assert store.conn.execute("SELECT ticker FROM statements_seen").fetchone()[0] == "TEST"


def test_source_times_are_distinct_utc_evidence(store, olcum):
    record_statement(store, fetched_at="2026-01-15T15:00:00+03:00",
                     published_at="2026-01-14T07:00:00-05:00")
    statement = store.conn.execute("SELECT * FROM statements_seen").fetchone()
    assert statement["seen_at"] == NOW
    assert statement["fetched_at"] == FETCHED
    assert statement["published_at"] == "2026-01-14T12:00:00Z"
    store.record_olcum(replace(olcum, computed_at="2026-01-16T15:00:00+03:00"))
    row = store.conn.execute("SELECT * FROM olcum_runs").fetchone()
    assert row["computed_at"] == COMPUTED
    assert row["recorded_at"] == NOW
    assert row["fetched_at"] == FETCHED
    assert row["statement_sha256"] == HASH
    payload = json.loads(row["result_json"])
    for field in ("computed_at", "recorded_at", "fetched_at", "published_at", "statement_sha256"):
        assert payload[field] == row[field]


@pytest.mark.parametrize("timestamp", ["2026-01-15", "2026-01-15T12:00:00", "yesterday", ""])
def test_naive_or_unreadable_fetch_stamps_are_refused(store, timestamp):
    with pytest.raises(ValueError, match="fetched_at"):
        record_statement(store, fetched_at=timestamp)
    assert store.counts()["statements_seen"] == 0


@pytest.mark.parametrize("overrides", [
    {"fetched_at": "2026-09-06T00:00:00Z"},
    {"fetched_at": FETCHED, "published_at": "2026-01-16T00:00:00Z"},
    {"fetched_at": "2025-12-30T00:00:00Z"},
    {"period_end": "2026-12-31"},
    {"period_end": "2025-13-31"},
])
def test_invalid_source_chronology_is_refused_before_insert(store, overrides):
    with pytest.raises(ValueError):
        record_statement(store, **overrides)
    assert store.counts()["statements_seen"] == 0


@pytest.mark.parametrize("computed", [
    "2026-01-16T12:00:00", "2026-09-06T00:00:00Z", "2026-01-15T11:59:59Z",
])
def test_measurement_cannot_precede_source_fetch_or_be_naive_or_future(store, olcum, computed):
    with pytest.raises(ValueError):
        store.record_olcum(replace(olcum, computed_at=computed))
    assert store.counts()["olcum_runs"] == 0


@pytest.mark.parametrize("value", ["", "sha256", "ab" * 31, "xy" * 32, None])
def test_statement_requires_full_document_hash(store, value):
    with pytest.raises(ValueError, match="SHA-256"):
        record_statement(store, source_sha256=value)
    assert store.counts()["statements_seen"] == 0


def test_measurement_without_hash_cannot_enter_history(store, olcum):
    with pytest.raises(ValueError, match="SHA-256"):
        store.record_olcum(replace(olcum, sources=()))
    assert store.counts()["olcum_runs"] == 0


def test_future_secondary_document_cannot_enter_measurement_history(store, olcum):
    future = {"sha256": HASH, "fetched_at": "2026-12-01T00:00:00Z",
              "published_at": "2026-11-01T00:00:00Z"}
    with pytest.raises(ValueError, match="source evidence is after"):
        store.record_olcum(replace(olcum, sources=(*olcum.sources, future)))
    assert store.counts()["olcum_runs"] == 0


def test_unknown_secondary_document_time_blocks_historical_replay(store, olcum):
    store.record_olcum(replace(olcum, sources=(*olcum.sources, {"sha256": HASH})))
    assert store.previous_run_breached("TEST", "test", "2026-03-31", known_at=NOW) is None


def test_imported_future_secondary_source_is_excluded_at_historical_read(store, olcum, monkeypatch):
    monkeypatch.setattr(pit, "_now_utc", lambda: COMPUTED)
    store.record_olcum(olcum)
    row = dict(store.conn.execute("SELECT * FROM olcum_runs").fetchone())
    row.pop("id")
    payload = json.loads(row["result_json"])
    payload["sources"].append({"sha256": HASH, "fetched_at": "2026-12-01T00:00:00Z"})
    row["result_json"] = json.dumps(payload)
    store.conn.execute(
        f"INSERT INTO olcum_runs ({','.join(row)}) VALUES ({','.join('?' for _ in row)})",
        tuple(row.values()),
    )
    assert store.previous_run_breached("TEST", "test", "2026-03-31",
                                      known_at="2026-01-20T12:00:00Z") is None


@pytest.mark.parametrize("field", ["fetched_at", "published_at"])
def test_explicit_timestamp_cannot_override_conflicting_source_evidence(store, olcum, field):
    with pytest.raises(ValueError, match="conflicts with source evidence"):
        store.record_olcum(olcum, **{field: "2026-01-13T00:00:00Z"})
    assert store.counts()["olcum_runs"] == 0


def test_known_at_excludes_later_corrections_and_backdated_insertions(store, olcum, monkeypatch):
    monkeypatch.setattr(pit, "_now_utc", lambda: "2026-01-16T12:00:00Z")
    store.record_olcum(olcum)
    clear = {kind: replace(s, band_state="uygun", status="uygun")
             for kind, s in olcum.screens.items()}
    monkeypatch.setattr(pit, "_now_utc", lambda: "2026-02-01T00:00:00Z")
    store.record_olcum(replace(olcum, screens=clear, status="uygun"))
    assert store.previous_run_breached("TEST", "test", "2026-03-31",
                                      known_at="2026-01-20T12:00:00Z") is True
    assert store.previous_run_breached("TEST", "test", "2026-03-31",
                                      known_at="2026-02-01T03:00:00+03:00") is False
    assert store.counts()["olcum_runs"] == 2


def test_unknown_fetch_time_is_never_guessed_from_date(store, olcum):
    old_source = {"sha256": HASH, "date": "2026-01-01"}
    store.record_olcum(replace(olcum, sources=(old_source,)))
    row = store.conn.execute("SELECT fetched_at,published_at FROM olcum_runs").fetchone()
    assert tuple(row) == (None, None)
    assert store.previous_run_breached("TEST", "test", "2026-03-31") is True
    assert store.previous_run_breached("TEST", "test", "2026-03-31", known_at=NOW) is None


def test_historical_boundary_uses_full_instant_not_calendar_day(store, olcum, monkeypatch):
    monkeypatch.setattr(pit, "_now_utc", lambda: "2026-01-16T12:00:00Z")
    store.record_olcum(olcum)
    assert store.previous_run_breached("TEST", "test", "2026-03-31",
                                      known_at="2026-01-16T11:59:59.999999Z") is None
    assert store.previous_run_breached("TEST", "test", "2026-03-31",
                                      known_at="2026-01-16T12:00:00Z") is True
    with pytest.raises(ValueError, match="known_at"):
        store.previous_run_breached("TEST", "test", "2026-03-31", known_at="2026-01-16")


@pytest.mark.parametrize("payload", [
    "{}", "null", "invalid json", '{"screens":{"borc":{"band_state":"uygun"}}}',
    json.dumps({"screens": {kind: {"band_state": []} for kind in ("gelir", "varlik", "borc")}}),
])
def test_missing_or_corrupt_screen_history_is_unknown_not_no_breach(store, olcum, payload):
    store.record_olcum(olcum)
    # Append a malformed imported correction; never UPDATE the original result.
    original = dict(store.conn.execute("SELECT * FROM olcum_runs").fetchone())
    original.pop("id")
    original["result_json"] = payload
    store.conn.execute(
        f"INSERT INTO olcum_runs ({','.join(original)}) VALUES ({','.join('?' for _ in original)})",
        tuple(original.values()),
    )
    assert store.previous_run_breached("TEST", "test", "2026-03-31", known_at=NOW) is None


def test_recording_retains_subsecond_precision(store, olcum, monkeypatch):
    stamp = "2026-01-16T12:00:00.456789Z"
    monkeypatch.setattr(pit, "_now_utc", lambda: stamp)
    store.record_olcum(replace(olcum, computed_at="2026-01-16T12:00:00.123456Z"))
    assert store.previous_run_breached("TEST", "test", "2026-03-31",
                                      known_at="2026-01-16T12:00:00.456788Z") is None
    assert store.previous_run_breached("TEST", "test", "2026-03-31", known_at=stamp) is True


def test_membership_iterator_failure_rolls_back_whole_snapshot(store):
    def rows():
        yield "2026-01-01", "XKTUM", "TEST"
        raise ValueError("SYNTHETIC broken source row")

    with pytest.raises(ValueError, match="broken source"):
        store.record_membership_snapshot(rows(), HASH)
    # A later successful write must not accidentally commit the partial snapshot.
    record_statement(store)
    assert store.counts()["official_membership_snapshots"] == 0


def test_legacy_schema_migrates_additively_without_rewriting_row(tmp_path, monkeypatch):
    db = tmp_path / "legacy.db"
    with sqlite3.connect(db) as conn:
        conn.executescript("""
            CREATE TABLE olcum_runs (
                id INTEGER PRIMARY KEY, ticker TEXT NOT NULL, period_end TEXT NOT NULL,
                period_label TEXT NOT NULL, ruleset_id TEXT NOT NULL, method_version TEXT NOT NULL,
                computed_at TEXT NOT NULL, status TEXT NOT NULL, gelir_pct REAL, varlik_pct REAL,
                borc_pct REAL, bounded INTEGER NOT NULL, statement_sha256 TEXT NOT NULL DEFAULT '',
                result_json TEXT NOT NULL, note TEXT DEFAULT ''
            );
            CREATE TRIGGER legacy_no_update BEFORE UPDATE ON olcum_runs
            BEGIN SELECT RAISE(ABORT,'append-only'); END;
            CREATE TRIGGER legacy_no_delete BEFORE DELETE ON olcum_runs
            BEGIN SELECT RAISE(ABORT,'append-only'); END;
        """)
        conn.execute(
            "INSERT INTO olcum_runs VALUES (1,'TEST','2025-12-31','2025/Yıllık','test','test@1',"
            "?,'degil',40,40,40,1,?,?, 'legacy')",
            (COMPUTED, HASH, json.dumps({"screens": {"borc": {"band_state": "asim_bant_ustu"}}})),
        )
        before = conn.execute("SELECT * FROM olcum_runs").fetchone()
    monkeypatch.setattr(pit, "_now_utc", lambda: NOW)
    for _ in range(2):  # migration is idempotent
        with pit.PitStore(db) as reopened:
            after = tuple(reopened.conn.execute("SELECT * FROM olcum_runs").fetchone())
            assert after[:len(before)] == before
            assert after[len(before):] == (None, None, None)
            assert reopened.previous_run_breached("TEST", "test", "2026-03-31", known_at=NOW) is None
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                reopened.conn.execute("UPDATE olcum_runs SET status='uygun'")
