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

PARSER_VERSION = "0.4.23"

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
    # prefix matches that name ANOTHER line of the format (0.4.19): never this caption
    prefix_exclude: tuple[str, ...] = ()


CAPTIONS: tuple[CaptionSpec, ...] = (
    # ---- bilanço / varlıklar (5F + 5H) ----
    CaptionSpec("nakit_ve_nakit_benzerleri", "bilanco", None,
                ("nakit ve nakit benzerleri",
                 # 0.4.20: ECZYT 30.09.2026 p3 prints the singular «Nakit ve nakit benzeri»
                 "nakit ve nakit benzeri",
                 # BESTE 30.09.2026 (KAP 1689906) PDF p3 prints «Nakit ve
                 # Benzerleri»; unread, the cash anchor was missing (partial)
                 "nakit ve benzerleri")),
    # «Finansal varlıklar» is the same template line in some issuers' wording
    # (SEGMN 30.06.2026 p5, dönen: note 5 «Finansal varlıklar»; 0.4.20)
    CaptionSpec("finansal_yatirimlar_donen", "bilanco", "donen",
                ("finansal yatirimlar", "finansal varliklar")),
    CaptionSpec("finansal_yatirimlar_duran", "bilanco", "duran",
                ("finansal yatirimlar", "finansal varliklar",
                 # 0.4.21: the older wording of the same line, DYOBY 30.09.2026
                 # p3 «Satılmaya Hazır Finansal Yatırımlar 4.845.954» (duran)
                 "satilmaya hazir finansal yatirimlar",
                 # 0.4.21.7: YGGYO 30.06.2026 p5 «Uzun vadeli finansal
                 # yatırımlar 5 436.266.806» (duran, Dipnot 5 the financial
                 # assets note); unread, 5F missed it while the parse stayed full
                 "uzun vadeli finansal yatirimlar")),
    CaptionSpec("turev_araclar_varlik_donen", "bilanco", "donen",
                ("turev araclar", "turev finansal araclar", "turev finansal varliklar")),
    CaptionSpec("turev_araclar_varlik_duran", "bilanco", "duran",
                ("turev araclar", "turev finansal araclar", "turev finansal varliklar")),
    CaptionSpec("finans_sektoru_alacaklar", "bilanco", None,
                ("finans sektoru faaliyetlerinden alacaklar",
                 "finans sektoru faaliyetleri alacaklari")),
    CaptionSpec("ozkaynak_yontemi_yatirimlar", "bilanco", None,
                ("ozkaynak yontemiyle degerlenen yatirimlar",
                 # 0.4.20: BASGZ 30.09.2026 p3 «Özkaynak yöntemi ile değerlenen
                 # finansal yatırımlar»; AKFIS 30.09.2026 p5 prints the typo
                 # «Özkaynak yönetimiyle değerlenen yatırımlar»; red team
                 # 4.11.2026 (class U10): BUCIM and BASGZ 30.06.2026 print the
                 # same «ile» wordings, KARSN 30.06.2026 p4 «Özkaynak yöntemiyle
                 # muhasebeleştirilen yatırımlar» (0.4.20.1)
                 # ECILC 30.09.2026 p3 «Özkaynak yöntemi ile değerlenen yatırımlar 3 431.926»
                 "ozkaynak yontemi ile degerlenen yatirimlar",
                 "ozkaynak yontemi ile degerlenen finansal yatirimlar",
                 "ozkaynak yonetimiyle degerlenen yatirimlar",
                 "ozkaynak yontemiyle muhasebelestirilen yatirimlar",
                 # 0.4.21: NATEN 30.06.2026 p5 «Özkaynak yöntemiyle değerlenen
                 # finansal yatırımlar 17.804.566»
                 "ozkaynak yontemiyle degerlenen finansal yatirimlar")),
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
    # «Türev araç yükümlülükler» (ISSEN 30.06.2026 p5, KV; 0.4.20).
    # 0.4.21.7: «Alım Satım Amaçlı Türev Araçlardan / Yükümlülükler 24
    # 14.020.165» (MNDTR 30.06.2026 p4, KV, wrapped over two lines; Dipnot 24
    # the derivatives note) names the same template line; unread, the row was
    # passed over as a non-debt row and 6I missed it
    CaptionSpec("turev_araclar_yukumluluk_kv", "bilanco", "kv",
                ("turev araclar", "turev finansal araclar", "turev finansal yukumlulukler",
                 "turev arac yukumlulukler", "alim satim amacli turev araclardan yukumlulukler")),
    CaptionSpec("turev_araclar_yukumluluk_uv", "bilanco", "uv",
                ("turev araclar", "turev finansal araclar", "turev finansal yukumlulukler",
                 "turev arac yukumlulukler", "alim satim amacli turev araclardan yukumlulukler")),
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
                 "toplam yukumlulukler ve ozsermaye",
                 # 0.4.20: «Toplam Kaynaklar ve Özkaynaklar», the grand total
                 # under equity (BINBN p4, BINHO p4, CEMZY p4, TUKAS p4, 30.09.2026);
                 # unread, the balance identity stayed unproven. TRENJ 30.06.2026
                 # p6 «TOPLAM YÜKÜMLÜKLER VE ÖZKAYNAKLAR» (the issuer's spelling of
                 # «yükümlülükler»); the balance identity still has to hold
                 "toplam kaynaklar ve ozkaynaklar",
                 "toplam yukumlukler ve ozkaynaklar",
                 # BESTE 30.09.2026 p4, MERKO 30.09.2026 p4 and DOGUB
                 # 30.06.2026 p5 close the side with the singular «TOPLAM
                 # YÜKÜMLÜLÜK VE ÖZKAYNAKLAR»; unread, the balance identity
                 # was never checked (toplam_kaynaklar not found)
                 "toplam yukumluluk ve ozkaynaklar",
                 # AHGAZ 30.09.2026 p4, TTKOM 30.09.2026 p5: «TOPLAM YÜKÜMLÜLÜKLER VE ÖZKAYNAK»
                 "toplam yukumlulukler ve ozkaynak")),
    # ---- gelir tablosu (4C + 4E) ----
    CaptionSpec("hasilat", "gelir", None, ("hasilat", "satis gelirleri", "hasilat, net",
                                          "net satislar", "net satis gelirleri", "satis gelirleri (net)",
                                          "satis gelirleri, net", "hasilat (net)", "net hasilat")),
    # «Satışlar» (GUBRF 30.06.2026 p8: «Satışlar 14 37.831.188.332»), 0.4.20.
    # Weak: never taken when the page prints a stronger revenue row below it
    # (a gross «Satışlar» over «Net satışlar»; _weak_revenue_row)
    CaptionSpec("hasilat", "gelir", None, ("satislar",)),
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
                 "yatirim faaliyetlerinden elde edilen gelirler",
                 # the singular (red team 4.11.2026, class U10: MOBTL
                 # 30.06.2026 p6 «Yatırım Faaliyetlerinden Gelir 277.747.346»)
                 "yatirim faaliyetlerinden gelir")),
    CaptionSpec("finansman_gelirleri", "gelir", None,
                ("finansman gelirleri", "finansman gelirleri (+)",
                 # PETKM 2026/3 prints "Finansal Gelirler" (verified p6)
                 "finansal gelirler",
                 # ESCOM, KBORU 30.09.2026 p5 print the singular «Finansman Geliri» (0.4.20);
                 # so do GEDZA, KBORU, SMART 30.06.2026 (red team 4.11.2026, U10)
                 "finansman geliri")),
    CaptionSpec("ozkaynak_yontemi_kz_paylari", "gelir", None,
                ("ozkaynak yontemiyle degerlenen yatirimlarin",
                 # 0.4.20: «Özkaynak yöntemi ile değerlenen» / «yatırımlardan sağlanan
                 # gelirler» (BASGZ 30.09.2026 p5), «… yatırımların karından/(zararından)
                 # paylar» (PNLSN 30.06.2026 p7)
                 "ozkaynak yontemi ile degerlenen yatirimlar"), prefix_ok=True,
                # the other-comprehensive-income section of the same page prints
                # «Özkaynak Yöntemiyle Değerlenen Yatırımların Diğer Kapsamlı
                # Gelirinden Kar/Zararda Sınıflandırılmayacak (Sınıflandırılacak)
                # Paylar» (SANEL 31.12.2025 p10): an OCI line, not the P&L share
                prefix_exclude=("ozkaynak yontemiyle degerlenen yatirimlarin diger kapsamli",
                                "ozkaynak yontemi ile degerlenen yatirimlarin diger kapsamli")),
)


def _squash(s: str) -> str:
    """Space-stripped comparison form — robust to letter-spaced PDF pages."""
    return s.replace(" ", "")


_TRAILING_NOT_REF = re.compile(r"\s*\(?\bnot[.:]?\s*\d+([.,]\d+)*[a-z]?\)?\s*$")

# A lettered sub-note reference printed after the caption («Hasılat 14a»,
# and with a dot, «Esas Faaliyetlerden Diğer Gelirler 25.a», KPEKS 31.03.2026
# p9, 0.4.20),
# «Diğer Borçlar 7b», «Kısa Vadeli Karşılıklar 13a», HEKTS 30.06.2026 p4-6),
# and with a hyphen (0.4.21: «Kısa Vadeli Borçlanmalar 25-c», «Türev Araçlar
# 25-a», MAGEN, NATEN and ESEN 30.06.2026 p6).
# An amount never carries a letter, so the token is the row's note reference
# on every row it ends; kept in the caption it hid the revenue anchor and both
# «Diğer Borçlar» rows of the 6I sum.
_TRAILING_LETTERED_REF = re.compile(r"\s+([1-9]\d?[.\-]?[a-z])$")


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

# misspellings of «yükümlülükler» printed on statement faces (0.4.20): ENJSA
# 30.09.2026 p4 «Diğer Finansal Yükümülülükler» (UV), AYDEM 30.06.2026 p5 the
# section heading «Uzun vadeli yükümlükler:». Read as the word they spell.
_MISSPELLED_WORDS = (("yukumululukler", "yukumlulukler"), ("yukumlukler", "yukumlulukler"))


def _unglue_words(caption_norm: str) -> str:
    for glued, spaced in _GLUED_WORDS + _MISSPELLED_WORDS:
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
            if any(csq.startswith(_squash(p)) for p in spec.patterns) \
                    and not any(csq.startswith(_squash(x)) for x in spec.prefix_exclude):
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
# 0.4.20: a lease sub-row may name its counterparty first («-İlişkili olmayan
# taraflara uzun vadeli kiralama yükümlülükleri 1.025.679», TKNSA 30.09.2026
# p4) and the current portion may be worded «… kiralama yükümlülüklerinin kısa
# vadeli kısımları» (same page, wrapped over three lines)
_RELATED_PARTY = r"(?:iliskili (?:olmayan )?taraf(?:lar)?(?:a|dan|la) )?"
_LEASE_FAMILY = re.compile(
    # «Operasyonel kiralama işlemlerinden borçlar» (SMART 31.03.2026 p4): a
    # TFRS 16 lease liability like any other; «… kaynaklanan borçlanmalar»
    # (GOLTS 31.03.2026 p4, SILVR p4) names the same liability. 0.4.20: the
    # issuers' spelling «Kiralama İşlemlerimden Kaynaklanan Yükümlülükler»
    # (EGEPO and BAYRK 30.09.2026 p4, KV and UV) names the same liability
    r"^" + _RELATED_PARTY + r"(?:(?:kisa|uzun) vadeli )?(?:operasyonel )?kiralama islem(?:ler)?i[nm]den "
    r"(?:kaynaklanan |dogan )?(?:(?:kisa|uzun) vadeli )?(?:borclar|borclanmalar|yukumlulukler|yukumlukler)$"
    # the current portion printed as a row of its own: «Kiralama işlemlerinden
    # borçların kısa vadeli kısımları» (PGSUS 30.06.2026 p5, KV), worded like
    # «Uzun vadeli borçlanmaların kısa vadeli kısımları»
    r"|^(?:uzun vadeli )?(?:operasyonel )?kiralama islem(?:ler)?inden (?:kaynaklanan |dogan )?"
    r"(?:borclarin|yukumluluklerin) kisa vadeli (?:kisimlari|kismi)$"
    # 0.4.20: «Kısa/Uzun Vadeli Kiralama Borçları» (BINBN 30.09.2026 p4; the
    # parser review's F1 wording, until now only flagged as an incomplete read)
    r"|^" + _RELATED_PARTY + r"(?:(?:kisa|uzun) vadeli )?kiralama (?:yukumlulukleri|borclari)$"
    r"|^" + _RELATED_PARTY + r"(?:uzun vadeli )?kiralama (?:yukumluluklerinin|borclarinin|islemlerinin) kisa vadeli (?:kisimlari|kismi)$"
    # 0.4.23: «Uzun vadeli kiralama işlemlerinin kısa vadeli kısımları» (AKSEN, SRVGY 30.06.2026), «Uzun Vadeli Kiralama
    # Borçlarının Kısa Vadeli Kısımları» (DOFRB 30.09.2025, GRSEL 31.03.2026), «Kısa vadeli faaliyet kiralamasından borçlar» (EYGYO 30.06.2026)
    r"|^(?:(?:kisa|uzun) vadeli )?faaliyet kiralamasindan borclar$"
    r"|^(?:(?:kisa|uzun) vadeli )?kira yukumlulukleri$"
    r"|^(?:(?:kisa|uzun) vadeli )?kullanim hakki (?:varliklarina iliskin )?yukumlulukler(?:i)?$")

# finance leases («Finansal Kiralama …») are printed next to TFRS 16 lease
# liabilities on the same face (MPARK 30.06.2026 p6): a second category, so
# that each row keeps its own physical proof
_FINANCE_LEASE_FAMILY = re.compile(
    r"^(?:(?:kisa|uzun) vadeli )?finansal kiralama islem(?:ler)?inden "
    r"(?:kaynaklanan |dogan )?(?:(?:kisa|uzun) vadeli )?(?:borclar|yukumlulukler|yukumlukler)$"
    r"|^(?:(?:kisa|uzun) vadeli )?finansal kira(?:la)?ma (?:yukumlulukleri|borclari)$"      # «Finansal Kirama Yükümlülükleri» (KOCMT 30.06.2026 p. 5)
    # 0.4.21.6: the current portion as a row of its own, «Uzun vadeli finansal
    # kiralama yükümlülüklerinin kısaya düşen kısmı» (KLRHO 30.06.2026 p5, KV)
    r"|^(?:uzun vadeli )?finansal kiralama (?:yukumluluklerinin|borclarinin) "
    r"(?:kisa vadeli|kisaya dusen) (?:kisimlari|kismi)$")
_OTHER_FINANCIAL_FAMILY = re.compile(
    r"^(?:(?:kisa|uzun) vadeli )?diger (?:(?:kisa|uzun) vadeli )?finansal (?:yukumlulukler|yukumlukler|borclar)$")      # «Diğer Uzun Vadeli Finansal Yükümlülükler» (MEGMT)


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


# Borrowing rows printed at the top level of a liability section, without a
# «Kısa/Uzun Vadeli Borçlanmalar» heading over them: «Banka kredileri»,
# «Uzun vadeli (banka) kredilerin(in) kısa vadeli kısımları», «İhraç Edilmiş
# Borçlanma Araçları», «Diğer kısa vadeli borçlanmalar» (EKSUN, LKMNH, KRPLS,
# GOKNR) and «Finansal Borçlar», the issuers' own label of the borrowings line
# (ALKIM 30.06.2026 p4 UV: note 11 «Uzun vadeli banka kredileri»; RODRG
# 31.12.2025 p9). They are the KAP statement format's components of the
# borrowing captions (the KOTON/OSTIM headings print them as sub-rows), and the
# companies count them in KAFİF table I. Each wording has a code of its own:
# one physical row per code, proven a section sibling by the exact section
# reconciliation, and summed by the engine into the borrowing caption the
# heading would have carried (BORROWING_COMPONENT_BASE). 0.4.17 read them as
# non-debt rows and zero-filled the borrowing captions.
#
# «Finansal Borçlar» is the issuer's own name for its borrowings line (KAFİF
# I.1/I.3), so it maps to the borrowing caption whatever it holds; the borrowing
# note says what is inside it, and the engine reads that note under the row's
# own code (ir/notes.py BORROWING_COMPONENT_SPECS): RODRG 31.12.2025 note 6
# shows leases and credit cards, and the note-proven leases are deducted as for
# any lease inside «Kısa/Uzun vadeli borçlanmalar» (parser review F6). A face
# lease row of its own stays an ek_ addition.
BORROWING_COMPONENT_BASE: dict[str, str] = {
    "kv_banka_kredileri": "kv_borclanmalar",
    "kv_ihrac_edilmis_borclanma_araclari": "kv_borclanmalar",
    "kv_diger_borclanmalar": "kv_borclanmalar",
    "kv_finansal_borclar": "kv_borclanmalar",
    "uv_banka_kredilerinin_kv_kisimlari": "uv_borclanmalarin_kv_kisimlari",
    "uv_banka_kredileri": "uv_borclanmalar",
    "uv_ihrac_edilmis_borclanma_araclari": "uv_borclanmalar",
    "uv_diger_borclanmalar": "uv_borclanmalar",
    "uv_finansal_borclar": "uv_borclanmalar",
}
BORROWING_COMPONENT_CODES = tuple(BORROWING_COMPONENT_BASE)
_ISSUED_DEBT = r"ihrac edil(?:mis|en) (?:borclanma araclari|tahviller|bonolar|tahvil ve bonolar)"
_BORROWING_COMPONENTS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("kv", "kv_banka_kredileri", re.compile(r"^(?:kisa vadeli )?banka kredileri$")),
    ("kv", "kv_ihrac_edilmis_borclanma_araclari", re.compile(rf"^(?:kisa vadeli )?{_ISSUED_DEBT}$")),
    ("kv", "kv_diger_borclanmalar",
     re.compile(r"^(?:diger kisa vadeli|kisa vadeli diger|diger) borclanmalar$")),
    ("kv", "kv_finansal_borclar", re.compile(r"^(?:kisa vadeli )?finansal borclar$")),
    ("kv", "uv_banka_kredilerinin_kv_kisimlari",
     re.compile(r"^(?:uzun vadeli )?(?:banka )?kredilerin(?:in)? (?:kisa vadeli|kisaya dusen) (?:kisimlari|kismi)$")),
    ("uv", "uv_banka_kredileri", re.compile(r"^(?:uzun vadeli )?banka kredileri$")),
    ("uv", "uv_ihrac_edilmis_borclanma_araclari", re.compile(rf"^(?:uzun vadeli )?{_ISSUED_DEBT}$")),
    ("uv", "uv_diger_borclanmalar",
     re.compile(r"^(?:diger uzun vadeli|uzun vadeli diger|diger) borclanmalar$")),
    ("uv", "uv_finansal_borclar", re.compile(r"^(?:uzun vadeli )?finansal borclar$")),
)


def _borrowing_component_code(caption_norm: str, section: str | None) -> str | None:
    """The borrowing-component code of a normalised caption in its section, or None."""
    clean = _financial_liability_caption(caption_norm)
    for component_section, code, pattern in _BORROWING_COMPONENTS:
        if component_section == section and pattern.match(clean):
            return code
    return None


# Any wording that names a borrowing (0.4.18). A row printing one is a
# financial liability: mapped above, covered by a retained parent, or the
# statement is refused; it is never read as a non-debt row (the 0.4.17 silent
# zero-fill of EKSUN/LKMNH/KRPLS/GOKNR bank loans and issued bonds).
_BORROWING_WORDING = re.compile(
    r"\bborclanma"                                  # «… borçlanmalar», «borçlanma araçları»
    r"|\bbanka kredi"                               # «Banka kredileri», «… banka kredilerinin …»
    r"|\bkredilerin(?:in)? kisa vadeli"             # «Uzun vadeli kredilerin kısa vadeli kısımları»
    r"|\bkredilerin(?:in)? kisaya dusen"            # «Uzun vadeli kredilerin kısaya düşen kısmı» (KLRHO p5)
    r"|^(?:(?:kisa|uzun) vadeli )?krediler$"
    r"|\bihrac edil(?:mis|en)\b|\bcikarilmis (?:tahvil|bono)"
    r"|^(?:(?:kisa|uzun) vadeli )?(?:tahvil|bono)"
    r"|^(?:(?:kisa|uzun) vadeli )?finansal borc"
    r"|\bfaktoring borc"
    # parser review 17.10.2026 (F5): other borrowing wordings a top-level row
    # may print; none is mapped, so such a row refuses the statement instead of
    # being read as a non-debt row (no published record prints one at the top level)
    r"|\bfactoring borc|\bleasing borc|\bfinansman bono"
    # «Kredi Kartı Borçları» is left out: BAHKM 30.06.2026 p5 prints it as the
    # sub-row of «Diğer Finansal Yükümlülükler» less than 2 pt to the right, which
    # the section proof counts inside its parent but the row test would refuse
    r"|^(?:(?:kisa|uzun) vadeli )?(?:alinan kredi|kredi borc)")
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
                or _OTHER_FINANCIAL_FAMILY.match(caption_norm) is not None
                or _BORROWING_WORDING.search(caption_norm) is not None)


# The KAFİF 6I wordings the dictionary reads by exact match. A KV/UV row that
# starts with one of them but carries more text («Diğer Borçlar 7 b», «Diğer
# Borçlar 7.b», «Diğer Borçlar (7b)»: lettered note references the note rule
# does not strip, or a longer caption) is a debt row the parser cannot place.
# It refuses the statement (0.4.18); classed as a non-debt row it was silently
# zero-filled, as HEKTS's «Diğer Borçlar 7b» rows were under 0.4.17.
_DEBT_CAPTION_PREFIXES = ("diger borclar", "kisa vadeli borclanmalar", "uzun vadeli borclanmalar",
                          "turev araclar", "turev finansal", "finans sektoru faaliyetlerinden borclar",
                          "finans sektoru faaliyetleri borclari")


def _unplaced_debt_caption(caption_norm: str, section: str | None) -> bool:
    """True when a liability caption starts with a 6I debt wording but matches
    no caption of the dictionary exactly in its section."""
    clean = _financial_liability_caption(caption_norm)
    return (section in ("kv", "uv") and clean.startswith(_DEBT_CAPTION_PREFIXES)
            and _match_caption(clean, "bilanco", section, set()) is None)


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
