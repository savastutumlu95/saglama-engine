"""Ruleset loader tests: the three real regime files + validation failures."""

from __future__ import annotations
from decimal import Decimal
from pathlib import Path
import pytest
import yaml
from saglama_engine.engine.errors import RulesetError
from saglama_engine.engine.rulesets import (
    DEFAULT_RULESETS_DIR,
    load_all,
    load_ruleset,
    parse_ruleset,
)


@pytest.fixture(scope="module")
def rulesets():
    return load_all()


def test_default_dir_points_at_repo_rulesets():
    assert DEFAULT_RULESETS_DIR.name == "rulesets"
    assert (DEFAULT_RULESETS_DIR / "tkbb_current.yaml").is_file()


def test_loads_all_three_regimes(rulesets):
    assert set(rulesets) == {"tkbb_current", "bmd_legacy", "aaoifi_ss21"}


def test_method_versions_are_ruleset_version_ids(rulesets):
    assert rulesets["tkbb_current"].method_version == "tkbb_current@2025-08.v1"
    assert rulesets["bmd_legacy"].method_version == "bmd_legacy@2014-07.v1"
    assert rulesets["aaoifi_ss21"].method_version == "aaoifi_ss21@2004-05.v1"


def test_tkbb_screens_thresholds_and_denominators(rulesets):
    rs = rulesets["tkbb_current"]
    gelir, varlik, borc = rs.screens["gelir"], rs.screens["varlik"], rs.screens["borc"]
    assert gelir.id == "mahzurlu_gelir" and gelir.threshold == Decimal("0.05")
    assert varlik.id == "faizli_varliklar" and varlik.threshold == Decimal("0.33")
    assert borc.id == "faizli_borclar" and borc.threshold == Decimal("0.33")
    assert gelir.comparator == varlik.comparator == borc.comparator == "<="
    assert gelir.denominator_kind == "total_income"
    # THE regime marker: both asset and debt screens divide by TOTAL ASSETS
    assert varlik.denominator_kind == "total_assets"
    assert borc.denominator_kind == "total_assets"


def test_tkbb_grace_band_from_yaml(rulesets):
    rs = rulesets["tkbb_current"]
    assert rs.grace_tolerance == Decimal("0.10")
    assert rs.grace_limit_pct(rs.screens["borc"]) == Decimal("36.30")
    assert rs.grace_limit_pct(rs.screens["gelir"]) == Decimal("5.50")


def test_bmd_strict_comparator_and_mcap_denominators(rulesets):
    rs = rulesets["bmd_legacy"]
    assert rs.grace_tolerance is None  # no band in the kitapçık
    assert rs.screens["borc"].comparator == "<"          # '< %30' — kesin küçüktür
    assert rs.screens["borc"].threshold == Decimal("0.30")
    assert rs.screens["borc"].denominator_kind == "market_cap"
    assert rs.screens["varlik"].denominator_kind == "market_cap"
    assert rs.screens["gelir"].denominator_kind == "total_income"


def test_aaoifi_mcap_and_inclusive_comparator(rulesets):
    rs = rulesets["aaoifi_ss21"]
    assert rs.screens["borc"].comparator == "<="
    assert rs.screens["borc"].denominator_kind == "market_cap"
    assert rs.screens["varlik"].denominator_kind == "market_cap"
    assert rs.screens["gelir"].denominator_kind == "total_income"
    assert rs.grace_tolerance is None


# --------------------------------------------------------------------------- #
# validation failures
# --------------------------------------------------------------------------- #
def _minimal_raw() -> dict:
    return yaml.safe_load(
        (DEFAULT_RULESETS_DIR / "tkbb_current.yaml").read_text(encoding="utf-8")
    )


def test_missing_threshold_rejected(tmp_path: Path):
    raw = _minimal_raw()
    del raw["screens"][0]["threshold"]
    with pytest.raises(RulesetError, match="threshold"):
        parse_ruleset(raw, tmp_path / "broken.yaml")


def test_quoteless_screen_rejected(tmp_path: Path):
    raw = _minimal_raw()
    del raw["screens"][0]["quote"]
    with pytest.raises(RulesetError, match="alıntısız"):
        parse_ruleset(raw, tmp_path / "broken.yaml")


def test_unknown_screen_id_rejected(tmp_path: Path):
    raw = _minimal_raw()
    raw["screens"][0]["id"] = "yepyeni_ekran"
    with pytest.raises(RulesetError, match="KIND_BY_SCREEN_ID"):
        parse_ruleset(raw, tmp_path / "broken.yaml")


def test_bad_comparator_rejected(tmp_path: Path):
    raw = _minimal_raw()
    raw["screens"][0]["comparator"] = ">="
    with pytest.raises(RulesetError, match="comparator"):
        parse_ruleset(raw, tmp_path / "broken.yaml")


def test_grace_band_without_numeric_mirror_rejected(tmp_path: Path):
    raw = _minimal_raw()
    del raw["grace_band"]["exceedance_tolerance"]
    with pytest.raises(RulesetError, match="exceedance_tolerance"):
        parse_ruleset(raw, tmp_path / "broken.yaml")


def test_missing_file_rejected(tmp_path: Path):
    with pytest.raises(RulesetError, match="not found"):
        load_ruleset(tmp_path / "nope.yaml")
