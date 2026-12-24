"""Dönem çağrısı (period call): for every member of the official list, what the
rules say about the NEXT periodic valuation, from the company's own KAFİF
declaration and from our measured range.

Ground rules (all quoted in rulesets/tkbb_current.yaml):
* Standart 3.5 / Kural Seti 6.8.f: a ratio above its threshold but within the
  band (threshold + 10 %) is tolerated until the next periodic valuation; a
  ratio above the band loses eligibility at once; two consecutive valuations
  above a threshold remove the share.
* Kural Seti 6.8.b: a company with no or an incomplete KAFİF entry on the
  valuation day is assumed not to meet the criteria.
* Kural Seti 6.8.c / Rehber 9: the KAFİF committee may set the form aside when
  public sources contradict it.
* Observed practice (curated/kafif_formsuz_uyeler.json): participation-principle
  finance institutions whose KAP KAFİF tab is empty are nevertheless on the
  official list; for them the call follows the list, not 6.8.b. Each row carries
  the KAP link, the date the tab was read and the date of the official list.

The call therefore follows the declaration (that is what Borsa İstanbul reads);
our measurement adds a contradiction flag where the note evidence proves a
breach the company does not declare. Entries into the list are not predicted.

The block is written to ``site/cagri.json``. After the declaration cutoff the
rows are frozen into the curated directory so that the later grading compares
the published call, not a recomputation, with the announced list.
"""

from __future__ import annotations

import calendar
import json
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any

SCREENS = ("gelir", "varlik", "borc")
SCREEN_TR = {"gelir": "gelir oranı", "varlik": "varlık oranı", "borc": "borç oranı"}
CALLS = ("kalir", "bant_ici", "cikmasi_beklenir", "beyan_bekleniyor")
CALL_TR = {
    "kalir": "kalır",
    "bant_ici": "bant içinde, kalması beklenir",
    "cikmasi_beklenir": "çıkması beklenir",
    "beyan_bekleniyor": "beyan bekleniyor",
}
CLAUSES = ["Standart 3.5", "Kural Seti 6.8.b", "Kural Seti 6.8.c", "Kural Seti 6.8.e", "Kural Seti 6.8.f", "Rehber 9"]
# KAFİF formunun dört evet/hayır sorusu (KAP görünümündeki sırayla). Herhangi birine EVET cevabı, oranlardan
# bağımsız olarak Kural Seti 6.8.e ana sözleşme ve faaliyet şartını düşürür (EK 2026-09-30: MOBTL).
FAALIYET_TR = {
    "q1": "esas sözleşmede katılım finansı ilkelerine uygun olmayan faaliyet",
    "q2": "esas sözleşmede katılım finansı ilkelerine uygun olmayan imtiyaz",
    "q3": "Standart 1.5 ve Rehber 1.D'deki eylemleri destekleyen açıklama veya karar",
    "q4": "doğrudan katılım finansı ilkelerine aykırı faaliyet veya gelir",
}


def _pct(v: float) -> str:
    return "%" + f"{v:.2f}".replace(".", ",")


def business_days_before(day: date, n: int) -> date:
    """``n`` weekdays before ``day`` (public holidays are not modelled; the page
    says so). n=0 returns the last weekday on or before ``day``."""
    d = day
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    for _ in range(n):
        d -= timedelta(days=1)
        while d.weekday() >= 5:
            d -= timedelta(days=1)
    return d


def period_calendar(next_change: str) -> dict[str, str]:
    """Names and dates of the period that starts on ``next_change``
    (Kural Seti 2.16: KAFİF cutoff = fifth trading day before the first trading
    day of May or October; announcement at least two business days before)."""
    start = date.fromisoformat(next_change)
    first_trading = start
    while first_trading.weekday() >= 5:
        first_trading += timedelta(days=1)
    if start.month == 10:
        ad = f"Ekim {start.year} – Nisan {start.year + 1}"
    else:
        ad = f"Mayıs {start.year} – Eylül {start.year}"
    return {
        "ad": ad,
        "baslangic": start.isoformat(),
        "beyan_son_gunu": business_days_before(first_trading, 5).isoformat(),
        "ilan_beklenen": business_days_before(first_trading, 2).isoformat(),
    }


def expected_statement_period(next_change: str) -> str:
    """The audited statement a calendar-year company files for that valuation:
    the October period rests on 30 June (6A), the May period on 31 December."""
    start = date.fromisoformat(next_change)
    return f"{start.year}/6A" if start.month == 10 else f"{start.year - 1}/Yıllık"


FORMSUZ_FILE = "kafif_formsuz_uyeler.json"
_FORMSUZ_FIELDS = ("ticker", "tur", "kafif_url", "kafif_durumu", "resmi_liste_tarihi", "retrieved_at")


def load_formsuz(curated_dir: Path) -> dict[str, dict[str, Any]]:
    """Members admitted to the official list without a KAFİF form, keyed by
    ticker. An absent file means none; a malformed row is a hard error, so a
    typo can never silently turn a pending declaration into «kalır»."""
    path = Path(curated_dir) / FORMSUZ_FILE
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    out: dict[str, dict[str, Any]] = {}
    for row in data.get("uyeler") or []:
        missing = [k for k in _FORMSUZ_FIELDS if not row.get(k)]
        if missing:
            raise ValueError(f"{FORMSUZ_FILE}: row {row.get('ticker')!r} lacks {missing}")
        if row["kafif_durumu"] != "bos":
            raise ValueError(f"{FORMSUZ_FILE}: {row['ticker']} kafif_durumu must be 'bos'")
        if not str(row["kafif_url"]).startswith("https://www.kap.org.tr/tr/kfif/"):
            raise ValueError(f"{FORMSUZ_FILE}: {row['ticker']} kafif_url must be its KAP KAFİF tab")
        date.fromisoformat(row["resmi_liste_tarihi"])
        out[str(row["ticker"]).upper()] = row
    return out


def _fiscal_year_company(olcum: dict[str, Any] | None) -> bool:
    """A measured period label that is not a calendar quarter or year (e.g.
    "2026/06", "2026/4") marks a company whose fiscal year is not the calendar
    year; its latest declaration is taken as the current one."""
    if not olcum:
        return False
    p = str(olcum.get("period") or "")
    return bool(p) and not (p.endswith("A") or p.endswith("Yıllık"))


_AYLAR = ("Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık")


def donem_yazi(period: str) -> str:
    """A period label as a sentence prints it: «2026/6A» stays, «2026/04-09» is «1 Nisan – 30 Eylül 2026»."""
    m = re.fullmatch(r"(\d{4})/(\d{2})-(\d{2})", str(period or ""))
    if not m:
        return str(period)
    y, a, b = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return f"1 {_AYLAR[a - 1]} – {calendar.monthrange(y, b)[1]} {_AYLAR[b - 1]} {y}"


def _olcum_block(olcum: dict[str, Any] | None) -> dict[str, Any] | None:
    if not olcum:
        return None
    ekranlar: dict[str, Any] = {}
    for k in SCREENS:
        r = (olcum.get("ratios") or {}).get(k) or {}
        if not r:
            continue
        ekranlar[k] = {
            "lower_pct": r.get("lower_pct"),
            "upper_pct": r.get("upper_pct", r.get("value_pct")),
            "threshold_pct": r.get("threshold_pct"),
            "status": r.get("status"),
            # additive (17.10.2026): the read of this screen is proven complete; the
            # call page says «on the items read» otherwise (engine/okuma.py)
            "okuma_tam": r.get("okuma_tam", True),
        }
    return {"period": olcum.get("period"), "status": olcum.get("status"),
            "certainty": olcum.get("certainty"), "ekranlar": ekranlar}


def _beyan_block(beyan: dict[str, Any] | None) -> dict[str, Any] | None:
    if not beyan:
        return None
    d = beyan.get("degerlendirme") or {}
    return {
        "period": beyan.get("period"),
        "gelir_pct": beyan.get("gelir_pct"),
        "varlik_pct": beyan.get("varlik_pct"),
        "borc_pct": beyan.get("borc_pct"),
        "source_url": beyan.get("source_url"),
        "fetched_at": beyan.get("fetched_at"),
        "ekranlar": d.get("ekranlar") or {},
        "faaliyet": beyan.get("faaliyet") or {},
    }


def _worst(ekranlar: dict[str, Any], key: str) -> str | None:
    """Screen with the largest ratio to its threshold."""
    best, best_ratio = None, -1.0
    for k, e in ekranlar.items():
        v = e.get(key)
        thr = e.get("threshold_pct")
        if v is None or not thr:
            continue
        ratio = float(v) / float(thr)
        if ratio > best_ratio:
            best, best_ratio = k, ratio
    return best


def call_for(row: dict[str, Any], *, dayanak_donemi: str, as_of: date, beyan_son_gunu: date,
             formsuz: dict[str, Any] | None = None) -> dict[str, Any]:
    """One member's call. ``row`` is a universe company row (official, olcum,
    beyan with degerlendirme). ``formsuz`` is the member's row from
    ``kafif_formsuz_uyeler.json`` when the official list admits it without a
    KAFİF form; a current declaration, if one ever appears, still takes precedence."""
    olcum = _olcum_block(row.get("olcum"))
    beyan = _beyan_block(row.get("beyan"))
    fiscal = _fiscal_year_company(row.get("olcum"))
    current = bool(beyan and beyan["ekranlar"] and (beyan["period"] == dayanak_donemi or fiscal))
    after_cutoff = as_of > beyan_son_gunu

    out: dict[str, Any] = {
        "ticker": row["ticker"], "name": row.get("name") or row["ticker"],
        "cagri": None, "ekran": None, "gerekce": "", "beyan": beyan, "olcum": olcum,
        "beyan_guncel": current, "celiski": False, "celiski_notu": None,
    }

    # -- contradiction: note evidence proves a breach the declaration denies ---
    if olcum and olcum["status"] == "degil":
        for k, e in olcum["ekranlar"].items():
            lo, thr = e.get("lower_pct"), e.get("threshold_pct")
            if lo is None or thr is None or float(lo) <= float(thr):
                continue
            declared = (beyan or {}).get("ekranlar", {}).get(k) if current else None
            if declared and declared.get("durum") == "esik_ici":
                out["celiski"] = True
                out["celiski_notu"] = (
                    f"Dipnot kanıtı {SCREEN_TR[k]} için en az {_pct(float(lo))} gösteriyor; beyan "
                    f"{_pct(float(declared['beyan_pct']))}. Kural Seti 6.8.c: form ile kamuya açık kaynak "
                    f"çelişirse KAFİF Komitesi karar verir."
                )
                break

    if not current and formsuz:
        liste = date.fromisoformat(formsuz["resmi_liste_tarihi"]).strftime("%d.%m.%Y")
        out["cagri"] = "kalir"
        out["gerekce"] = (
            f"{formsuz['tur']}. KAP'taki KAFİF sekmesi boş olduğu hâlde pay {liste} tarihli resmî listede "
            "yer alıyor. Resmî liste bu kuruluşu formdan bağımsız değerlendirdiği için çağrı Kural Seti "
            "6.8.b yerine bu uygulamayı izler."
        )
        if olcum:
            out["ekran"] = _worst(olcum["ekranlar"], "upper_pct")
        return out

    if not current:
        if after_cutoff:
            out["cagri"] = "cikmasi_beklenir"
            out["gerekce"] = (
                f"Değerleme dönemi beyanı ({dayanak_donemi}) beyan son gününe kadar KAP'ta görünmedi; "
                "Kural Seti 6.8.b gereği kriterlerin sağlanmadığı varsayılır."
            )
        else:
            out["cagri"] = "beyan_bekleniyor"
            seen = f" Okunan son beyan {donem_yazi(beyan['period'])} dönemine ait." if beyan and beyan.get("period") else ""
            out["gerekce"] = (
                f"{dayanak_donemi} beyanı {beyan_son_gunu.strftime('%d.%m.%Y')} tarihine kadar verilebilir; "
                f"verilmezse Kural Seti 6.8.b gereği kriterlerin sağlanmadığı varsayılır.{seen}"
            )
        if olcum:
            k = _worst(olcum["ekranlar"], "upper_pct")
            out["ekran"] = k
        return out

    assert beyan is not None
    evet = [k for k in FAALIYET_TR if str((beyan.get("faaliyet") or {}).get(k) or "").strip().upper().startswith("EVET")]
    if evet:
        out["cagri"] = "cikmasi_beklenir"
        out["gerekce"] = (
            f"Şirketin {donem_yazi(beyan['period'])} KAFİF formu «{FAALIYET_TR[evet[0]]}» sorusuna EVET cevabı veriyor. "
            "Kural Seti 6.8.e endekse alınmayı ana sözleşme ve faaliyet ilkelerine uyuma bağlar; bu cevap "
            "oranlardan bağımsız olarak çıkışa işaret eder."
        )
        if olcum:
            out["ekran"] = _worst(olcum["ekranlar"], "upper_pct")
        return out
    ek = beyan["ekranlar"]
    ustu = [k for k, e in ek.items() if e.get("durum") == "bant_ustu"]
    ici = [k for k, e in ek.items() if e.get("durum") == "bant_ici"]
    fiscal_note = " Mali yılı takvim yılından farklı; okunan son beyan esas alındı." if fiscal and beyan["period"] != dayanak_donemi else ""
    if ustu:
        k = _worst({x: ek[x] for x in ustu}, "beyan_pct") or ustu[0]
        e = ek[k]
        out["cagri"], out["ekran"] = "cikmasi_beklenir", k
        out["gerekce"] = (
            f"Şirketin {donem_yazi(beyan['period'])} beyanında {SCREEN_TR[k]} {_pct(e['beyan_pct'])}; bant sınırı "
            f"{_pct(e['grace_pct'])} aşılmış. Standart 3.5 ve Kural Seti 6.8.f: aşım bant sınırını geçince "
            f"dönem sonu beklenmeksizin uygunluk kaybedilir.{fiscal_note}"
        )
    elif ici:
        k = _worst({x: ek[x] for x in ici}, "beyan_pct") or ici[0]
        e = ek[k]
        out["cagri"], out["ekran"] = "bant_ici", k
        out["gerekce"] = (
            f"Şirketin {donem_yazi(beyan['period'])} beyanında {SCREEN_TR[k]} {_pct(e['beyan_pct'])}; eşik "
            f"{_pct(e['threshold_pct'])} aşılmış, bant sınırı {_pct(e['grace_pct'])} aşılmamış. Standart 3.5: "
            f"bir sonraki değerlemeye kadar beklenir. Önceki değerlemede de aşım varsa Kural Seti 6.8.f gereği "
            f"çıkar; önceki beyan bu kayıtta okunmadı.{fiscal_note}"
        )
    else:
        k = _worst(ek, "beyan_pct")
        out["cagri"], out["ekran"] = "kalir", k
        out["gerekce"] = f"Şirketin {donem_yazi(beyan['period'])} beyanında üç oran da eşik içinde.{fiscal_note}"
        if out["celiski"]:
            out["gerekce"] += " Dipnot kanıtı beyanla çelişiyor; Komite karar vermezse resmî liste beyanı izler."
    return out


def build_cagri(companies: list[dict[str, Any]], tkbb: Any, *, as_of: date, donem: dict[str, str],
                formsuz: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    cal = period_calendar(donem["next_change"])
    dayanak = expected_statement_period(donem["next_change"])
    son = date.fromisoformat(cal["beyan_son_gunu"])
    esik = {k: float(tkbb.screens[k].threshold_pct) for k in SCREENS}
    bant = {k: float(tkbb.grace_limit_pct(tkbb.screens[k]) or tkbb.screens[k].threshold_pct) for k in SCREENS}
    formsuz = formsuz or {}
    uyeler = [
        call_for(c, dayanak_donemi=dayanak, as_of=as_of, beyan_son_gunu=son,
                 formsuz=formsuz.get(str(c["ticker"]).upper()))
        for c in companies if (c.get("official") or {}).get("in_katilim_tum")
    ]
    uyeler.sort(key=lambda r: (CALLS.index(r["cagri"]), r["ticker"]))
    ozet = {"uye": len(uyeler), **{c: sum(1 for r in uyeler if r["cagri"] == c) for c in CALLS},
            "celiski": sum(1 for r in uyeler if r["celiski"]),
            "beyan_guncel": sum(1 for r in uyeler if r["beyan_guncel"])}
    return {
        "donem": {"ad": cal["ad"], "baslangic": cal["baslangic"]},
        "hazirlandi": as_of.isoformat(),
        "beyan_son_gunu": cal["beyan_son_gunu"],
        "ilan_beklenen": cal["ilan_beklenen"],
        "dayanak_donemi": dayanak,
        "kural": {"esik": esik, "bant": bant, "maddeler": CLAUSES},
        "ozet": ozet,
        "uyeler": uyeler,
        "dondurulmus": False,
        "sonuc": None,
    }


# --------------------------------------------------------------------------- #
# freeze after the cutoff, grade after the announcement
# --------------------------------------------------------------------------- #
def frozen_path(curated_dir: Path, next_change: str) -> Path:
    return curated_dir / "cagri" / f"{next_change[:7]}.json"


def frozen_call_members(curated_dir: Path) -> dict[str, str]:
    """ticker -> name of every member of every frozen call
    (``curated/cagri/<YYYY-MM>.json``; the ``-sonuc-notlari`` files are not calls).
    A published call named these companies, so their records stay in the universe."""
    out: dict[str, str] = {}
    dizin = Path(curated_dir) / "cagri"
    if not dizin.is_dir():
        return out
    for path in sorted(dizin.glob("*.json")):
        if not re.fullmatch(r"\d{4}-\d{2}", path.stem):
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        uyeler = data.get("uyeler") if isinstance(data, dict) else None
        if not isinstance(uyeler, list):
            raise ValueError(f"{path.name}: a frozen call needs its «uyeler» list")
        for row in uyeler:
            ticker = str((row or {}).get("ticker") or "").upper()
            if not re.fullmatch(r"[A-Z0-9]{3,6}", ticker):
                raise ValueError(f"{path.name}: member row without a valid ticker: {row!r}")
            out.setdefault(ticker, str(row.get("name") or ""))
    return out


def period_start(next_change: str) -> date:
    """First day of the period that is running when the next change is ``next_change``."""
    nxt = date.fromisoformat(next_change)
    return date(nxt.year, 5, 1) if nxt.month == 10 else date(nxt.year - 1, 10, 1)


def members_at_start(current_members: set[str], donem_ici: list[dict[str, Any]], start: date) -> set[str]:
    """The Katılım Tüm list of the period's first day: today's list with every dated change made after that day taken
    back, newest first. A forecast is graded against the list it was about; a company that leaves in December does not
    turn October's right call into a wrong one (SEKUR and TUCLK, 01.12.2026)."""
    uyeler = set(current_members)
    for r in sorted(donem_ici, key=lambda r: r["etkin_tarih"], reverse=True):
        if "XKTUM" in r["endeksler"] and date.fromisoformat(r["etkin_tarih"]) > start:
            (uyeler.add if r["olay"] == "endeksten_cikarildi" else uyeler.discard)(r["kod"])
    return uyeler


def build_or_load(companies: list[dict[str, Any]], tkbb: Any, *, as_of: date, donem: dict[str, str],
                  curated_dir: Path, official_as_of: str | None = None,
                  current_members: set[str] | None = None,
                  donem_ici: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """``guncel``: the call for the next period, computed live until the
    declaration cutoff and then frozen under ``curated/cagri/<YYYY-MM>.json``
    (the grading later compares the published call, not a recomputation).
    ``onceki``: the previous period's frozen call, graded against the official
    list once that list carries the new period's date. ``donem_ici``: the dated changes
    between the reviews (engine/donemler.py), so the grade stays that of the period's first list."""
    path = frozen_path(curated_dir, donem["next_change"])
    fresh = build_cagri(companies, tkbb, as_of=as_of, donem=donem, formsuz=load_formsuz(curated_dir))
    son = date.fromisoformat(fresh["beyan_son_gunu"])
    if path.is_file():
        guncel = json.loads(path.read_text(encoding="utf-8"))
        guncel["dondurulmus"] = True
    elif as_of > son:
        path.parent.mkdir(parents=True, exist_ok=True)
        fresh["dondurulmus"] = True
        fresh["donduruldu"] = as_of.isoformat()
        path.write_text(json.dumps(fresh, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        guncel = fresh
    else:
        guncel = fresh
    onceki = None
    start = period_start(donem["next_change"])
    prev_path = curated_dir / "cagri" / f"{start.isoformat()[:7]}.json"
    if prev_path.is_file():
        onceki = json.loads(prev_path.read_text(encoding="utf-8"))
        onceki["dondurulmus"] = True
        if current_members is not None and official_as_of and date.fromisoformat(official_as_of) >= start:
            onceki["sonuc"] = grade(onceki, members_at_start(current_members, donem_ici or [], start), start.isoformat(),
                                    load_sonuc_notlari(curated_dir, start.isoformat()[:7]))
    return {"guncel": guncel, "onceki": onceki}


def load_sonuc_notlari(curated_dir: Path, donem: str) -> dict[str, str]:
    """Documented reasons for wrong calls of one period: curated/cagri/<YYYY-MM>-sonuc-notlari.json,
    {"nedenler": {TICKER: text}}. Absent file means no reasons; a malformed file is a hard error."""
    path = Path(curated_dir) / "cagri" / f"{donem}-sonuc-notlari.json"
    if not path.is_file():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    nedenler = data.get("nedenler")
    if not isinstance(nedenler, dict) or not all(isinstance(k, str) and isinstance(v, str) and v.strip()
                                                  for k, v in nedenler.items()):
        raise ValueError(f"{path.name}: «nedenler» must map tickers to non-empty texts")
    return {k.upper(): v.strip() for k, v in nedenler.items()}


def grade(block: dict[str, Any], new_members: set[str], ilan_tarihi: str,
          nedenler: dict[str, str] | None = None) -> dict[str, Any]:
    """Compare every published call with the announced list. A call of «kalır»
    or «bant içinde» expects membership; «çıkması beklenir» expects removal;
    «beyan bekleniyor» is not graded. ``nedenler`` carries a documented reason
    for a wrong call (curated, dated); it is attached only to wrong rows."""
    rows = []
    dogru = yanlis = belirsiz = 0
    for r in block["uyeler"]:
        actual = r["ticker"] in new_members
        if r["cagri"] == "beyan_bekleniyor":
            sonuc = "belirsiz"; belirsiz += 1
        else:
            expected = r["cagri"] in ("kalir", "bant_ici")
            sonuc = "dogru" if expected == actual else "yanlis"
            if sonuc == "dogru":
                dogru += 1
            else:
                yanlis += 1
        row = {"ticker": r["ticker"], "cagri": r["cagri"], "listede": actual, "sonuc": sonuc}
        if sonuc == "yanlis" and nedenler and nedenler.get(r["ticker"]):
            row["neden"] = nedenler[r["ticker"]]
        rows.append(row)
    return {"ilan": ilan_tarihi, "dogru": dogru, "yanlis": yanlis, "belirsiz": belirsiz,
            "satirlar": rows}
