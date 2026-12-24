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

Export contract: ``arindirma: {oran_pct|null, method: "temettu", note}``; where one open line of the revenue makes most of
the range, also ``alt_pct`` (the lower end) and ``satirsiz_pct`` (the upper end without that line). Every record whose two
ends lie a point or more apart carries ``alt_pct`` (24.12.2026): «a little above the true one» was untrue on 63 pages.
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
_IHTIYAT_NOTE = "İhtiyatlı hesaptır. Tutar gerçeğin üzerinde çıkabilir."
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


_KALEM_ADI = {"esas_faaliyet_diger_gelirler": "Esas faaliyetlerden diğer gelirler", "finansman_gelirleri": "Finansman gelirleri",
              "yatirim_faaliyet_gelirleri": "Yatırım faaliyetlerinden gelirler", "finans_sektoru_hasilati": "Finans sektörü faaliyetleri hasılatı",
              "ozkaynak_yontemi_kar_zarar": "Özkaynak yöntemiyle değerlenen yatırımların kârlarından paylar"}
_IKI_UC_ESIGI = 1   # percentage points: from here on the block gives both ends, whether or not one line makes the gap (24.12.2026)


def _iki_uclu(gelir: Any) -> bool:
    """Both ends are shown from one point of range on, and always where the income result itself depends on the declaration
    (FRMPL 4,98 to 5,45, MOGAN 4,71 to 5,49; last readers, 24.12.2026)."""
    alt, ust = Decimal(str(gelir.lower_pct_effective)), Decimal(str(gelir.value_pct))
    return bool(getattr(gelir, "okuma_tam", True)) and (ust - alt >= _IKI_UC_ESIGI or ust > alt and getattr(gelir, "status", None) == "beyana_bagli")


def _acik_satir(gelir: Any, kalemler: list[dict[str, Any]] | None = None, ek: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """One undecided line makes more than half of the income range: the block names it and gives the ratio without it. The
    lines: a row of a note, a statement line no note row shows (``kalemler``), and what the statement names outside the form's
    lines (``ek``, ParsedStatement.ek_suphe): interest inside revenue, the income of the first half that the third quarter took
    back (it stands in the denominator too: FONET, LINK, VANGD), two places that do not agree (OSTIM). Where two lines of about
    the same size make the gap together, both are named (AHGAZ)."""
    alt, ust = Decimal(str(gelir.lower_pct_effective)), Decimal(str(gelir.value_pct))
    if not _iki_uclu(gelir):
        return None
    pay, payda = Decimal(str(gelir.numerator)), Decimal(str(gelir.denominator))
    toplam_ek = Decimal(str((getattr(gelir, "components", None) or {}).get("ek_suphe") or 0))
    turler: dict[str, Decimal] = {}
    for x in ek or ([{"kural": "hasilat_ici_faiz", "value": toplam_ek}] if toplam_ek > 0 else []):
        turler[x["kural"]] = turler.get(x["kural"], Decimal(0)) + Decimal(str(x["value"]))
    satirlar = [(v, k, None) for k, v in turler.items()]
    for c in ((getattr(gelir, "dipnot", None) or {}).get("captions") or {}).values():
        if c.get("usable"):
            satirlar += [(Decimal(str(r["value"])), "satir", " ".join(str(r["label"]).split())) for r in c.get("rows") or []
                         if r.get("category") == "belirsiz" and r.get("value")]
    satirlar += [(Decimal(str(k["tutar"])), "satir", _KALEM_ADI[k["kod"]]) for k in kalemler or [] if k["sinif"] == "belirsiz" and k["kod"] in _KALEM_ADI]
    if not satirlar:
        return None

    def siz(*x: tuple[Decimal, str, str | None]) -> Decimal:
        t = sum((v for v, _, _ in x), Decimal(0))
        geri = sum((v for v, k, _ in x if k == "donem_ici_netlesme"), Decimal(0))
        return ((pay - t) / (payda - geri) * 100).quantize(_KURUS, ROUND_HALF_UP)

    satirlar.sort(key=lambda x: -x[0])
    b = satirlar[0]
    tek = siz(b)
    if b[0] <= 0:
        return None
    bas = f"Oran yüzde {format_pct_tr(alt)} ile {format_pct_tr(ust)} arasında; "
    if len(satirlar) > 1 and (ust - tek) * 3 < (ust - alt) * 2 and b[1] == satirlar[1][1] == "satir" and b[2] != satirlar[1][2]:
        iki = siz(b, satirlar[1])
        if iki >= alt and (ust - iki) * 10 > (ust - alt) * 9:
            return {"satirsiz_pct": float(iki), "cumle": (
                f"{bas}farkın neredeyse tamamı iki satırdan geliyor: «{b[2]}» ve «{satirlar[1][2]}». "
                f"İkisi de sayılmazsa oran en çok yüzde {format_pct_tr(iki)} olur.")}
    # the part of the same line that the third quarter took back is no other line (BYDNR, SAMAT; last readers, 24.12.2026)
    ad = next((str(x[2]) for x in satirlar if x[1] == "satir"), "")
    geri = [(Decimal(str(x["value"])), "donem_ici_netlesme", None) for x in ek or []
            if x.get("kural") == "donem_ici_netlesme" and " ".join(str(x.get("label") or "").split()).casefold() == ad.casefold()]
    if ad and geri:
        ikisi = siz(next(x for x in satirlar if x[1] == "satir"), *geri)
        if ikisi >= alt and (ust - ikisi) * 2 > ust - alt:
            return {"satirsiz_pct": float(ikisi), "cumle": (
                f"{bas}farkın büyük bölümü «{ad}» satırından ve bu satırın üçüncü çeyrekte geri alınan bölümünden geliyor. "
                f"İkisi de sayılmazsa oran en çok yüzde {format_pct_tr(ikisi)} olur.")}
    if tek < alt or (ust - tek) * 2 <= ust - alt:
        return None
    if b[1] == "donem_ici_netlesme":
        cumle = (f"{bas}farkın büyük bölümü, ilk yarıda yazılıp üçüncü çeyrekte geri alınan gelirden geliyor. "
                 f"Geri alınan tutar sayılmazsa oran en çok yüzde {format_pct_tr(tek)} olur.")
    elif b[1] == "celisen_dipnot":
        cumle = (f"{bas}farkın büyük bölümü, raporun iki yerinde farklı yazılan gelirden geliyor. "
                 f"Aradaki tutar sayılmazsa oran en çok yüzde {format_pct_tr(tek)} olur.")
    else:
        yer = "hasılatın içindeki faiz gelirinden geliyor" if b[1] != "satir" else f"«{b[2]}» satırından geliyor"
        cumle = f"{bas}farkın büyük bölümü tek bir satırdan, {yer}. O satır sayılmazsa oran en çok yüzde {format_pct_tr(tek)} olur."
    return {"satirsiz_pct": float(tek), "cumle": cumle}


def arindirma_block(olcum: OlcumResult | None, kalemler: list[dict[str, Any]] | None = None,
                    ek: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """The contract's ``arindirma`` block for a company page.

    ``oran_pct`` is the gelir screen's displayed percent (the UPPER bound of the
    interval); without an ölçüm there is no honest oran → null (missing = null,
    never fabricated). ``kalemler``: the income lines no note row shows (engine/tablo_kalemleri.py).
    """
    if olcum is None:
        return {
            "oran_pct": None,
            "method": METHOD,
            "note": _BASE_NOTE + " Bu şirket için henüz ölçüm yok; oran hesaplanmadı.",
        }
    gelir = olcum.screens["gelir"]
    note = _BASE_NOTE
    acik = _acik_satir(gelir, kalemler, ek)
    if acik:
        return {"oran_pct": float(gelir.value_pct), "alt_pct": float(gelir.lower_pct_effective), "satirsiz_pct": acik["satirsiz_pct"],
                "method": METHOD, "note": _BASE_NOTE + " " + acik["cumle"]}
    alt, ust = Decimal(str(gelir.lower_pct_effective)), Decimal(str(gelir.value_pct))
    if _iki_uclu(gelir):
        return {"oran_pct": float(ust), "alt_pct": float(alt), "method": METHOD, "note": _BASE_NOTE + " " + (
            f"Oran yüzde {format_pct_tr(alt)} ile {format_pct_tr(ust)} arasında; farkı, rapordan niteliği anlaşılamayan gelir satırları yapıyor.")}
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
