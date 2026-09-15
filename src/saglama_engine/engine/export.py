"""One rule of the site exporter: how a company's own declared ratios are set against
the threshold and the tolerance band. The forecast (``cagri.py``) reads its result.

The exporter itself writes the pages of saglama.com and is not in this repository.
"""

from __future__ import annotations

from typing import Any



def _beyan_degerlendirme(beyan: dict[str, Any], tkbb: Any) -> dict[str, Any] | None:
    """Judge the company's OWN declared ratios against the rule thresholds (the
    declaration is the company's claim; this only says on which side of the
    threshold and band the claim sits)."""
    if not beyan:
        return None
    out: dict[str, Any] = {"ekranlar": {}, "esik_ustu": False, "bant_ustu": False}
    for kind, key in (("gelir", "gelir_pct"), ("varlik", "varlik_pct"), ("borc", "borc_pct")):
        v = beyan.get(key)
        if v is None:
            continue
        screen = tkbb.screens[kind]
        thr = float(screen.threshold_pct)
        grace = tkbb.grace_limit_pct(screen)
        limit = float(grace) if grace is not None else thr
        state = "esik_ici" if float(v) <= thr else ("bant_ici" if float(v) <= limit else "bant_ustu")
        out["ekranlar"][kind] = {"beyan_pct": float(v), "threshold_pct": thr, "grace_pct": limit, "durum": state}
        if state != "esik_ici":
            out["esik_ustu"] = True
        if state == "bant_ustu":
            out["bant_ustu"] = True
    return out
