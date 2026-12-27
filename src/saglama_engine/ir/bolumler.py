"""Does the balance sheet add up, line by line, and is every liability line known by name?

The part of the section check the engine needs, word for word. A liability line passes only when its name is on one of
two lists: a debt wording, or a known caption that is not debt. Any other name refuses the statement. The lines of each
section must give its printed total, and the lines with a debt name must give the debt that was read. One unit of the
statement's own rounding is allowed.

Reading the printed lines off the page belongs to the PDF reader, which is not in this repository. Its result is in every
statement here, marked ``bolumler``, and for all published statements in ``liabilities/``.
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from typing import Any

SURUM = "1"
BIRIM_FARKI = 1                      # printed units a section's own rounding may differ
_EN_COK_SATIR = 70                   # lines of one section
_EN_COK_DOKUM = 34                   # lines that break one line down
BOLUMLER = ("donen", "duran", "kv", "uv", "ozkaynak")
YUKUMLULUK = ("kv", "uv")
_IR_TOPLAM = {"kv": "toplam_kv_yukumlulukler", "uv": "toplam_uv_yukumlulukler"}

# the reader's codes that hold debt (form table I)
_BORC_KODU = re.compile(r"^(?:kv_|uv_)?(?:borclanmalar|borclanmalarin_kv_kisimlari)$|^turev_araclar_yukumluluk_(?:kv|uv)$|^ek_\w+_(?:kv|uv)$"
                        r"|^finans_sektoru_borclar$|^diger_borclar_(?:kv|uv)$|^(?:kv|uv)_(?:banka_kredi|ihrac_edilmis|diger_borclanma|finansal_borc)\w*$"
                        r"|^dfy_(?:kv|uv)$")


class BolumHatasi(ValueError):
    """The statement does not add up, or a liability line has no known name."""


# --------------------------------------------------------------------------- #
# names
# --------------------------------------------------------------------------- #
def norm(s: str) -> str:
    for a, b in (("İ", "i"), ("Ġ", "i"), ("ġ", "ı"), ("Ģ", "ş"), ("ģ", "ş"), ("I", "ı")):
        s = s.replace(a, b)
    s = unicodedata.normalize("NFKD", s.lower().replace("ı", "i"))
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^\w\s()/,.-]", " ", s).split())


def anahtar(s: str) -> str:
    """The letters of a name without «i»: a font that drops the letter (KMPUR 30.09.2026 p. 4 «T car  Borçlar»)
    and glued words (ZOREN p. 4) leave the same key."""
    s = re.sub(r"\bnot(?:lar)?\b\.?\s*[\d.,/-]*", " ", norm(s))
    return re.sub(r"[^a-z]", "", s).replace("i", "")


_TARAF = r"(?:lskl(?:olmayan)?taraf(?:lara|lardan|lar)?)"
_DISINDA = r"(?:mustersozlesmelernden(?:dogan)?|sozlesme)yukumluluk(?:ler)?(?:n)?dsndakalanlar"

# what a liability line may be called without being debt: the captions of the SPK statement format and the wordings the
# published statements print for them. A name outside this list is not «other»: it refuses the statement.
BORC_DISI: tuple[tuple[str, str], ...] = (
    ("ticari borçlar", rf"{_TARAF}?tcarborc(?:lar)?(?:net)?(?:{_TARAF}(?:borclar|tcarborclar)?)?"),
    ("çalışanlara borçlar", r"calsanlarasag(?:lanan)?fayda(?:lar)?(?:kapsamnda(?:k)?|ksmnda)?borclar|calsanlarasag(?:lanan)?faydalaralskn(?:ksavadel)?borclar"),
    ("ertelenmiş gelirler", rf"(?:uzunvadel|ksavadel)?ertelen(?:ms|en)gelr(?:ler)?(?:{_DISINDA})?(?:{_TARAF}(?:ertelenmsgelrler)?)?|{_TARAF}ertelenmsgelrler|{_DISINDA}"
                            rf"|{_TARAF}?alnansparsavanslar"),
    ("sözleşme yükümlülükleri", rf"{_TARAF}?(?:mustersozlesmelernden?(?:dog?r?an)?yukumluluk(?:ler)?|(?:devamedennsaat(?:vetaahhut)?slernden|malvehzmetsatslarndan)?(?:dogan)?sozlesmeyukumluluk(?:ler)?)"),
    ("karşılıklar", r"(?:dger)?(?:ksavadel|uzunvadel)?(?:dger)?karslklar(?:veyukumlulukler)?|calsanlarasag(?:lanan)?(?:uzunvadel|ksavadel)?fayda(?:lar(?:a)?)?(?:ls(?:kn)?|kapsamnda)?"
                    r"(?:(?:ksa|uzun)?vad(?:el)?)?kars(?:lklar)?"),
    ("vergi", r"(?:ertelen(?:ms|en)|donemkar|cardonem|donem)verg(?:kar)?yukumlulu(?:gu|kler)|cardonemverg(?:sylelgl|sleglgl|slelgl)(?:borclar|yukumlulukler)"),
    ("devlet teşvikleri", r"devlettesvkveyardmlar"),
    ("diğer yükümlülükler", rf"{_TARAF}?dger(?:ksavadel|uzunvadel)?yukumlulukler(?:{_TARAF}(?:dger(?:ksavadel|uzunvadel)?yukumlulukler)?)?"),
    ("satış amaçlı varlıklara ilişkin yükümlülükler", r"satsama(?:cl|cyla)(?:snflandrlan|eldetutulan)?varlk(?:grup)?lar(?:na|a)lsknyukumlulukler"),
    ("özkaynak yöntemiyle değerlenen yatırımlardan yükümlülükler", r"ozkaynakyontemyledegerlenenyatrmlar(?:danyukumlulukler)?"),
    ("garanti ve teknik karşılıklar", r"garantyukumlulukler|sgortaclkteknkkarslklar"),
)
_BORC_DISI = tuple((ad, re.compile(rf"(?:{p})(?![a-z])")) for ad, p in BORC_DISI)

# words that make a line debt, whatever stands around them; its amount then has to be in what the reader took over
_BORC_SOZU = re.compile(r"borclanma|kred|fnans|faz|banka|kralama|turev|dgerborc|hrac|cekarlms|ckarlms|tahvl|bono|leasng|fa[kc]tor|repo|sukuk|sertfka|malborc|eurobond"
                        r"|guvencebedel|murabaha|slemlerndenborclar")


def _adlar(r: dict[str, Any]) -> list[tuple[str, int, int]]:
    """The readings of a line's name: alone, with the wrapped lines above or below it, under its heading. Each with the place of
    the line's own letters, which the name has to cover."""
    own = anahtar(r["ad"])
    up, down, head = anahtar(r.get("once") or ""), [anahtar(x) for x in r.get("sonra") or []], anahtar(r.get("baslik") or "")
    out = [(own, 0, len(own))]
    for before in dict.fromkeys(("", up, head)):
        for k in range(len(down[:3]) + 1):
            out.append((before + own + "".join(down[:k]), len(before), len(before) + len(own)))
    return list(dict.fromkeys(out))


def borc_disi(r: dict[str, Any]) -> str | None:
    """The non-debt family of a liability line's name; None when the list does not know it."""
    if _BORC_SOZU.search(anahtar(r["ad"])):
        return None
    for text, a, z in _adlar(r):
        for family, pattern in _BORC_DISI:
            if any(m.start() <= a and m.end() >= z and not _BORC_SOZU.search(m.group(0)) for m in pattern.finditer(text)):
                return family
    return None


def borc_adi(r: dict[str, Any]) -> bool:
    """True when the name says debt; for a wrapped name or one that names only the party, the lines above it («Diğer borçlar» over
    «İlişkili taraflara»). A name taken for debt by mistake cannot pass: its amount is missing in the debt that was read."""
    if _BORC_SOZU.search(anahtar(r["ad"])):
        return True
    return borc_disi(r) is None and _BORC_SOZU.search(anahtar(r.get("once") or "") or anahtar(r.get("baslik") or "")) is not None


# --------------------------------------------------------------------------- #
# sums
# --------------------------------------------------------------------------- #
def cozumle(tutarlar: list[int], hedef: int, pay: int = BIRIM_FARKI) -> tuple[int, ...] | None:
    """Indexes of the lines that make up ``hedef``, when every other line belongs to an exact breakdown of the line above
    it; None when there is no such reading."""
    v, n = tuple(tutarlar), len(tutarlar)
    if n > _EN_COK_SATIR:
        return None

    @lru_cache(None)
    def ends(i: int) -> tuple[int, ...]:
        """where the breakdown of line i may end (longest first); i + 1: it has none"""
        return (*(k for k in range(min(n, i + _EN_COK_DOKUM), i + 1, -1) if total(i + 1, k, v[i]) is not None), i + 1)

    @lru_cache(None)
    def total(a: int, b: int, want: int) -> tuple[int, ...] | None:
        seen: dict[tuple[int, int], tuple[int, ...] | None] = {}

        def walk(i: int, rest: int) -> tuple[int, ...] | None:
            if i == b:
                return () if abs(rest) <= pay else None
            if (i, rest) not in seen:
                seen[(i, rest)] = None
                for k in ends(i):
                    if k <= b and (tail := walk(k, rest - v[i])) is not None:
                        seen[(i, rest)] = (i, *tail)
                        break
            return seen[(i, rest)]

        return walk(a, want)

    return total(0, n, hedef)


# --------------------------------------------------------------------------- #
# the check, in the reader and in the engine
# --------------------------------------------------------------------------- #
def okunan_borc(items: dict[str, Any]) -> int:
    """All debt the reader took over from the face of the statement. «dfy» repeats «ek_diger_finansal_yukumlulukler»."""
    return sum(int(v["value"]) for k, v in items.items() if _BORC_KODU.search(k) and isinstance(v, dict) and isinstance(v.get("value"), (int, float))
               and not (k.startswith("dfy_") and f"ek_diger_finansal_yukumlulukler_{k[4:]}" in items))


def satir_sinifi(r: dict[str, Any], adsiz: frozenset[int] = frozenset()) -> str:
    """borc | the non-debt family | adsiz (an instruction counts the line as undecided); BolumHatasi for an unknown name."""
    if r["v"] in adsiz:
        return "adsiz"
    if borc_adi(r):
        return "borc"
    family = borc_disi(r)
    if family is None:
        raise BolumHatasi(f"s. {r['s']} «{' '.join([r['once'], r['ad'], *r.get('sonra', [])[:1]]).strip()[-110:]}» {r['v']}: bu ad ne borç adları ne de borç dışı adlar listesinde")
    hidden = [d for d in r.get("dokum") or [] if _BORC_SOZU.search(anahtar(d))]
    if hidden:
        raise BolumHatasi(f"s. {r['s']} «{r['ad']}» satırının dökümünde borç adı var: {hidden[:3]}")
    return family


def dogrula(ir: dict[str, Any]) -> None:
    """The three points again, from the statement alone. The engine calls it before it measures: a statement that lost a
    line, or whose debt is not the debt of its own sections, is refused."""
    b, items = ir.get("bolumler"), ir.get("line_items") or {}
    if not isinstance(b, dict) or b.get("surum") != SURUM:
        raise BolumHatasi("bölüm denetimi yok ya da başka sürüm")
    for name in BOLUMLER:
        q = b.get(name)
        if not isinstance(q, dict) or not isinstance(q.get("toplam"), int) or not isinstance(q.get("satirlar"), list):
            raise BolumHatasi(f"{name}: bölüm yok")
        if abs(sum(int(r["tutar"]) for r in q["satirlar"]) - q["toplam"]) > BIRIM_FARKI:
            raise BolumHatasi(f"{name}: satırların toplamı {sum(int(r['tutar']) for r in q['satirlar'])}, basılı toplam {q['toplam']}")
    val = lambda k: (items.get(k) or {}).get("value")  # noqa: E731
    for name, code in _IR_TOPLAM.items():
        if val(code) != b[name]["toplam"]:
            raise BolumHatasi(f"{name}: okunan toplam {val(code)}, bölümün toplamı {b[name]['toplam']}")
    if abs(b["donen"]["toplam"] + b["duran"]["toplam"] - (val("toplam_varliklar") or 0)) > BIRIM_FARKI:
        raise BolumHatasi("dönen ve duran varlıklar toplam varlıkları vermiyor")
    if abs(sum(b[n]["toplam"] for n in ("kv", "uv", "ozkaynak")) - (val("toplam_varliklar") or 0)) > BIRIM_FARKI:
        raise BolumHatasi("yükümlülükler ve özkaynak toplam varlıkları vermiyor")
    debt = sum(int(r["tutar"]) for n in YUKUMLULUK for r in b[n]["satirlar"] if r.get("sinif") == "borc")
    if abs(debt - okunan_borc(items)) > BIRIM_FARKI:
        raise BolumHatasi(f"borç satırlarının toplamı {debt}, okunan borç {okunan_borc(items)}: bir borç satırı okumada yok ya da yanlış yerde")
