"""PIT store tests — append-only discipline is physically enforced."""

from __future__ import annotations
import sqlite3
from pathlib import Path
import pytest
from saglama_engine.engine import compute_olcum, load_all, load_statement
from saglama_engine.engine.pit import PitStore

EXEMPLAR = Path(__file__).resolve().parents[1] / "tests" / "data" / "OTKAR_2024-06-30.json"


@pytest.fixture()
def store(tmp_path: Path):
    with PitStore(tmp_path / "pit" / "saglama.db") as s:
        yield s


@pytest.fixture(scope="module")
def olcum():
    rs = load_all()["tkbb_current"]
    return compute_olcum(load_statement(EXEMPLAR), rs)


def test_schema_created_with_all_tables(store):
    assert store.counts() == {
        "statements_seen": 0,
        "olcum_runs": 0,
        "official_membership_snapshots": 0,
        "divergence_cases": 0,
    }


def test_record_statement_and_olcum(store, olcum):
    store.record_statement(
        ticker="OTKAR", period_end="2024-06-30", unit="bin TL",
        source_url="https://www.otokar.com.tr/...", source_sha256="ab" * 32,
        parsed_file="OTKAR_2024-06-30.json",
    )
    rid = store.record_olcum(olcum, statement_sha256="ab" * 32)
    assert rid == 1
    row = store.conn.execute("SELECT * FROM olcum_runs").fetchone()
    assert row["ticker"] == "OTKAR"
    assert row["status"] == "degil"
    assert row["method_version"] == "tkbb_current@2025-08.v3"
    assert row["gelir_pct"] == 4.37
    assert row["varlik_pct"] == 5.69
    assert row["borc_pct"] == 52.75
    assert row["bounded"] == 1
    assert "faizli_borclar" in row["result_json"]


def test_updates_are_physically_blocked(store, olcum):
    store.record_olcum(olcum)
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        store.conn.execute("UPDATE olcum_runs SET status='uygun'")


def test_deletes_are_physically_blocked(store, olcum):
    store.record_olcum(olcum)
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        store.conn.execute("DELETE FROM olcum_runs")


def test_corrections_are_new_rows(store, olcum):
    store.record_olcum(olcum, note="ilk hesap")
    store.record_olcum(olcum, note="düzeltme: yeni satır, eski silinmez")
    assert store.counts()["olcum_runs"] == 2


def test_membership_snapshot_bulk(store):
    n = store.record_membership_snapshot(
        [("17/07/2026", "XKTUM", "ASELS"), ("17/07/2026", "XK030", "ASELS")],
        source_sha256="cd" * 32,
    )
    assert n == 2
    rows = store.conn.execute(
        "SELECT * FROM official_membership_snapshots ORDER BY id").fetchall()
    assert rows[0]["index_code"] == "XKTUM"
    assert rows[0]["source_sha256"] == "cd" * 32
    assert rows[0]["snapshot_at"].endswith("Z")


def test_previous_run_breached(store, olcum):
    # OTKAR 2024-06-30 run breaches (borc asim_bant_ustu)
    store.record_olcum(olcum)
    assert store.previous_run_breached("OTKAR", "tkbb_current", "2024-12-31") is True
    assert store.previous_run_breached("OTKAR", "tkbb_current", "2024-06-30") is None
    assert store.previous_run_breached("BAŞKA", "tkbb_current", "2025-01-01") is None


def test_divergence_case_row(store):
    rid = store.record_divergence(
        ticker="ASELS", computed_at="2026-07-17T12:00:00Z",
        case_type="resmi_uye_olcum_degil", official_in=True,
        official_as_of="2026-07-17", olcum_status="degil",
        olcum_period="2025/Yıllık", method_version="tkbb_current@2025-08.v2",
        detail="test", source_sha256s=["ab" * 32],
    )
    assert rid == 1
    row = store.conn.execute("SELECT * FROM divergence_cases").fetchone()
    assert row["official_in"] == 1
    assert '"' in row["source_sha256s"]  # JSON list
