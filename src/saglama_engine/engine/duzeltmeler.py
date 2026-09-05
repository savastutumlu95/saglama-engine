"""Düzeltme günlüğü (D11 doktrini): yanlış hesap sessizce silinmez — düzeltilir,
tarihiyle ve kanıtıyla ilan edilir.

Kaynak: ``data/curated/duzeltmeler.json`` (elle derlenir; her satır kanıt
belgesinin yolunu ve sha256'sını taşır). İki işlem türü:

* ``olcum_geri_cekildi`` — şirketin ölçümü yayından ihtiyaten çekilir: ``olcum``
  null olur, ``olcum_durum`` = {class: "ihtiyat", detail: <gerekçe>}, kapsam ve
  sapma sayıları yeniden hesaplanır. Resmî endeks durumu sayfada kalır.
* ``not`` — ölçüm yayında kalır; şirket sayfasına tarihli not düşülür.

Bütün satırlar ``corrections.json`` olarak dışa aktarıma yazılır (yöntem
sayfasındaki kamuya açık günlük). Kaynaksız satır (sha256 yok) uydurma sayılır
ve atlanır — uyarıyla.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ACTIONS = ("olcum_geri_cekildi", "not")


def load_corrections(curated_dir: Path) -> list[dict[str, Any]]:
    path = curated_dir / "duzeltmeler.json"
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"[duzeltmeler] bozuk JSON — günlük yok sayıldı: {exc}", file=sys.stderr)
        return []
    out: list[dict[str, Any]] = []
    for e in data.get("entries", []):
        if e.get("action") not in ACTIONS:
            print(f"[duzeltmeler] bilinmeyen işlem atlandı: {e.get('action')!r}", file=sys.stderr)
            continue
        kanit = e.get("kanit") or {}
        if not (e.get("ticker") and e.get("date") and e.get("gerekce") and kanit.get("sha256")):
            print(f"[duzeltmeler] kanıtsız satır atlandı: {e.get('ticker')!r}", file=sys.stderr)
            continue
        out.append(e)
    return out


def _tr_tarih(iso: str) -> str:
    """2026-09-05 -> 05.09.2026 (metin içinde Türkçe tarih biçimi)."""
    parts = str(iso)[:10].split("-")
    return ".".join(reversed(parts)) if len(parts) == 3 else str(iso)


def retraction_reasons(entries: list[dict[str, Any]]) -> dict[str, str]:
    """ticker -> olcum_durum.detail metni (yalnız geri çekilenler)."""
    return {
        e["ticker"]: f"Ölçüm {_tr_tarih(e['date'])} tarihinde ihtiyaten geri çekildi. {e['ozet'] or e['gerekce']}"
        for e in entries
        if e["action"] == "olcum_geri_cekildi"
    }


def notes_by_ticker(entries: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for e in entries:
        out.setdefault(e["ticker"], []).append(e)
    return out


def contract_block(entries: list[dict[str, Any]], built_at: str) -> dict[str, Any]:
    return {"built_at": built_at, "entries": entries}
