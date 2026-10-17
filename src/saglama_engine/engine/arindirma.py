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

from .dipnot import format_pct_tr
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
# a gelir read not proven complete (engine/okuma.py): the ratio rests on the items
# read, so neither the bound nor the direction of the amount is claimed (owner's
# decision, 17.10.2026: no certainty before the statement is read again)
_OKUMA_NOTE = "Oran okunan kalemlere dayanır; tablo yeniden okunacağı için oran ve tutar değişebilir."


def _aralik_note(gelir: Any) -> str:
    """Purification keeps using the UPPER bound and says so when an interval exists."""
    lower = gelir.lower_pct_effective
    if lower == gelir.value_pct:
        return ""
    if not getattr(gelir, "okuma_tam", True):
        # on a pending read the upper end of the items read is no bound and the
        # amount is not conservative: YUNSA 30.06.2026 reads 2,11 % against
        # about 3,57 % with note 22, MOBTL 2,52 % against about 5,26 % (recheck
        # 17.10.2026, finding 2). The note says what the amount is computed
        # from; _OKUMA_NOTE before it says the statement will be read again.
        return (
            f"Okunan kalemlerle ölçülen aralık yüzde {format_pct_tr(lower)} ile "
            f"{format_pct_tr(gelir.value_pct)} arasında; arındırma tutarı okunan kalemlerden "
            f"bulunan yüzde {format_pct_tr(gelir.value_pct)} ile hesaplanır."
        )
    return (
        f"Oran, ölçümün üst sınırıdır (alt sınır yüzde {format_pct_tr(lower)}); "
        "arındırma tutarı ihtiyaten üst sınırla hesaplanır. Şirket beyanı geldiğinde "
        "tutar düşebilir."
    )


def arindirma_block(olcum: OlcumResult | None) -> dict[str, Any]:
    """The contract's ``arindirma`` block for a company page.

    ``oran_pct`` is the gelir screen's displayed percent (the UPPER bound of the
    interval); without an ölçüm there is no honest oran → null (missing = null,
    never fabricated).
    """
    if olcum is None:
        return {
            "oran_pct": None,
            "method": METHOD,
            "note": _BASE_NOTE + " Bu şirket için henüz ölçüm yok; oran hesaplanmadı.",
        }
    gelir = olcum.screens["gelir"]
    note = _BASE_NOTE
    if not getattr(gelir, "okuma_tam", True):
        note += " " + _OKUMA_NOTE
    elif gelir.bounded:
        note += " " + _IHTIYAT_NOTE
    aralik = _aralik_note(gelir)
    if aralik:
        note += " " + aralik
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
