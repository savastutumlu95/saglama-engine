"""Every test runs without a release hold unless it names a hold file of its own.

A hold (``engine/bekletme.py``) keeps a published figure until its correction is confirmed. The
tests pin the rules themselves.
"""

from __future__ import annotations

import pytest

from saglama_engine.engine import bekletme


@pytest.fixture(autouse=True)
def _no_release_hold(tmp_path_factory, monkeypatch):
    monkeypatch.setenv(bekletme.PATH_ENV, str(tmp_path_factory.getbasetemp() / "no-holds.json"))
    bekletme.clear_cache()
    yield
    bekletme.clear_cache()
