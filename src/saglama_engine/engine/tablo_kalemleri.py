"""The lines of a ratio's numerator that no note row on the page shows (24.12.2026).

The record prints the rows of the notes that tie to their statement line. A line whose note is missing, unreadable or
unused is in the numerator with its whole amount, and until 24.12.2026 its amount stood nowhere on the page: the last
readers could not add up 486 of 975 numerators (LOGO 30.09.2026: 1.515.334 of 2.788.941 bin TL are shares in one
associate; PARSN: the whole numerator). This module names them: caption code, amount in the statement's own unit, PDF
page. ``belirleyici`` is the one undecided line, of a note or of this list, without which an open ratio would stay under its
threshold (ruling R0: the page names the deciding line). Nothing here changes a ratio, a bound or a status; the export
writes the list beside the note rows. Until the second candidate of 24.12.2026 «fark» was computed from the notes' own sums, so
50 printed tables still did not reach their numerator (the amounts named outside the form's lines had no row). ``fark`` and
``alt_fark`` are now what a reader gets who adds up the printed rows, and both are 0 on every record (tests/test_tablo_kalemleri.py).
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from .dipnot import clean_note_ref
from .screens import OlcumResult
from .statements import _IR_PARSER_COMPONENTS, _IR_PARSER_MAP, BORC_SUSPECTS, GELIR_SUSPECTS, VARLIK_SUSPECTS, ParsedStatement

KALEMLER = {"gelir": (*GELIR_SUSPECTS, "ozkaynak_yontemi_kar_zarar"), "varlik": VARLIK_SUSPECTS, "borc": BORC_SUSPECTS}
_TUREV = {"turev_araclar_varlik", "turev_araclar_yukumluluk"}
SIFIR = Decimal(0)


def _kodlar(kod: str) -> tuple[str, ...]:
    """the parser's codes of the statement rows one caption sums («finansal_yatirimlar» is printed in two sections)"""
    return (*_IR_PARSER_MAP.get(kod, (kod,)), *_IR_PARSER_COMPONENTS.get(kod, ()))


def _sayfalar(kod: str, line_items: Mapping[str, Any]) -> list[int]:
    satirlar = (line_items.get(k) for k in (kod, *_kodlar(kod)))
    return sorted({i["page"] for i in satirlar if isinstance(i, Mapping) and i.get("value") and isinstance(i.get("page"), int)})


def _belirleyici(s: Any, kalemler: list[dict[str, Any]], kullanilan: Mapping[str, Any], ekler: list[Mapping[str, Any]]) -> dict[str, Any] | None:
    """The line an open result hangs on: undecided, and without it the upper end no longer passes the threshold. Only when
    one line does it alone; where two or more could each do it, or none, the page names none. ``ekler``: the amounts the
    statement names outside the form's lines (``ParsedStatement.ek_suphe``); the form has no row for them, and the page says
    so. Income netted inside the year moves the total as well and has its own dated note: such a record names no line here."""
    esik, ust, alt = Decimal(str(s.threshold_pct)), Decimal(str(s.value_pct)), Decimal(str(s.lower_pct_effective))
    if s.status != "beyana_bagli" or alt >= esik or not getattr(s, "okuma_tam", True):
        return None
    if any(x.get("kural") == "donem_ici_netlesme" for x in ekler):
        return None
    adaylar = [{"kural": str(x["kural"]), "ad": "; ".join(q["etiket"] for q in x["parcalar"]) if x.get("parcalar") else str(x["label"]), "dipnot": x.get("dipnot") or None, "tutar": Decimal(str(x["value"])),
                "sayfalar": [x["sayfa"]] if isinstance(x.get("sayfa"), int) else [], "formda_yok": True}
               for x in ekler if x["kural"] in ("hasilat_ici_faiz", "imtiyaz_varligi", "finansman_kurulusuna_borc", "faizli_ticari_borc", "faizi_sahipsiz_ticari_borc",
                                                   "adsiz_yukumluluk", "satis_amacli_borc", "satis_amacli_varlik", "faizli_alacak", "ticari_borctaki_faiz")]
    adaylar += [{"kod": k["kod"], "tutar": Decimal(str(k["tutar"])), "sayfalar": k["sayfalar"]} for k in kalemler if k["sinif"] == "belirsiz"]
    for kod, blok in kullanilan.items():
        adaylar += [{"kod": kod, "ad": " ".join(str(r["label"]).split()), "dipnot": blok.get("dipnot_ref") or None, "tutar": Decimal(str(r["value"])),
                     "sayfalar": []} for r in blok.get("rows") or [] if r.get("category") == "belirsiz" and r.get("value", 0) > 0]
    # one item the note splits into its current and its non-current part, under one name and one footnote sign, is one item (TOASO note 8:
    # 1.585.218 + 4.846.096; last readers, 24.12.2026)
    tek: list[dict[str, Any]] = []
    for a in adaylar:
        ad = str(a.get("ad") or "")
        es = next((i for i, b in enumerate(tek) if a.get("kod") and b.get("kod") == a["kod"] and a.get("dipnot") and b.get("dipnot") == a["dipnot"] and len(ad) > 30 and ad.endswith("(*)")
                   and (str(b.get("ad")).endswith(ad) or ad.endswith(str(b.get("ad"))) and len(str(b.get("ad"))) > 30)), None)      # the parser cuts the first line of a long name
        if es is None:
            tek.append(a)
        else:
            tek[es] = {**max(tek[es], a, key=lambda x: len(str(x["ad"]))), "tutar": tek[es]["tutar"] + a["tutar"]}
    adaylar = tek

    def siz(tutar: Decimal) -> Decimal:
        # on the income side the line leaves the total too (toplam gelir), but the reader checks one subtraction: the numerator's
        return ((Decimal(str(s.numerator)) - tutar) / Decimal(str(s.denominator)) * 100).quantize(Decimal("0.01"), ROUND_HALF_UP)

    # two places of the report disagree and the difference alone carries the ratio over the threshold: that is what decides, not the
    # smaller of the two lines (OSTIM 30.06.2026: 1.657.125 TL; last readers, 24.12.2026)
    celisen = [x for x in ekler if x["kural"] == "celisen_dipnot" and siz(Decimal(str(x["value"]))) < esik < ust]
    if len(celisen) == 1:
        x = celisen[0]
        return {"kural": "celisen_dipnot", **({"dipnot": x["dipnot"]} if x.get("dipnot") else {}), "tutar": float(x["value"]),
                **({"sayfalar": [x["sayfa"]]} if isinstance(x.get("sayfa"), int) else {}), "satirsiz_pct": float(siz(Decimal(str(x["value"]))))}
    gecen = [{**a, "satirsiz_pct": siz(a["tutar"])} for a in adaylar if siz(a["tutar"]) < esik < ust]
    if not gecen and adaylar:
        # no line does it alone, but one makes more than half of the range: the page names it too (ENJSA, the interest inside revenue)
        b = max(adaylar, key=lambda a: a["tutar"])
        if (ust - siz(b["tutar"])) * 2 > ust - alt:
            return {k: (float(v) if isinstance(v, Decimal) else v) for k, v in {**b, "satirsiz_pct": siz(b["tutar"]), "cogu": True}.items() if v not in (None, [])}
    # one loan row would do it alone, but it stands among other loan rows of the same note that are open for the same reason (ALKLC note 5)
    borclar = [a for a in adaylar if a.get("ad") and str(a.get("kod") or "").endswith(("borclanmalar", "kv_kisimlari"))]
    if len(gecen) == 1 and len(borclar) > 1 and any(gecen[0].get("ad") == a["ad"] and gecen[0]["tutar"] == a["tutar"] for a in borclar) and len({a["dipnot"] for a in borclar}) == 1:
        t = sum((a["tutar"] for a in borclar), SIFIR)
        return {"kural": "borclanma_satirlari", **({"dipnot": borclar[0]["dipnot"]} if borclar[0]["dipnot"] else {}), "tutar": float(t),
                "satir_sayisi": len(borclar), "satirsiz_pct": float(siz(t))}
    if len(gecen) != 1:
        # two lines could each decide; when one of them has no row on the form, the page still may not send the reader to the form
        return {"formda_yok": True} if any(a.get("formda_yok") for a in gecen) else None
    b = gecen[0]
    return {k: (float(v) if isinstance(v, Decimal) else v) for k, v in b.items() if v not in (None, [])}


def _satirlar(ekran: str, s: Any, stmt: ParsedStatement, line_items: Mapping[str, Any]) -> list[dict[str, Any]]:
    """the lines of one numerator that no note row shows, each statement row with its own amount (current and non-current
    investments, short- and long-term payables apart: readers, 24.12.2026)"""
    notlar = (s.dipnot or {}).get("captions") or {}
    dipnot: dict[str, str | None] = {u["kod"]: u.get("dipnot") for c in notlar.values() for u in c.get("kullanilmayan") or []}
    olmayan = {u["kod"] for c in notlar.values() for u in c.get("kullanilmayan") or [] if u.get("olmayan_dipnot")}      # KOCMT: broken down elsewhere
    kapsanan: set[str] = set()
    for kod, c in notlar.items():
        if c.get("usable"):
            # a note whose rows reach the caption's whole amount covers both of its halves (ENKAI Not 13, one table for the two)
            tam = Decimal(str(c.get("statement_value") or 0)) + 2 >= stmt.captions.get(kod, SIFIR)
            kapsanan |= set(c.get("codes") or ()) | ({kod, *_kodlar(kod)} if tam or not c.get("codes") else set())
    kiralama: dict[str, Decimal] = {}
    for r in (s.components or {}).get("J_bilanco_kiralama_satirlari") or []:
        kiralama[str(r.get("code"))] = kiralama.get(str(r.get("code")), SIFIR) + Decimal(str(r.get("value") or 0))
    out = []
    for ana in KALEMLER[ekran]:
        deger = stmt.captions.get(ana, SIFIR)
        if deger <= 0:
            continue
        satir = {k: Decimal(str(line_items[k]["value"])) for k in _kodlar(ana)
                 if isinstance(line_items.get(k), Mapping) and line_items[k].get("value")}
        if sum(satir.values(), SIFIR) != deger:
            satir = {ana: deger}                    # a statement without the parser's rows, or one netted by the evidence
        for kod, tutar in satir.items():
            kalan = tutar - sum((kiralama.get(k, SIFIR) for k in ({kod} if kod != ana else {ana, *_kodlar(ana)})), SIFIR)
            if (kod in kapsanan and (kod != ana or not (satir.keys() - {ana}))) or kalan <= 0:
                continue
            basili = (line_items.get(kod) or {}).get("dipnot_ref") if isinstance(line_items.get(kod), Mapping) else None
            ref = dipnot[kod] if kod in dipnot else basili
            # the caption's own code, except where the statement prints its two halves (or several borrowing rows) apart
            ad = kod if len(satir) > 1 or kod.rpartition("_")[2] in ("donen", "duran", "kv", "uv") else ana
            x: dict[str, Any] = {"kod": ad, "tutar": float(kalan), "sayfalar": _sayfalar(kod, line_items), "sinif": "belirsiz"}
            if kalan < tutar:
                x["kiralama_dusuldu"] = True        # BIMAS p4: the line is 1.012.117 plus its leases
            if ana in _TUREV:
                # a screen on hold keeps its published lower bound (engine/bekletme.py): the line is then no proven one
                x["sinif"] = "faiz" if (s.components or {}).get("alt_sinir_turev_bilanco") else "belirsiz"
            elif ana in ("ozkaynak_yontemi_yatirimlar", "istirak_yatirimlari", "ozkaynak_yontemi_kar_zarar"):
                x["neden"] = "ortaklik_gelir" if ana == "ozkaynak_yontemi_kar_zarar" else "ortaklik"
            else:
                x["neden"] = "dokum_kullanilmadi" if ref or kod in olmayan else "dokum_yok"
                if ref:
                    x["dipnot"] = clean_note_ref(ref)
            parcalar = (line_items.get(kod) or {}).get("parcalar") if isinstance(line_items.get(kod), Mapping) else None
            if parcalar and kalan == tutar == sum((Decimal(str(q["tutar"])) for q in parcalar), SIFIR):
                out += [{**x, "tutar": float(q["tutar"]), "ad": q["etiket"], **({"dipnot": q["dipnot_ref"]} if q.get("dipnot_ref") else {})}
                        for q in parcalar if q["tutar"]]
                continue
            out.append(x)
    return out


def _ekler(ekran: str, stmt: ParsedStatement) -> list[dict[str, Any]]:
    """the amounts the statement itself names outside the form's lines (``ParsedStatement.ek_suphe``), one row each; the amount
    of a first half the nine months no longer show stands on no page, so its row names both reports"""
    out = []
    for e in stmt.ek_suphe:
        if e.get("ekran") != ekran or e.get("sayilmaz"):
            continue
        # several lines of one note added up (what is held for sale: GUBRF p. 18, cash and investments): each line under its own name
        for ad, tutar in [(q["etiket"], q["tutar"]) for q in e.get("parcalar") or ()] or [(e["label"], e["value"])]:
            out.append({k: v for k, v in {
                "kod": e["kural"], "ad": " ".join(str(ad).split()), "tur": e.get("tur"), "tutar": float(Decimal(str(tutar))),
                "sayfalar": [e["sayfa"]], "sinif": "belirsiz", "dipnot": clean_note_ref(e.get("dipnot")) or None,
                "neden": e["kural"], "once_sayfa": e.get("once_sayfa"), "once_donem": e.get("once_donem") or e.get("form_donem"),
            }.items() if v is not None})
    return out


def _denge(ekran: str, s: Any, stmt: ParsedStatement, notlar: Mapping[str, Any], satirlar: list[dict[str, Any]]) -> None:
    """The rows that carry an amount from one side to the other, so that a reader who adds the table up reaches both ends:
    a declared participation loan goes off the lower end and stays in the upper one, a deduction the note ties to no row the
    same way, and a lease the balance sheet prints inside a borrowing line comes off a note table that does not name it."""
    c = s.components or {}
    for q in c.get("alt_sinir_dusumleri") or []:
        # «ad» is the report's own label and stands in quotation marks on the page; «tarif» is our description of the amount and does not
        x = {"kod": f"alt_{q['tur']}", "ad" if q["ad"][:1].isupper() else "tarif": q["ad"], "sayfalar": [q["sayfa"]], "neden": f"alt_{q['tur']}"}
        if "ust" in q:                       # off both ends: from the proven part as far as it reaches, the rest from the undecided one
            acik = float(q["ust"]) - float(q["tutar"])
            satirlar += [{**x, "tutar": -v, "sinif": k} for v, k in ((float(q["tutar"]), "faiz"), (acik, "belirsiz")) if v]
            continue
        satirlar += [{**x, "tutar": -float(q["tutar"]), "sinif": "faiz"}, {**x, "tutar": float(q["tutar"]), "sinif": "belirsiz"}]
    if c.get("alt_sinir_beyan_dusumu"):
        x = float(c["alt_sinir_beyan_dusumu"])
        satirlar += [{"kod": "beyan_dusumu", "tutar": -x, "sayfalar": [], "sinif": "faiz", "neden": "beyan_dusumu"},
                     {"kod": "beyan_dusumu", "tutar": x, "sayfalar": [], "sinif": "belirsiz", "neden": "beyan_dusumu"}]
    if c.get("alt_sinir_beyan_sertifika"):
        x = float(c["alt_sinir_beyan_sertifika"])
        satirlar += [{"kod": "beyan_sertifika", "tutar": -x, "sayfalar": [], "sinif": "faiz", "neden": "beyan_sertifika"},
                     {"kod": "beyan_sertifika", "tutar": x, "sayfalar": [], "sinif": "belirsiz", "neden": "beyan_sertifika"}]
    indirim = [(b, r) for b in notlar.values() if b.get("usable") for r in b["rows"] if (r.get("okuma") or {}).get("dagitilmayan") or r.get("karsilik")]
    ust, _alt = _toplam(notlar, satirlar)
    fark = Decimal(str(s.numerator)) - ust
    for b, r in indirim:
        ref = b.get("dipnot_ref")
        if fark == -Decimal(str(r["value"])):
            satirlar.append({"kod": "dagitilmayan", "ad": r["label"], "tutar": -r["value"], "sinif": "belirsiz",
                             # a row the program read itself carries no page of its own: a note read from one page is that page (AEFES, KPEKS, SISE)
                             "sayfalar": [r["okuma"]["sayfa"]] if r.get("okuma") else list(b.get("pages") or [])[:1] if len(b.get("pages") or []) == 1 else [],
                             "neden": "dagitilmayan", **({"dipnot": ref} if ref else {})})
            return
    if ekran == "borc" and fark < 0 and -fark <= Decimal(str(c.get("J_bilanco_kiralama") or 0)):
        satirlar.append({"kod": "kiralama_dusumu", "tutar": float(fark), "sinif": "belirsiz", "neden": "kiralama_dusumu",
                         "sayfalar": sorted({r["page"] for r in c.get("J_bilanco_kiralama_satirlari") or [] if isinstance(r.get("page"), int)})})


def _toplam(notlar: Mapping[str, Any], satirlar: list[dict[str, Any]]) -> tuple[Decimal, Decimal]:
    """(upper end, lower end) as a reader adds the table up: the rows that are not «uygun», and the proven ones"""
    rows = [(Decimal(str(r["value"])), r["category"]) for b in notlar.values() if b.get("usable") for r in b["rows"]]
    rows += [(Decimal(str(x["tutar"])), x["sinif"]) for x in satirlar]
    return sum((v for v, k in rows if k != "uygun"), SIFIR), sum((v for v, k in rows if k == "faiz"), SIFIR)


def toplam_gelir_satirlari(stmt: ParsedStatement, line_items: Mapping[str, Any], payda: Decimal) -> list[dict[str, Any]]:
    """The rows total income is the sum of, each with its amount and page: the statement prints no such total, so a reader had to
    find the four amounts alone (outside review of 24.12.2026, no. 11; BIMAS p. 5). They add up to the denominator to the unit, or
    the list is empty and nothing is claimed."""
    out: list[dict[str, Any]] = []
    for kod in ("hasilat", *KALEMLER["gelir"]):
        tutar = stmt.captions.get(kod, SIFIR)
        if kod == "ozkaynak_yontemi_kar_zarar":
            tutar = max(tutar, SIFIR)                       # Rehber 4.3: a loss is not counted
        if tutar:
            sayfalar = _sayfalar(kod, line_items)
            # AMB-12: the statement prints this line net only; the amount is the gross income of its note, the page that of the net line
            net = [] if sayfalar else [x["page"] for x in stmt.net_income_lines if x.get("caption") == kod and isinstance(x.get("page"), int)]
            out.append({"kod": kod, "tutar": float(tutar), "sayfalar": sayfalar or net, **({"brut": True} if net else {})})
    geri = stmt.donem_ici_toplami()
    if geri:
        out.append({"kod": "donem_ici_netlesme", "tutar": float(geri), "sayfalar": sorted({x["sayfa"] for x in stmt.ek_suphe if x.get("kural") == "donem_ici_netlesme" and isinstance(x.get("sayfa"), int)})})
    return out if sum((Decimal(str(x["tutar"])) for x in out), SIFIR) == payda else []


def tablo_kalemleri(olcum: OlcumResult, stmt: ParsedStatement, line_items: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """screen -> {"kalemler": [{kod, tutar, sayfalar, sinif, neden, …}], "fark" / "alt_fark": what the printed table misses of
    the numerator and of the lower end, "belirleyici": the line an open result hangs on, or None}, amounts in the
    statement's own unit"""
    out: dict[str, dict[str, Any]] = {}
    for ekran in KALEMLER:
        s = olcum.screens[ekran]
        notlar = (s.dipnot or {}).get("captions") or {}
        kullanilan = {k: c for k, c in notlar.items() if c.get("usable")}
        kalemler = _satirlar(ekran, s, stmt, line_items)
        satirlar = kalemler + _ekler(ekran, stmt)
        _denge(ekran, s, stmt, notlar, satirlar)
        ust, alt = _toplam(notlar, satirlar)
        alt_pay = (s.components or {}).get("alt_sinir_pay")
        out[ekran] = {"kalemler": satirlar, "fark": float(Decimal(str(s.numerator)) - ust),
                      "alt_fark": 0.0 if alt_pay is None else float(Decimal(str(alt_pay)) - alt),
                      "belirleyici": _belirleyici(s, kalemler, kullanilan, [x for x in stmt.ek_suphe if x.get("ekran") == ekran and not x.get("sayilmaz")]),
                      **({"toplam_gelir": toplam_gelir_satirlari(stmt, line_items, Decimal(str(s.denominator)))} if ekran == "gelir" and "hasilat" in stmt.captions else {})}
    return out
