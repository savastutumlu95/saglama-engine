"""Arındırma (purification) — oran + temettü-bazlı tutar yardımcısı.

Kanon (T5 / web ARINDIRMA bloğu + Standart 3.6):

* Oran = mahzurlu gelir oranı, yani GELİR ekranının değeri (KAFİF adıyla
  "Katılım Finansı İlkelerine Uygun Olmayan Gelirlerinin Oranı").
* v0 hesap yöntemi = TEMETTÜ BAZLI: ``arındırma tutarı = brüt temettü × oran``
  (web kanonundaki formül birebir). TKBB'nin öne çıkardığı pay-gün yöntemi ve
  3.6.2 enflasyon-aşan-faiz matrahı yöntem sayfasında anlatılır; v0 tutarı bu
  indirimi UYGULAMAZ — ihtiyatlı yön: tutar gerçeğin üzerinde çıkabilir
  (AMBIGUITIES #5; ruleset purification.product_notes).
* Standart 3.6.1: temettü dağıtılması da şirketin kâr/zarar durumu da yükümlülüğü
  düşürmez — temettü-bazlı yardımcı yalnız TUTAR hesabına bir yöntemdir, oran
  temettüsüz dönemde de yayımlanır.

Export contract: ``arindirma: {oran_pct|null, method: "temettu", note}``.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from .screens import OlcumResult

_KURUS = Decimal("0.01")

METHOD = "temettu"

_BASE_NOTE = (
    "Arındırma tutarı = brüt temettü × mahzurlu gelir oranı (temettü bazlı "
    "yöntem). TKBB Standardı 3.6.1 gereği şirket zarar etse de, temettü "
    "dağıtılmasa da arındırma gerekir. Pay-gün yöntemi ve 3.6.2 enflasyon "
    "indirimi yöntem sayfasında anlatılır."
)
_IHTIYAT_NOTE = "İhtiyatlı hesaptır. Tutar gerçeğin biraz üzerinde çıkabilir."


def arindirma_block(olcum: OlcumResult | None) -> dict[str, Any]:
    """The contract's ``arindirma`` block for a company page.

    ``oran_pct`` is the gelir screen's displayed percent; without an ölçüm there
    is no honest oran → null (missing = null, never fabricated).
    """
    if olcum is None:
        return {
            "oran_pct": None,
            "method": METHOD,
            "note": _BASE_NOTE + " Bu şirket için henüz ölçüm yok; oran hesaplanmadı.",
        }
    gelir = olcum.screens["gelir"]
    note = _BASE_NOTE
    if gelir.bounded:
        note += " " + _IHTIYAT_NOTE
    return {
        "oran_pct": float(gelir.value_pct),
        "method": METHOD,
        "note": note,
    }


def temettu_arindirma_tutari(brut_temettu: Decimal | int | str, oran_pct: Decimal | int | str) -> Decimal:
    """``brüt temettü × oran`` — kuruşa yarım-yukarı yuvarlanır.

    Web kanon örneği: 1.200,00 ₺ × %1,9 = 22,80 ₺.
    """
    brut = Decimal(str(brut_temettu))
    oran = Decimal(str(oran_pct))
    if brut < 0:
        raise ValueError(f"brüt temettü negatif olamaz: {brut}")
    if oran < 0:
        raise ValueError(f"oran negatif olamaz: {oran}")
    return (brut * oran / 100).quantize(_KURUS, ROUND_HALF_UP)
