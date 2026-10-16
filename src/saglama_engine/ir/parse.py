"""The debt-line part of the statement reader, cut out of a longer file.

The full reader (about 6,300 lines) turns a company's PDF into the parsed statement
this engine measures. It is not in this repository; the README says why. This file
holds only what decides how one printed debt line is placed, the part where the
3.38 % mistake of 5 September 2026 happened. The definitions are the reader's own,
word for word. ``debt_lines.py`` shows them at work.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal

PARSER_VERSION = "0.4.17"

# --------------------------------------------------------------------------- #
# Turkish text normalization
# --------------------------------------------------------------------------- #
_TR_MAP = str.maketrans({"ı": "i", "İ": "i", "ş": "s", "ğ": "g", "ç": "c",
                         "ö": "o", "ü": "u", "â": "a", "î": "i", "û": "u"})


def norm(s: str) -> str:
    """Aggressive Turkish-safe normalization -> ascii-ish lowercase."""
    s = unicodedata.normalize("NFD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.translate(_TR_MAP).lower()
    s = re.sub(r"[​­]", "", s)          # zero-width / soft hyphen
    s = re.sub(r"[^a-z0-9 %/().,+-]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


_DIPNOT_TOKEN = re.compile(r"^\d{1,2}([.,]\d{1,2}){0,3}$")
_BRACKET_DIPNOT = re.compile(r"^\[(\d{1,2}([.,]\d{1,2}){0,3})\]$")

# "7-18" (IHYAY/KRSTL/MEKAG 30.06.2026): two note numbers joined by a dash is a
# reference to both notes; it can never be an amount.
_RANGE_DIPNOT = re.compile(r"^[1-9]\d?-[1-9]\d?$")

# Nil markers issuers print for an empty cell. The double dash is as common as
# the single one; a bare note number followed by ANY of these is a dipnot ref,
# never an amount (0.4.15: the double dash was missing from the dipnot test, so
# "18  --  11.778.822" read the note number 18 as the current-period amount).
_NIL_TOKENS = frozenset({"-", "–", "—", "−", "--"})


def parse_amount(tok: str) -> float | int | None:
    """Parse one Turkish-formatted amount token; None when not an amount.

    A leading minus glued to a formatted amount ("-44.195", IMASM 30.06.2026
    p10) is a sign, as parentheses are; a bare dash is a nil marker."""
    t = tok.strip()
    neg = t.startswith("(") and t.endswith(")")
    t = t.strip("()").strip()
    if t in _NIL_TOKENS:
        return 0
    if len(t) > 1 and t[0] in "-\u2212" and t[1].isdigit():
        neg = not neg
        t = t[1:]
    if re.fullmatch(r"\d{1,3}(\.\d{3})+(,\d+)?", t) or re.fullmatch(r"\d+(,\d+)?", t):
        normalized = t.replace(".", "").replace(",", ".")
        if "," not in t:
            v = int(normalized)  # preserve integers beyond binary-float precision
        else:
            exact = Decimal(normalized)
            v = int(exact) if exact == exact.to_integral_value() else float(exact)
        return -v if neg else v
    return None


def interpret_values(vals: list[str]) -> tuple[str | None, list[float | int], str | None]:
    """Return (dipnot_ref, amounts, warning). First small bare int = dipnot ref
    when followed by a formatted/large amount; ambiguity is reported, not guessed."""
    if not vals:
        return None, [], None
    dipnot: str | None = None
    rest = list(vals)
    # bracketed dipnot refs ("[16]", "[5,20]") are unambiguous — never amounts
    m_br = _BRACKET_DIPNOT.match(rest[0]) if rest else None
    if m_br:
        dipnot = m_br.group(1)
        rest.pop(0)
    # multi-ref dipnot lists print as "3, 16" — the comma-suffixed token is
    # unambiguously a ref (amounts never end with a comma)
    refs: list[str] = []
    while dipnot is None and rest and re.fullmatch(r"\d{1,2},", rest[0]):
        refs.append(rest.pop(0).rstrip(","))
    if refs:
        if rest and _DIPNOT_TOKEN.match(rest[0]) and "." not in rest[0] and \
                len(rest) >= 2 and ("." in rest[1] or "(" in rest[1]
                                    or rest[1] in _NIL_TOKENS):
            refs.append(rest.pop(0))
        dipnot = ",".join(refs)
    if dipnot is None and len(rest) >= 2 and _DIPNOT_TOKEN.match(rest[0]) and "(" not in rest[0]:
        first_num = parse_amount(rest[0])
        second_formatted = ("." in rest[1]) or ("(" in rest[1]) or rest[1] in _NIL_TOKENS
        if first_num is not None and abs(first_num) < 100 and second_formatted:
            dipnot = rest.pop(0)
    if dipnot is None and len(rest) >= 2 and _RANGE_DIPNOT.match(rest[0]):
        if ("." in rest[1]) or ("(" in rest[1]) or rest[1] in _NIL_TOKENS:
            dipnot = rest.pop(0)            # "7-18 254.885.982 …": notes 7 and 18
    amounts: list[float | int] = []
    warning: str | None = None
    for t in rest:
        v = parse_amount(t)
        if v is None:
            # Never compact columns: dropping this cell would select a
            # comparative period (or another currency) as the current value.
            return dipnot, [], f"unparseable token {t!r} in value tail; entire row refused"
        amounts.append(v)
    if dipnot is None and len(vals) >= 2 and _DIPNOT_TOKEN.match(vals[0]) and amounts \
            and abs(amounts[0]) < 100 and all("." not in t for t in vals[:2]):
        warning = "possible dipnot/value ambiguity: two small bare integers lead the tail"
    return dipnot, amounts, warning


# --------------------------------------------------------------------------- #
# caption dictionary (the recomputable public captions)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class CaptionSpec:
    code: str
    statement: str            # "bilanco" | "gelir"
    section: str | None       # bilanço: donen/duran/kv/uv (None = any)
    patterns: tuple[str, ...] # normalized exact-match alternatives
    prefix_ok: bool = False   # allow startswith matching (wrapped captions)


CAPTIONS: tuple[CaptionSpec, ...] = (
    # ---- bilanço / varlıklar (5F + 5H) ----
    CaptionSpec("nakit_ve_nakit_benzerleri", "bilanco", None,
                ("nakit ve nakit benzerleri",)),
    CaptionSpec("finansal_yatirimlar_donen", "bilanco", "donen",
                ("finansal yatirimlar",)),
    CaptionSpec("finansal_yatirimlar_duran", "bilanco", "duran",
                ("finansal yatirimlar",)),
    CaptionSpec("turev_araclar_varlik_donen", "bilanco", "donen",
                ("turev araclar", "turev finansal araclar", "turev finansal varliklar")),
    CaptionSpec("turev_araclar_varlik_duran", "bilanco", "duran",
                ("turev araclar", "turev finansal araclar", "turev finansal varliklar")),
    CaptionSpec("finans_sektoru_alacaklar", "bilanco", None,
                ("finans sektoru faaliyetlerinden alacaklar",
                 "finans sektoru faaliyetleri alacaklari")),
    CaptionSpec("ozkaynak_yontemi_yatirimlar", "bilanco", None,
                ("ozkaynak yontemiyle degerlenen yatirimlar",)),
    CaptionSpec("istirakler_yatirimlar", "bilanco", None,
                ("istirakler, is ortakliklari ve bagli ortakliklardaki yatirimlar",
                 "istirakler is ortakliklari ve bagli ortakliklardaki yatirimlar",
                 "istiraklerdeki yatirimlar",
                 "bagli ortakliklar, istirakler ve is ortakliklarindaki yatirimlar")),
    CaptionSpec("toplam_varliklar", "bilanco", None,
                ("toplam varliklar", "varliklar toplami", "toplam varliklar (aktifler)",
                 "aktif toplami")),
    # ---- bilanço / kaynaklar (6I) ----
    CaptionSpec("kv_borclanmalar", "bilanco", "kv",
                ("kisa vadeli borclanmalar",)),
    CaptionSpec("uv_borclanmalarin_kv_kisimlari", "bilanco", "kv",
                ("uzun vadeli borclanmalarin kisa vadeli kisimlari",
                 "uzun vadeli borclanmalarin kisa vadeli kisimlari (*)",
                 # KLSER 30.06.2026 p6 prints the singular «kısmı»
                 "uzun vadeli borclanmalarin kisa vadeli kismi",
                 # ATAKP 30.06.2026 p5
                 "uzun vadeli finansal borclanmalarin kisa vadeli kisimlari")),
    CaptionSpec("uv_borclanmalar", "bilanco", "uv",
                ("uzun vadeli borclanmalar",)),
    CaptionSpec("turev_araclar_yukumluluk_kv", "bilanco", "kv",
                ("turev araclar", "turev finansal araclar", "turev finansal yukumlulukler")),
    CaptionSpec("turev_araclar_yukumluluk_uv", "bilanco", "uv",
                ("turev araclar", "turev finansal araclar", "turev finansal yukumlulukler")),
    CaptionSpec("finans_sektoru_borclar", "bilanco", None,
                ("finans sektoru faaliyetlerinden borclar",
                 "finans sektoru faaliyetleri borclari")),
    CaptionSpec("diger_borclar_kv", "bilanco", "kv", ("diger borclar",)),
    CaptionSpec("diger_borclar_uv", "bilanco", "uv", ("diger borclar",)),
    CaptionSpec("toplam_kaynaklar", "bilanco", None,
                ("toplam kaynaklar", "kaynaklar toplami",
                 "toplam kaynaklar (pasifler)", "pasif toplami",
                 "toplam yukumlulukler ve ozkaynaklar",
                 "toplam ozsermaye ve yukumlulukler",
                 "toplam ozkaynaklar ve yukumlulukler",
                 # SASA 30.06.2026 p4 closes the liabilities side with the
                 # singular «TOPLAM ÖZKAYNAK VE YÜKÜMLÜLÜKLER»; unread, the
                 # balance-sheet window stayed open into the notes (p8)
                 "toplam ozkaynak ve yukumlulukler",
                 "toplam yukumlulukler ve ozsermaye")),
    # ---- gelir tablosu (4C + 4E) ----
    CaptionSpec("hasilat", "gelir", None, ("hasilat", "satis gelirleri", "hasilat, net",
                                          "net satislar", "net satis gelirleri", "satis gelirleri (net)",
                                          "satis gelirleri, net", "hasilat (net)", "net hasilat")),
    CaptionSpec("finans_sektoru_hasilati", "gelir", None,
                ("finans sektoru faaliyetleri hasilati",
                 "finans sektoru faaliyetlerinden hasilat",
                 # the holding format's finance-sector revenue line (SAHOL 30.06.2026 p7)
                 "faiz, prim, komisyon ve diger gelirler")),
    CaptionSpec("esas_faaliyetlerden_diger_gelirler", "gelir", None,
                ("esas faaliyetlerden diger gelirler",
                 # PETKM 2026/3 prints the long-form caption (verified p6)
                 "esas faaliyetlerden diger faaliyet gelirleri")),
    CaptionSpec("yatirim_faaliyetlerinden_gelirler", "gelir", None,
                ("yatirim faaliyetlerinden gelirler",
                 # KRDMD 2026/3 variant (verified p5)
                 "yatirim faaliyetlerinden elde edilen gelirler")),
    CaptionSpec("finansman_gelirleri", "gelir", None,
                ("finansman gelirleri", "finansman gelirleri (+)",
                 # PETKM 2026/3 prints "Finansal Gelirler" (verified p6)
                 "finansal gelirler")),
    CaptionSpec("ozkaynak_yontemi_kz_paylari", "gelir", None,
                ("ozkaynak yontemiyle degerlenen yatirimlarin",), prefix_ok=True),
)


def _squash(s: str) -> str:
    """Space-stripped comparison form — robust to letter-spaced PDF pages."""
    return s.replace(" ", "")


_TRAILING_NOT_REF = re.compile(r"\s*\(?\bnot[.:]?\s*\d+([.,]\d+)*[a-z]?\)?\s*$")

# A lettered sub-note reference printed after the caption («Hasılat 14a»,
# «Diğer Borçlar 7b», «Kısa Vadeli Karşılıklar 13a», HEKTS 30.06.2026 p4-6).
# An amount never carries a letter, so the token is the row's note reference
# on every row it ends; kept in the caption it hid the revenue anchor and both
# «Diğer Borçlar» rows of the 6I sum.
_TRAILING_LETTERED_REF = re.compile(r"\s+([1-9]\d?[a-z])$")


def strip_not_ref(caption_norm: str) -> tuple[str, str | None]:
    """Strip a trailing textual dipnot ref ("Not.6", "(Not 10)") or a lettered
    sub-note ref ("14a") from a caption."""
    m = _TRAILING_NOT_REF.search(caption_norm)
    if m:
        return caption_norm[:m.start()].strip(), m.group(0).strip()
    m = _TRAILING_LETTERED_REF.search(caption_norm)
    if m and caption_norm[:m.start()].strip():
        return caption_norm[:m.start()].strip(), m.group(1)
    return caption_norm, None


# words a PDF text layer glues together («UzunVadeli Karşılıklar», YEOTK
# 30.06.2026 p5)
_GLUED_WORDS = (("uzunvadeli", "uzun vadeli"), ("kisavadeli", "kisa vadeli"))


def _unglue_words(caption_norm: str) -> str:
    for glued, spaced in _GLUED_WORDS:
        caption_norm = re.sub(rf"\b{glued}\b", spaced, caption_norm)
    return caption_norm


def _match_caption(caption_norm: str, statement: str, section: str | None,
                   taken: set[str]) -> CaptionSpec | None:
    csq = _squash(caption_norm)
    for spec in CAPTIONS:
        if spec.statement != statement or spec.code in taken:
            continue
        if spec.section is not None and section != spec.section:
            continue
        if spec.prefix_ok:
            if any(csq.startswith(_squash(p)) for p in spec.patterns):
                return spec
        elif any(csq == _squash(p) for p in spec.patterns):
            return spec
    return None


_BORROWING_PARENT_CODES = {"kv_borclanmalar", "uv_borclanmalarin_kv_kisimlari", "uv_borclanmalar"}
_EXTRA_LIABILITY_CAPTIONS = {
    "finansal borclanmalar": "finansal_borclanmalar",
    "kiralama islemlerinden borclar": "kiralama_borclari",
    # GRTHO p4, Note 8 p34 and Note 15 p41: a separate lease liability.
    "kiralama islemlerinden yukumlulukler": "kiralama_borclari",
    "diger finansal yukumlulukler": "diger_finansal_yukumlulukler",
}

# The lease liability family (0.4.17): issuers print the same TFRS 16 caption in
# several wordings — «Kiralama İşlemlerinden Kaynaklanan Yükümlülükler» (the
# most frequent one in the 30.06.2026 reports), «… Doğan Borçlar», «Finansal
# Kiralama Yükümlülükleri», «Kısa vadeli kiralama işlemlerinden borçlar»,
# «Kullanım hakkı yükümlülükleri». Each names a lease liability and nothing
# else; the family regex accepts the wording, the caption text itself is kept.
_LEASE_FAMILY = re.compile(
    # «Operasyonel kiralama işlemlerinden borçlar» (SMART 31.03.2026 p4): a
    # TFRS 16 lease liability like any other
    r"^(?:(?:kisa|uzun) vadeli )?(?:operasyonel )?kiralama islem(?:ler)?inden "
    r"(?:kaynaklanan |dogan )?(?:(?:kisa|uzun) vadeli )?(?:borclar|yukumlulukler|yukumlukler)$"
    # the current portion printed as a row of its own: «Kiralama işlemlerinden
    # borçların kısa vadeli kısımları» (PGSUS 30.06.2026 p5, KV), worded like
    # «Uzun vadeli borçlanmaların kısa vadeli kısımları»
    r"|^(?:uzun vadeli )?(?:operasyonel )?kiralama islem(?:ler)?inden (?:kaynaklanan |dogan )?"
    r"(?:borclarin|yukumluluklerin) kisa vadeli (?:kisimlari|kismi)$"
    r"|^(?:(?:kisa|uzun) vadeli )?kiralama yukumlulukleri$"
    r"|^(?:(?:kisa|uzun) vadeli )?kira yukumlulukleri$"
    r"|^(?:(?:kisa|uzun) vadeli )?kullanim hakki (?:varliklarina iliskin )?yukumlulukler(?:i)?$")

# finance leases («Finansal Kiralama …») are printed next to TFRS 16 lease
# liabilities on the same face (MPARK 30.06.2026 p6): a second category, so
# that each row keeps its own physical proof
_FINANCE_LEASE_FAMILY = re.compile(
    r"^(?:(?:kisa|uzun) vadeli )?finansal kiralama islem(?:ler)?inden "
    r"(?:kaynaklanan |dogan )?(?:(?:kisa|uzun) vadeli )?(?:borclar|yukumlulukler|yukumlukler)$"
    r"|^(?:(?:kisa|uzun) vadeli )?finansal kiralama (?:yukumlulukleri|borclari)$")
_OTHER_FINANCIAL_FAMILY = re.compile(
    r"^(?:(?:kisa|uzun) vadeli )?diger finansal (?:yukumlulukler|yukumlukler|borclar)$")


def _extra_liability_category(caption_norm: str) -> str | None:
    """Standalone financial-liability category of a normalised caption, or None."""
    clean = _financial_liability_caption(caption_norm)
    category = _EXTRA_LIABILITY_CAPTIONS.get(clean)
    if category is not None:
        return category
    if _LEASE_FAMILY.match(clean):
        return "kiralama_borclari"
    if _FINANCE_LEASE_FAMILY.match(clean):
        return "finansal_kiralama_borclari"
    if _OTHER_FINANCIAL_FAMILY.match(clean):
        return "diger_finansal_yukumlulukler"
    return None


_EXTRA_LIABILITY_CATEGORIES = (*dict.fromkeys(_EXTRA_LIABILITY_CAPTIONS.values()), "finansal_kiralama_borclari")
EXTRA_LIABILITY_CODES = tuple(f"ek_{category}_{section}"
                              for category in _EXTRA_LIABILITY_CATEGORIES
                              for section in ("kv", "uv"))
_DEBT_ROW_CODES = _BORROWING_PARENT_CODES | {
    "turev_araclar_yukumluluk_kv", "turev_araclar_yukumluluk_uv",
    "finans_sektoru_borclar", "diger_borclar_kv", "diger_borclar_uv",
}


def _financial_liability_caption(caption_norm: str) -> str:
    # Structural child markers must not hide financial meaning. This is for
    # classification/refusal only; original captions remain unchanged.
    return caption_norm.lstrip(" -–—−•")


def _is_financial_liability(caption_norm: str) -> bool:
    caption_norm = _financial_liability_caption(caption_norm)
    return bool(re.match(r"^(?:diger )?finansal (?:borclanmalar|yukumlulukler|yukumlukler)\b", caption_norm)
                or (caption_norm.startswith(("kiralama ", "finansal kiralama "))
                    and any(word in caption_norm for word in ("borclar", "yukumlulukler")))
                or _LEASE_FAMILY.match(caption_norm) is not None
                or _FINANCE_LEASE_FAMILY.match(caption_norm) is not None
                or _OTHER_FINANCIAL_FAMILY.match(caption_norm) is not None)


# the SPK statement format's own top-level liability captions (KAP «Finansal
# Durum Tablosu» taxonomy). A row printing one of them is a top-level row of
# its section whatever its indentation (NTGAZ 30.06.2026 p5 prints two of them
# 7 pt further right); the set also tells a valued section marker apart from
# a leading heading and a trailing subtotal (KOPOL p5).
_TOP_LEVEL_KV = frozenset({
    "kisa vadeli borclanmalar", "uzun vadeli borclanmalarin kisa vadeli kisimlari",
    "uzun vadeli borclanmalarin kisa vadeli kismi", "diger finansal yukumlulukler", "ticari borclar",
    "finans sektoru faaliyetlerinden borclar", "calisanlara saglanan faydalar kapsaminda borclar",
    "diger borclar", "musteri sozlesmelerinden dogan yukumlulukler", "ertelenmis gelirler",
    "ertelenmis gelirler (musteri sozlesmelerinden dogan yukumluluklerin disinda kalanlar)",
    "donem kari vergi yukumlulugu", "kisa vadeli karsiliklar", "diger kisa vadeli yukumlulukler",
    "turev araclar", "turev finansal araclar", "turev finansal yukumlulukler",
    "cari donem vergisiyle ilgili borclar", "devlet tesvik ve yardimlari",
    "satis amacli siniflandirilan varlik gruplarina iliskin yukumlulukler",
})
_TOP_LEVEL_UV = frozenset({
    "uzun vadeli borclanmalar", "diger finansal yukumlulukler", "ticari borclar",
    "finans sektoru faaliyetlerinden borclar", "calisanlara saglanan faydalar kapsaminda borclar",
    "diger borclar", "musteri sozlesmelerinden dogan yukumlulukler", "ertelenmis gelirler",
    "ertelenmis gelirler (musteri sozlesmelerinden dogan yukumluluklerin disinda kalanlar)",
    "uzun vadeli karsiliklar", "ertelenmis vergi yukumlulugu", "ertelenmis vergi yukumlulukleri",
    "diger uzun vadeli yukumlulukler", "turev araclar", "turev finansal araclar",
    "turev finansal yukumlulukler", "cari donem vergisiyle ilgili borclar", "devlet tesvik ve yardimlari",
})
_TOP_LEVEL_BY_SECTION = {"kv": _TOP_LEVEL_KV, "uv": _TOP_LEVEL_UV}


def _is_top_level_caption(caption_norm: str, section: str) -> bool:
    clean = _financial_liability_caption(caption_norm)
    return clean in _TOP_LEVEL_BY_SECTION.get(section, frozenset())
