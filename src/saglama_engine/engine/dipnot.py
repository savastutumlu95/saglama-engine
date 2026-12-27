"""Dipnot kanıtı — dipnot satırlarını sözlükle sınıflar; ekran başına ispatlı
mahzurlu, ispatlı uygun ve belirsiz toplamlarını üretir.

THE INTERVAL MECHANIC (why this module exists). The statement captions give the
UPPER bound of each screen: every suspect caption is counted whole (Rehber 4.1
son cümle: unexplained income stays impure). The notes give the two things that
tighten it:

* rows PROVEN impure (``faiz``: Rehber 4.1 / 5.1 / 6.1) form the LOWER bound;
* rows PROVEN permissible (``uygun``: Rehber 4.2 / 5.2 / 6.2) are deducted from
  the upper bound as a partial 4D / 5G / 6J adjustment (basis ``dipnot``,
  ``exhaustive=False``), so the existing bounded machinery keeps working;
* rows the label cannot decide (``belirsiz``) stay inside the upper bound and
  outside the lower bound — that residue is exactly what the company's KAFİF
  declaration would settle.

Inputs
------
* ``saglama/rulesets/gelir_kalemleri.yaml`` — the lexicon (Turkish, every rule
  quoted from the Rehber). Loaded by :func:`load_lexicon`.
* ``data/parsed/notes/<TICKER>.json`` — the notes reader's output (NOTES_CONTRACT
  v0.1): ``notes`` keyed by the IR parser's ``line_items`` keys, each with
  ``rows`` (label / value / footnote), ``statement_value`` and ``reconciles``.

Gates (evidence is refused, never guessed)
-----------------------------------------
* a notes file for another ticker raises :class:`DipnotError`; another period or
  another source document makes the whole file unusable (warning recorded);
* a note with ``reconciles: false`` is ignored;
* a note whose ``statement_value`` disagrees with the statement caption, or whose
  rows do not add up to it, is ignored;
* a note whose classification would break ``0 <= lower <= upper`` is ignored.

Label matching is substring search over a Turkish-aware normalised form
(:func:`normalise_label`): ``İ`` becomes ``i`` and ``I`` becomes ``ı`` before
case folding, diacritics are kept, whitespace is collapsed. ``unless`` tokens are
searched in the label AND the row's footnote (a footnote saying the interest is
a participation-account profit share flips a ``faiz`` row to ``uygun``), but a
row the label or footnote splits between a participation product and another
product or bank stays ``belirsiz`` (FONET and DAPGM 30.06.2026, note 5 and 4);
declaration phrases (a bare compliance claim by the company) never change the
class: the claim is written into the row note as a documented question for the
Committee, because a claim is not evidence and the Rehber's reading of the
label stands. A rule marked ``match_footnote`` (permissible instruments only:
the kira sertifikası and the participation banks by name) also decides a row
whose label names nothing (catch-all words, or the low-priority bare «banka
kredileri») from that row's own footnote, when the footnote names nothing else
(LKMNH 30.06.2026 note 6: «Kısa vadeli diğer finansmanlar*», «(*) … kira
sertifikası (sukuk) …»). The footnote names the instrument; it is not a
compliance claim.

A rule's ``exclude`` tokens (gelir_kalemleri v4, 04.11.2026) take the rule
off a row whose label carries one of them; unlike ``unless`` they never flip
the class. Two exceptions use it (third review, THYAO 30.06.2026): a label
that says «faiz dışı» names no interest, so ``faiz_gelirleri`` does not
match it («Bankalardan elde edilen faiz dışı gelirler 971», Not 24 p49, was
counted as proven interest); a label that says «faiz gelir» names the income
itself, so ``finansal_yatirim_deger`` has nothing left to decide and the faiz
rule classifies the row («Finansal yatırımlar faiz geliri 33.523», Not 25 p50,
was left undecided by the priority clash, Rehber 4.1).

NOTES_CONTRACT v0.2 (additive) is consumed too:

* a row's ``rate`` (the verbatim interest-rate cell of a rate-priced borrowing
  table) settles a row the lexicon left undecided on the debt screen: a debt
  priced with an interest rate is proven impure (Rehber 6.1), unless the label
  itself claims a profit share or a participation-finance instrument, in which
  case the rate alone decides nothing and the row stays undecided;
* ``bilanco`` entries (the statement page's own sub-rows of a caption, summing
  exactly to it) are used ONLY when the caption's note is unusable; a caption
  never consumes both, so nothing is counted twice;
* ``joint_captions`` marks notes split from one table over several captions;
  each entry still reconciles to its own caption and is checked as such;
* ``condensed``: the report announces itself as an özet; kept for the record, no sentence depends on it.

Every Turkish sentence the engine writes names captions by their statement
names (``TR_CAPTIONS``), never by an internal key, and never prints an
unknown note number as a question mark.
"""

from __future__ import annotations

import dataclasses
import json
import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import yaml

from . import bekletme
from .errors import DipnotError, RulesetError
from ..ir.talimat import ALT_DUSUMLER, EK_KURALLAR
from .rulesets import DEFAULT_RULESETS_DIR
from .statements import (
    BORC_SUSPECTS,
    EXTRA_LIABILITY_CAPTIONS,
    GELIR_SUSPECTS,
    OTHER_EXTRA_LIABILITY_CAPTIONS,
    TR_CAPTIONS,
    VARLIK_SUSPECTS,
    AdjustmentItem,
    ParsedStatement,
    _CAPTION_ALIASES,
    _IR_PARSER_COMPONENTS,
    _IR_PARSER_MAP,
    _exact_sum,
    _parser_codes,
    with_net_income_gross,
)

LEXICON_FILENAME = "gelir_kalemleri.yaml"
CATEGORIES = ("faiz", "uygun", "belirsiz")
SCREEN_KINDS = ("gelir", "varlik", "borc")
CATEGORY_LABEL_TR = {
    "faiz": "ispatlı mahzurlu",
    "uygun": "ispatlı uygun",
    "belirsiz": "etiketten karar verilemedi",
}
MIXED_RULE_ID = "karisik"
RATE_RULE_ID = "faiz_orani"          # debt priced with an interest rate in the note (Rehber 6.1)
RATE_RULE_SOURCE = "faiz_gelirleri"  # the lexicon rule whose 6.1 basis the rate rule cites
# The rate rule (Rehber 6.1) is method, written in rulesets/: tkbb_current.yaml,
# screens faizli_borclar, numerator.rate_rule (its quote, the printed-range and
# column-header limits, «ayar: acik»), and AMBIGUITIES.md madde 18. Decision 53
# (04.11.2026) kept the stricter behaviour published since 16.09.2026; release 1i
# (05.11.2026) wrote it there and reconciled kafif_interplay.self_declared and
# AMB-18 with it (tests/test_yayin_1i.py pins RATE_RULE_DEFAULT to the ruleset).
# The switch stays for comparison reads only (the red team and the reviewers
# report both readings); publication always measures with the ruleset's setting:
#   SAGLAMA_FAIZ_ORANI=acik   (default = rate_rule.ayar: a debt row the note prices
#                              with its own interest rate is interest-bearing)
#   SAGLAMA_FAIZ_ORANI=kapali (comparison only: a rate cell decides nothing)
RATE_RULE_ENV = "SAGLAMA_FAIZ_ORANI"
RATE_RULE_VALUES = ("acik", "kapali")
RATE_RULE_DEFAULT = "acik"


def rate_rule_enabled() -> bool:
    """The switch of the rate rule (rulesets/tkbb_current.yaml rate_rule; see
    :data:`RATE_RULE_ENV`); an unknown value is refused, never read as either
    behaviour."""
    import os

    value = os.environ.get(RATE_RULE_ENV, RATE_RULE_DEFAULT).strip().casefold()
    if value not in RATE_RULE_VALUES:
        raise RulesetError(f"{RATE_RULE_ENV}={value!r}: expected one of {RATE_RULE_VALUES}")
    return value == "acik"
TOTAL_ROW_LABELS = frozenset({"toplam", "genel toplam", "toplam (net)", "net toplam", "ara toplam"})
ORIGIN_NOTE = "dipnot"
ORIGIN_FACE = "bilanco"

# label words that make a rate cell inconclusive: the company presents the
# financing as a profit share or a participation-finance instrument
_RATE_INCONCLUSIVE = ("kâr pay", "kar pay", "katılım", "katılma", "murabaha", "sukuk", "kira sertifika")
# catch-all words: a label (or footnote) matching only these names no instrument
_GENERIC_TOKENS = frozenset({"diğer", "çeşitli", "sair"})
# A participation wording decides a row only when it covers the whole row. A
# footnote that splits the row between participation banks and other banks
# (FONET 30.06.2026 note 5: «vadeli mevduatlarının 14.974.298 TL'si katılım
# bankalarında 31.363.022 TL'si diğer bankalarda») or a label that names two
# products (DAPGM 30.06.2026 note 4: «Banka - vadeli mevduat ile katılım
# hesabı», all of it time deposits that day) leaves the row undecided: it stays
# in the upper bound and out of the lower bound (fix round 17.10.2026).
_OTHER_BANK_TOKENS = ("diğer banka", "mevduat banka", "ticari banka", "konvansiyonel",
                      "katılım bankası dışı", "katılım bankaları dışı")
# « / » is the notes reader's own parent / child separator («Bankalar / - Vadeli
# mevduat», «Vadeli Mevduatlar / Katılım Bankası Katılım Hesabı - TL»), not a conjunction
_CONJUNCTION = re.compile(r"\s(?:ile|ve|veya)\s|,")
MIXED_ROW_NOTE_TR = ("satır ya da açıklaması tutarı katılım esaslı kalem ile başka kalem veya bankalar "
                     "arasında bölüyor; karışık satır belirsiz sayıldı")
# gelir_kalemleri v3 («Etiketi iki kalemi birlikte adlandıran satır … belirsiz
# kalır: üst sınırda tutulur, alt sınıra girmez») beyond the participation
# wording (9A adjudication, 04.11.2026): a row the faiz rule decides whose
# label joins it with another item that the lexicon proves clean («Banka
# vadeli mevduatları faiz ve kur farkı gelirleri») or with a fund, which the
# lexicon leaves undecided («Vadeli Mevduatlar ve Yatırım Fon Hesapları»,
# YIGIT 30.09.2026 p21; «Fon ve tahviller», SEGMN 30.06.2026 p37). The amount
# is not split between the items, so the row is not proven to hold interest:
# it stays in the upper bound and out of the lower bound. The principal and
# the interest of one loan («Uzun vadeli kredilerin anapara taksitleri ve
# faizleri») are one instrument, not two items, and stay decided.
_FUND_WORD = re.compile(r"\bfon(?:u|lar\w*)?\b")
_INTEREST_ONLY = re.compile(r"^(?:\w+ )?faiz\w*(?: tahakkuk\w*| gider\w*)?$")
_ITEM_SPLIT = re.compile(r"\s(?:ile|ve|veya)\s|,")
JOINED_ITEMS_NOTE_TR = ("satır adı ayrı kalemleri birlikte adlandırıyor ve tutar kalemlere bölünmemiş; "
                        "satır belirsiz sayıldı")


def _two_products(text: str, first: str, second: str) -> bool:
    """``first`` and ``second`` occur in ``text`` joined as two items («X ile Y»,
    «X ve Y», «X, Y»), not as one instrument («katılım bankalarındaki vadeli
    mevduat»)."""
    i, j = text.find(first), text.find(second)
    if i < 0 or j < 0:
        return False
    (a, a_tok), (b, _b_tok) = sorted(((i, first), (j, second)))
    between = text[a + len(a_tok):b]
    return bool(_CONJUNCTION.search(f" {between} "))
# Release 1e (04.11.2026), review of wave 3: the heading / sub-line reading of
# :func:`_across_levels` also runs on the notes files of records that are not
# re-read, and moves two published figures with no correction entry (ALFAS
# 2026/6A varlık lower 0,00 -> 5,96, a figure nobody verified; MEGMT 2026/6A
# 0,28 -> 5,52). Both reviews of that reading made the method
# owner's yes this reading's condition; release 1e kept it off.
# Release 1f: the yes is on record. Decision 57 (04.11.2026): the
# adjudicators read «Bankalar / - Vadeli» rows as time deposits, so the reading is
# ON. Its two published moves are handled per document, never silently: MEGMT
# 2026/6A 0,28 -> 5,52 carries a dated correction entry, and
# ALFAS 2026/6A varlık keeps its published figures through a release hold
# (engine/bekletme.py, rule «kademe_okuma»; data/curated/yayin_bekletme.json) until
# the engine reproduces the verified 7,99 (the face
# derivatives are still missing). The switch stays so a later owner's «no» is one
# line.
ACROSS_LEVELS_READING = True


def _across_levels(token: str, text: str, fragments: tuple[str, ...] = (),
                   names_item: Any = None) -> bool:
    """review wave 3, part 3 (04.11.2026): a two-word fragment of the lexicon read across
    the notes reader's heading / sub-line separator « / »: its first word (the
    qualifier) on a sub-line, its second (the noun) on the heading above it.
    The reader prints a sub-line under its heading as «Banka / -Vadeli»; the
    statement means a time deposit at a bank, the lexicon's «vadeli banka»
    (vadeli_mevduat), but the joined label holds the words in the other order.
    TURGG 30.09.2026 Not 6 p21 «Bankalar / Vadeli 7.247.688» (the note's own
    deposit table prices it at 42,59 %), CCOLA 30.09.2026 Dipnot 4 p21 «Banka /
    -Vadeli 25.872.739», KLRHO 30.06.2026 Dipnot 4 p62 «Banka / -Vadeli TL
    1.607.895», MASFN 30.06.2026 Not 6 p46 «Bankalar / - Vadeli», CRFSA
    30.09.2026 Not 3 p14 «Banka mevduatı / Vadeli 5.696.453». No fragment is
    added and no rule changes: the rule's own two words must both be printed,
    one on each level, in that order of levels; the sub-line's word as a word
    of its own («vadeli», never the «ing» of «İngiliz Sterlini»), the heading's
    as the start of a word («banka» of «Bankalar»). A sub-line that names a
    noun of its own which the rule pairs with the same qualifier («Bankalar /
    Vadeli TL Mevduat», FRMPL 30.09.2026 Not 3 p22; «Banka / - vadeli TL
    mevduat», ALARK) is read on its own: the word between («TL») is the
    lexicon gap the adjudicators left to the lexicon owner, not this reading.

    Merge of wave 3 (04.11.2026): the reading is for a sub-line that names
    nothing on its own («Vadeli», «-Vadeli TL»). A sub-line that a lexicon
    rule already decides by its own words (``names_item``) is read on its own
    and pairs no word with its heading: «Kiralama işlemlerinden borçlar /
    Uzun vadeli kiralama işelmlerinden borçların kısa vadeli kısmı 27.902.858»
    (EUREN 30.06.2026 Dipnot 7 p34, P2's heading over its sub-lines) is a
    lease row, not the türev fragment «vadeli işlem» made of the sub-line's
    «vadeli» and the heading's «işlemlerinden»."""
    if " / " not in text:
        return False
    words = token.split()
    if len(words) != 2:
        return False
    qualifier = re.compile(rf"(?:^|\W){re.escape(words[0])}(?:$|\W)")
    noun = re.compile(rf"(?:^|\W){re.escape(words[1])}")
    own_nouns = [f.split()[1] for f in fragments if len(f.split()) == 2 and f.split()[0] == words[0]]
    parts = text.split(" / ")
    return any(noun.search(head) and qualifier.search(sub) and not any(n in sub for n in own_nouns)
               and not (names_item is not None and names_item(sub))
               for i, head in enumerate(parts) for sub in parts[i + 1:])


FOOTNOTE_NOTE_TR = "satır adı kalemi adlandırmıyor; satırın dipnot açıklaması adlandırıyor"

# gelir_kalemleri sürüm 5 (decision 58, 04.11.2026, release 1f): the lease rule
# also reads a row's own explanation («(**) Kullanım hakkı yükümlülüklerinden
# oluşmaktadır.», BTCIM 30.06.2026 Not 4 p32). It decides the row only when the
# explanation names leases and nothing else: an explanation that joins the lease
# with another item («(*) Kullanım hakkı yükümlülükleri ve akreditiflerden
# oluşmaktadır.», the same page) does not split the amount between the items, so
# the row stays undecided (upper bound only), as a label that joins two items does.
# The footnote rules of sürüm 2 (kira sertifikası, katılım bankası) keep their reading.
FOOTNOTE_SINGLE_ITEM_RULE_IDS = frozenset({"kiralama_borcu"})
# word list 7 (24.12.2026): these two read the row's own star note only when it covers the WHOLE row. One sentence decides; a note that
# prints only a part of the amount, or joins the item with another one, leaves the row open. Whole: «tamamı pos alacaklarından» (MCARD
# p. 31), «1.129.504.830 TL vadeli pos alacakları» beside a row of 1.129.504.830 (AHGAZ p. 43). Not whole: ARASE p. 19, MOBTL p. 23, TABGD.
FOOTNOTE_WHOLE_ROW = {
    "kredi_karti_alacak": re.compile(r"oluş|ilişkin|tamamı|pos alaca|sınıflan|içer"),
    "tufe_depozito": re.compile(r"güvence|depozito|teminat"),
}
_ZARAR_KARSILIGI = re.compile(r"değer (?:düşüklüğü|azalma) karşılı|beklenen (?:kredi )?zarar(?:ı|ları)? karşılı|kredi riski? karşılı")
_NOT_KISMI = re.compile(r"kısmı|kısım|bölüm|kalan |içindeki|içerisindeki|tutarındaki|tarife|tarihinden önce")
_NOT_BASKA = re.compile(r"doğrudan borçlan|takasbank|takas ve saklama|yoldaki|platform|yatırım fon|mevduat|repo|\bçek|senet|\baltın\b")
_NOT_CUMLE = re.compile(r"(?<=[a-zçğıöşü)”\"])\.\s+")
# What the lease rule gained in sürüm 5. A release hold (engine/bekletme.py, rule
# «kiralama_aciklama») keeps the rule's sürüm 4 reading on a named screen of one
# document: without these fragments and without the explanation reading. It exists
# for records the new reading moves to a figure no blind reader has verified yet
# (the hold file names them; each lapses when the record is re-read and verified).
LEASE_RULE_ID = "kiralama_borcu"
LEASE_SURUM_5_FRAGMENTS = frozenset({"kullanım hakkı yükümlülü", "kullanım hakkı varlıklarına ilişkin yükümlülü"})

# extractor warning classes that never block reconciliation (mirrors
# saglama_engine.ir.notes.INFO_CLASSES; a test pins the two together)
NOTE_INFO_CLASSES = frozenset({
    "ref_derived", "ref_missing", "ref_mismatch", "subtotal_collapsed", "region_open", "table_choice",
    "joint_reconciled", "rate_rows", "bilanco_rows", "face_line_excluded", "table_topic", "face_lines",
    "detail_table", "sub_line_note", "subtotal_joined", "split_rows", "participation_rate", "participation_rows",
    "subtotal_kept", "net_presentation", "reading_instruction",
})
# which engine captions feed which screen (KAFİF 4C / 5F / 6I sides)
SCREEN_CAPTIONS: dict[str, tuple[str, ...]] = {
    "gelir": GELIR_SUSPECTS,
    "varlik": VARLIK_SUSPECTS,
    "borc": BORC_SUSPECTS,
}
_CAPTION_SCREEN: dict[str, str] = {
    cap: kind for kind, caps in SCREEN_CAPTIONS.items() for cap in caps
}

# notes-file key (IR parser line_items key, engine key or alias) -> engine caption.
# The borrowing rows read without a heading (parser >= 0.4.18: «Banka
# kredileri», «İhraç Edilmiş Borçlanma Araçları», «Finansal Borçlar») have
# notes under their own codes and feed the caption they sum into.
COMPONENT_NOTE_KEYS: frozenset[str] = frozenset(
    code for codes in _IR_PARSER_COMPONENTS.values() for code in codes)
NOTE_KEY_TO_CAPTION: dict[str, str] = {
    **{code: eng for eng, codes in _IR_PARSER_MAP.items() for code in codes},
    **{code: eng for eng, codes in _IR_PARSER_COMPONENTS.items() for code in codes},
    **{eng: eng for eng in _IR_PARSER_MAP},
    **_CAPTION_ALIASES,
}


# --------------------------------------------------------------------------- #
# Turkish-aware normalisation + display helpers
# --------------------------------------------------------------------------- #
_TR_CASE = str.maketrans({"İ": "i", "I": "ı"})
_QUOTE_MARKS = str.maketrans({"’": "'", "‘": "'", "`": "'", "´": "'"})


# words a PDF text layer prints without the space between them, read as the
# two words for matching only (the label itself stays as printed): «-Vadelimevduat
# 1.651.286», «-Vadesizmevduat 735.197» (ZOREN 30.06.2026 Dipnot 4 p29)
_GLUED_LABEL_WORDS = re.compile(r"\b(vadeli|vadesiz)(?=mevduat)")


def _unglue_label(text: str) -> str:
    return _GLUED_LABEL_WORDS.sub(r"\1 ", text)


def normalise_label(text: Any) -> str:
    """Casefold with the Turkish dotted/dotless i handled, diacritics kept,
    whitespace collapsed: ``"Kâr Payı  GELİRLERİ"`` -> ``"kâr payı gelirleri"``."""
    s = unicodedata.normalize("NFC", str(text if text is not None else ""))
    s = s.translate(_TR_CASE).casefold().translate(_QUOTE_MARKS)
    return re.sub(r"\s+", " ", s).strip()


def format_amount_tr(value: Decimal, unit: str | None) -> str:
    """``1790729`` + ``"TL"`` -> ``"1.790.729 TL"`` (Turkish separators)."""
    if value == value.to_integral_value():
        body = f"{int(value):,}".replace(",", ".")
    else:
        body = f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    if unit and unit != "belirtilmemiş":
        return f"{body} {unit}"
    return f"{body} (birim belirtilmemiş)"


def format_pct_tr(value: Decimal) -> str:
    """``Decimal("96.12")`` -> ``"96,12"``."""
    return f"{value:.2f}".replace(".", ",")


def caption_tr(key: str) -> str:
    """Statement name of an engine caption, a parser key or an alias
    (``kv_borclanmalar`` -> ``Kısa Vadeli Borçlanmalar``); never the key."""
    engine_key = NOTE_KEY_TO_CAPTION.get(str(key), str(key))
    return TR_CAPTIONS.get(engine_key, "sözlük dışı kalem")


# a caption the statement prints in two sections, each with its own amount: the line a sentence speaks of, not their sum
# («Finansal Yatırımlar (dönen+duran)» stood twice with two amounts; readers, 24.12.2026)
_BOLUM_TR = {"donen": "dönen varlıklar", "duran": "duran varlıklar", "kv": "kısa vadeli", "uv": "uzun vadeli"}
_BOLUMLU = ("finansal_yatirimlar", "diger_borclar", *EXTRA_LIABILITY_CAPTIONS)


def line_tr(key: str) -> str:
    """The statement line of a parser key: ``finansal_yatirimlar_duran`` -> «Finansal Yatırımlar, duran varlıklar»."""
    base, _, half = str(key).rpartition("_")
    name = caption_tr(key)
    return f"{name}, {_BOLUM_TR[half]}" if base in _BOLUMLU and half in _BOLUM_TR else name


_REF_PREFIX = re.compile(r"^(?:dipnot|not)\s*[.:\-\s]*", re.IGNORECASE)


def clean_note_ref(ref: Any) -> str:
    """``"not.5"`` -> ``"5"``, ``"3, 16"`` -> ``"3, 16"``; ``"22,1"`` is note 22.1; empty when unknown."""
    if ref is None:
        return ""
    iki = re.fullmatch(r"\s*(\d{1,2})\s*-\s*(\d{1,2})\s*", str(ref))
    if iki and int(iki.group(1)) < int(iki.group(2)):
        return f"{iki.group(1)}, {iki.group(2)}"          # «4-9» (BINBN p4) cites two notes
    m = re.fullmatch(r"\s*(\d{1,2}),(\d{1,2})\s*", str(ref))
    if m and int(m.group(2)) <= int(m.group(1)):
        return f"{m.group(1)}.{m.group(2)}"
    parts = [_REF_PREFIX.sub("", p.strip()).strip(" .:-") for p in str(ref).split(",")]
    return ", ".join(p for p in parts if p)


_BASLIK_NO = re.compile(r"\s*(?:dipnot|not)?\s*[.:\-–—]?\s*(\d{1,2}(?:\.\d{1,2})?)(?![\d,])", re.IGNORECASE)


def heading_ref(ref: str, heading: str) -> str:
    """The number the note's own heading prints, where the statement cites another one: the rows stand under «NOT 54 –
    NAKİT AKIŞ TABLOSUNA İLİŞKİN AÇIKLAMALAR», the balance sheet prints 53 (DNISI, FADE p3; PARSN and OZRDN p5, one too low)."""
    m = _BASLIK_NO.match(heading or "")
    if not ref or not m or not re.search(r"[^\W\d_]{3}", heading):
        return ref
    own, cited = m.group(1), [p for p in ref.split(", ") if p]
    return ref if any(c == own or c.startswith(own + ".") or own.startswith(c + ".") for c in cited) else own


def join_note_refs(refs: Any) -> str:
    """One list out of several references, each note once and in order: ``{"9", "9, 33"}`` -> ``"9, 33"``."""
    parts = {p for ref in refs for p in str(ref or "").split(", ") if p}
    return ", ".join(sorted(parts, key=lambda p: [(0, int(x), "") if x.isdigit() else (1, 0, x) for x in re.split(r"[.\-/ ]+", p)]))


def note_refs_tr(ref: str) -> str:
    """``"9, 33"`` as a sentence names two notes: ``"9 ve 33"``."""
    head, _, last = ref.rpartition(", ")
    return f"{head} ve {last}" if head else last


def note_label_tr(origin: str, ref: str, pages: tuple[int, ...] = ()) -> str:
    """"Dipnot 11", "Dipnot 9 ve 33", "Dipnot (numarası okunamadı)" or "Bilanço alt satırları (sayfa 4)"."""
    if origin == ORIGIN_FACE:
        where = ", ".join(str(p) for p in pages)
        return f"Bilanço alt satırları (sayfa {where})" if where else "Bilanço alt satırları"
    return f"Dipnot {note_refs_tr(ref)}" if ref else "Dipnot (numarası okunamadı)"


# --------------------------------------------------------------------------- #
# lexicon
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Basis:
    source: str
    clause: str
    quote: str
    pdf_page: Any = None
    screens: tuple[str, ...] = ()   # empty = every screen of the rule


@dataclass(frozen=True)
class Rule:
    id: str
    category: str
    screens: tuple[str, ...]
    match: tuple[str, ...]          # normalised
    unless: tuple[str, ...]         # normalised
    priority: int
    bases: tuple[Basis, ...]
    note: str = ""
    # the rule may also be read from the row's own footnote when the row label
    # names nothing (see Lexicon.classify); permissible rules only
    match_footnote: bool = False
    # gelir_kalemleri v4: tokens that, found in the matched text (the row label),
    # take the rule off that row altogether. Unlike ``unless`` they never flip
    # the class to «uygun»: the rule simply does not match, and the row is left
    # to the other rules that match it (none: the default class, belirsiz)
    exclude: tuple[str, ...] = ()
    # gelir_kalemleri v6: words in which an ``unless`` token means something else
    # («yatırım fonları katılım belgeleri» are a fund's units, GLYHO 30.09.2026
    # p30): the token found only there flips nothing
    unless_except: tuple[str, ...] = ()

    @property
    def generic(self) -> bool:
        """A rule that matches only catch-all words («diğer», «çeşitli», «sair»)
        says nothing about the instrument."""
        return set(self.match) <= _GENERIC_TOKENS

    def basis_for(self, screen: str) -> Basis:
        for b in self.bases:
            if not b.screens or screen in b.screens:
                return b
        return self.bases[0]


@dataclass(frozen=True)
class Classification:
    category: str
    rule_id: str | None
    basis_clause: str | None
    basis_quote: str | None
    note: str                       # Turkish: how the decision was reached
    matched: tuple[str, ...] = ()   # every rule id that matched the label


@dataclass(frozen=True)
class Lexicon:
    lexicon_id: str
    version: str
    rules: tuple[Rule, ...]
    declaration_phrases: tuple[str, ...]
    default_category: str
    source_path: Path
    raw: dict[str, Any] = field(repr=False)
    # screens on which the joined-label rule keeps its published behaviour for
    # one record (engine/bekletme.py, rule «iki_kalem»; set by build_evidence)
    joined_rule_off: frozenset[str] = frozenset()
    # screens on which the heading / sub-line reading (:func:`_across_levels`) keeps
    # its published behaviour (off) for one record (engine/bekletme.py, rule
    # «kademe_okuma»; set by build_evidence; release 1f, decision 57)
    across_levels_off: frozenset[str] = frozenset()
    # screens on which the lease rule keeps its sürüm 4 reading (no sürüm 5 fragment,
    # no explanation reading) for one record (engine/bekletme.py, rule
    # «kiralama_aciklama»; set by build_evidence; release 1f, decision 58)
    lease_v5_off: frozenset[str] = frozenset()

    def rate_basis(self) -> Basis | None:
        """The Rehber 6.1 basis the rate rule cites (from the faiz rule); None
        when the lexicon does not carry it, in which case no rate row is decided."""
        for rule in self.rules:
            if rule.id == RATE_RULE_SOURCE and "borc" in rule.screens:
                basis = rule.basis_for("borc")
                if basis.clause == "6.1":
                    return basis
        return None

    def _candidates(self, text: str, context: str, screen: str,
                    foot: str = "") -> list[tuple[Rule, str, bool, bool]]:
        """Rules whose match tokens occur in ``text``; ``unless`` tokens are
        searched in ``context`` (the label and the footnote ``foot``). Each
        candidate is (rule, category, overridden, mixed): an ``unless`` token
        flips the row to ``uygun`` unless the row is mixed (see
        :data:`_OTHER_BANK_TOKENS`), which leaves it ``belirsiz``."""
        out: list[tuple[Rule, str, bool, bool]] = []

        def names_item(part: str) -> bool:
            # a sub-line some non-generic rule of the lexicon decides by its own words
            return any(tok in part for r in self.rules if not r.generic for tok in r.match)
        for rule in self.rules:
            if screen not in rule.screens:
                continue
            if rule.id == LEASE_RULE_ID and screen in self.lease_v5_off:
                rule = dataclasses.replace(rule, match=tuple(m for m in rule.match if m not in LEASE_SURUM_5_FRAGMENTS),
                                           match_footnote=False)
            if not any(tok in text for tok in rule.match) and \
                    not (ACROSS_LEVELS_READING and screen not in self.across_levels_off and
                         any(_across_levels(tok, text, rule.match, names_item) for tok in rule.match)):
                continue
            if any(tok in text for tok in rule.exclude):
                # v4: the text says the rule does not apply («faiz dışı gelirler»
                # names no interest; «Finansal yatırımlar faiz geliri» names the
                # income, so the investment-kind rule has nothing left to decide)
                continue
            category, overridden, mixed = rule.category, False, False
            said = context
            for phrase in rule.unless_except:
                said = said.replace(phrase, " ")
            hits = [tok for tok in rule.unless if tok in said]
            if hits and not any(tok in text for tok in hits) and foot \
                    and self._footnote_names_row_apart(text, foot, hits, screen):
                hits = []          # the participation wording is another item's (see below)
            if hits:
                in_text = [tok for tok in hits if tok in text]
                if in_text:
                    mixed = any(_two_products(text, m, u) for m in rule.match if m in text for u in in_text)
                else:
                    mixed = bool(foot) and any(tok in foot for tok in _OTHER_BANK_TOKENS)
                if mixed:
                    category = "belirsiz"
                else:
                    category, overridden = "uygun", True
            out.append((rule, category, overridden, mixed))
        return out

    def _footnote_names_row_apart(self, text: str, foot: str, hits: list[str], screen: str) -> bool:
        """review wave 3, part 3 (04.11.2026), gelir_kalemleri v3 («katılım ifadesi bir
        satırı yalnız satırın tamamını kapsıyorsa uygun sınıfına çevirir»): a
        footnote that lists several instruments, among them the row's own and,
        as another item, the participation instrument whose ``unless`` token it
        carries, does not cover the row. CRFSA 30.09.2026 Not 4 p15 (sha
        39121039…): one «(*)» note shared by «Tahvil ve Sukuk ihracı (*) (**)»,
        «Sabit faiz oranlı banka kredileri (*)», «Faktoring (*)» and «Değişken
        faiz oranlı banka kredileri (*)» reads «… kısa ve uzun vadeli banka
        kredileri, tahvil ve sukuk ihracı ve faktöring aşağıdakilerden
        oluşmaktadır:»; its «sukuk» turned the interest-labelled bank loans
        ``uygun``. The list must join the participation item with an item the
        lexicon decides as interest-bearing by a rule of its own (the label
        rule of v3, :meth:`_joins_faiz_item`), and one of its other items must
        name the row's own instrument. Then the token is the other item's and
        the row keeps its own class; nothing changes otherwise."""
        if not self._joins_faiz_item(foot, screen):
            return False
        items = [p.strip(" -–—*()[]:.;") for p in _ITEM_SPLIT.split(f" {foot} ")]
        items = [p for p in items if p]
        if len(items) < 2:
            return False
        own = {tok for rule in self.rules if screen in rule.screens and not rule.generic
               for tok in rule.match if tok in text and tok != "faiz" and not any(h in tok for h in hits)}
        return any(not any(h in item for h in hits) and any(tok in item for tok in own) for item in items)

    def _footnote_classification(self, foot: str, screen: str,
                                 matched: tuple[str, ...]) -> Classification | None:
        """A row whose label names nothing («Kısa vadeli diğer finansmanlar*»)
        is decided by its own footnote when the footnote names a permissible
        instrument and nothing else: LKMNH 30.06.2026 note 6, «(*) Şirket'in
        ihraç ettiği kira sertifikası (sukuk) ve kıst kar payı gideri
        tutarıdır.» (Rehber 6.2). A footnote that also names a loan, a bank
        that is not a participation bank or interest decides nothing, and a
        note heading never decides: it covers every row of the note."""
        if not foot:
            return None
        found = [c for c in self._candidates(foot, foot, screen) if not c[0].generic]
        eligible = [c for c in found if c[0].match_footnote and c[1] == "uygun" and c[0].id not in FOOTNOTE_WHOLE_ROW]
        if not eligible or {c[1] for c in found} != {"uygun"}:
            return None
        rule = max(eligible, key=lambda c: c[0].priority)[0]
        if rule.id in FOOTNOTE_SINGLE_ITEM_RULE_IDS and self._footnote_joins_other_item(foot, rule):
            return None
        basis = rule.basis_for(screen)
        note = f"{rule.id}: {CATEGORY_LABEL_TR['uygun']} (Rehber {basis.clause}); {FOOTNOTE_NOTE_TR}"
        return Classification("uygun", rule.id, basis.clause, basis.quote, note,
                              tuple(dict.fromkeys((*matched, *(c[0].id for c in found)))))

    @staticmethod
    def _footnote_joins_other_item(foot: str, rule: Rule) -> bool:
        """True when the explanation ``foot`` joins the item ``rule`` names with
        another one: some part of it («X ve Y», «X ile Y», «X, Y») carries none of
        the rule's own fragments (see :data:`FOOTNOTE_SINGLE_ITEM_RULE_IDS`)."""
        parts = [p.strip(" -–—*()[].") for p in _ITEM_SPLIT.split(f" {foot} ")]
        parts = [p for p in parts if p]
        return len(parts) > 1 and any(not any(tok in part for tok in rule.match) for part in parts)

    def whole_row_footnote(self, label: Any, footnote: Any, value: Any, screen: str) -> Classification | None:
        """The class a row's own star note gives a row whose name says nothing, when the note covers the whole row (:data:`FOOTNOTE_WHOLE_ROW`)."""
        sentences = [normalise_label(c) for c in _NOT_CUMLE.split(" ".join(str(footnote or "").split()))]
        for rule in self.rules:
            says = FOOTNOTE_WHOLE_ROW.get(rule.id)
            if says is None or screen not in rule.screens:
                continue
            own = [c for c in sentences if any(tok in c for tok in rule.match)]
            if not own or not any(says.search(c) for c in own) or any(_NOT_BASKA.search(c) for c in own):
                continue
            amount = f"{int(value):,}".replace(",", ".") if value == int(value) else ""
            if any(_NOT_KISMI.search(c) and not (c in own and amount and re.search(rf"(?<![\d.]){re.escape(amount)}(?![\d.])", c)) for c in sentences):
                continue
            basis = rule.basis_for(screen)
            note = f"{rule.id}: {CATEGORY_LABEL_TR['uygun']} (Rehber {basis.clause}); {FOOTNOTE_NOTE_TR}"
            return Classification("uygun", rule.id, basis.clause, basis.quote, note, (rule.id,))
        return None

    def _part_category(self, part: str, screen: str) -> tuple[str | None, bool]:
        """(category, decided by a rule of its own that is not catch-all) of
        one item of a joined label; (None, False) when no rule matches."""
        candidates = [c for c in self._candidates(part, part, screen) if not c[0].generic]
        if not candidates:
            return None, False
        top = max(c[0].priority for c in candidates)
        categories = {c[1] for c in candidates if c[0].priority == top}
        return (categories.pop() if len(categories) == 1 else "belirsiz"), True

    def _joins_other_item(self, lab: str, screen: str) -> bool:
        """True when ``lab`` joins its faiz item with an item the lexicon proves
        clean, or with a fund that it does not prove to hold interest (see
        :data:`_FUND_WORD`)."""
        parts = [p.strip(" -–—*()[]") for p in _ITEM_SPLIT.split(f" {lab} ")]
        parts = [p for p in parts if p]
        if len(parts) < 2:
            return False
        for part in parts:
            category, decided = self._part_category(part, screen)
            if decided and category == "uygun":
                return True
            if _FUND_WORD.search(part) and category != "faiz":
                return True
        return False

    def _joins_faiz_item(self, lab: str, screen: str) -> bool:
        """True when ``lab`` joins its clean item with an item the lexicon
        decides as interest-bearing by a rule of its own («Tahvil ve sukuk»:
        the bonds are faiz, the sukuk clean, the amount not split; KARSN
        30.06.2026 Not 7 p38). gelir_kalemleri v3: a participation wording
        decides a row only when it covers the whole row."""
        parts = [p.strip(" -–—*()[]") for p in _ITEM_SPLIT.split(f" {lab} ")]
        parts = [p for p in parts if p]
        if len(parts) < 2:
            return False
        # the interest of the instrument the row names («… finansal kiralama
        # borçlarının anapara taksitleri ve faizleri», BLUME 30.06.2026 Not 8
        # p24) is part of that instrument, not a second item
        # (« / TL»: the reader's parent / child separator, a rate table's
        # currency row under the same label, MEYSU 30.06.2026)
        return any(self._part_category(part, screen) == ("faiz", True)
                   and not _INTEREST_ONLY.match(part.split(" / ")[0].strip())
                   for part in parts)

    def classify(self, label: Any, footnote: Any, screen: str) -> Classification:
        """Classify one note row for one screen (see module docstring)."""
        if screen not in SCREEN_KINDS:
            raise ValueError(f"unknown screen kind {screen!r}")
        lab = _unglue_label(normalise_label(label))
        foot = normalise_label(footnote)
        both = (lab + " " + foot).strip()
        candidates = self._candidates(lab, both, screen, foot)
        matched = tuple(c[0].id for c in candidates)
        if all(c[0].priority < 0 for c in candidates):
            # the label names nothing a rule of its own decides («diğer …»,
            # bare «banka kredileri»): the row's footnote may
            by_footnote = self._footnote_classification(foot, screen, matched)
            if by_footnote is not None:
                return by_footnote
        if not candidates:
            return Classification(
                self.default_category, None, None, None,
                "Sözlükte karşılığı bulunmadı; belirsiz sayıldı.", matched,
            )
        top = max(c[0].priority for c in candidates)
        winners = [c for c in candidates if c[0].priority == top]
        mixed_below = next((c for c in candidates if c[3] and c not in winners), None)
        if mixed_below is not None and not any(c[3] for c in winners):
            # a label that joins two products (one of them participation-based)
            # splits the row's amount: undecided even when the rule of the
            # participation product ranks higher («Tahvil ve sukuk», KARSN
            # 30.06.2026 Dipnot 12: the bond rule sees the joined sukuk, the
            # sukuk rule alone took the whole row as permissible; red team
            # 4.11.2026, exposed when the class U03 fix made the note usable)
            winners = [mixed_below]
        categories = {c[1] for c in winners}
        if len(categories) > 1:
            ids = ", ".join(sorted(c[0].id for c in winners))
            return Classification(
                "belirsiz", MIXED_RULE_ID, None, None,
                f"Satır birden fazla sınıfla eşleşti ({ids}); karışık satır belirsiz sayıldı.",
                matched,
            )
        rule, category, overridden, mixed = winners[0]
        if not mixed and screen not in self.joined_rule_off and (
                (category == "faiz" and self._joins_other_item(lab, screen))
                or (category == "uygun" and self._joins_faiz_item(lab, screen))):
            return Classification(
                "belirsiz", MIXED_RULE_ID, None, None,
                f"{rule.id}: {JOINED_ITEMS_NOTE_TR}.", matched,
            )
        basis = rule.basis_for(screen)
        note = f"{rule.id}: {CATEGORY_LABEL_TR[category]} (Rehber {basis.clause})"
        if mixed:
            note += f"; {MIXED_ROW_NOTE_TR}"
        elif overridden:
            note += "; açıklama kalemin katılım esaslı olduğunu söylüyor"
        elif category == "faiz" and any(p in both for p in self.declaration_phrases):
            # A bare compliance claim by the company is recorded, never counted:
            # the Rehber's own reading of the label stands and the claim becomes
            # a documented question for the Committee.
            note += ("; şirket dipnotunda uygunluk iddiası var, iddia kanıt sayılmadı "
                     "ve sınıf değişmedi")
        return Classification(category, rule.id, basis.clause, basis.quote, note, matched)


def _tokens(raw: Any, ctx: str) -> tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or any(not isinstance(t, str) or not t.strip() for t in raw):
        raise RulesetError(f"{ctx}: expected a list of non-empty strings")
    return tuple(normalise_label(t) for t in raw)


def _parse_basis(raw: Any, sources: dict[str, Any], ctx: str) -> Basis:
    if not isinstance(raw, dict):
        raise RulesetError(f"{ctx}: basis must be a mapping")
    source = raw.get("source")
    if not isinstance(source, str) or source not in sources:
        raise RulesetError(f"{ctx}: basis source {source!r} is not defined in sources")
    clause = raw.get("clause")
    quote = raw.get("quote")
    if not clause or not isinstance(quote, str) or not quote.strip():
        raise RulesetError(f"{ctx}: basis requires clause and a verbatim quote")
    screens = raw.get("screens") or ()
    if screens and (not isinstance(screens, list) or any(s not in SCREEN_KINDS for s in screens)):
        raise RulesetError(f"{ctx}: basis screens must be a subset of {SCREEN_KINDS}")
    return Basis(source=source, clause=str(clause), quote=quote.strip(),
                 pdf_page=raw.get("pdf_page"), screens=tuple(screens))


def parse_lexicon(raw: dict[str, Any], source_path: Path) -> Lexicon:
    ctx = f"lexicon {source_path.name}"
    lexicon_id = raw.get("sozluk_id")
    if not isinstance(lexicon_id, str) or not lexicon_id:
        raise RulesetError(f"{ctx}: sozluk_id missing")
    sources = raw.get("sources")
    if not isinstance(sources, dict) or not sources:
        raise RulesetError(f"{ctx}: sources missing")
    for name, src in sources.items():
        if not isinstance(src, dict) or not src.get("url") or not src.get("file") \
                or not re.fullmatch(r"[0-9a-fA-F]{64}", str(src.get("sha256", ""))):
            raise RulesetError(f"{ctx}: source {name!r} requires url, file and SHA-256")
    default_category = str(raw.get("default_category", "belirsiz"))
    if default_category not in CATEGORIES:
        raise RulesetError(f"{ctx}: default_category {default_category!r} not in {CATEGORIES}")
    rules_raw = raw.get("rules")
    if not isinstance(rules_raw, list) or not rules_raw:
        raise RulesetError(f"{ctx}: rules must be a non-empty list")
    rules: list[Rule] = []
    seen: set[str] = set()
    for n, r in enumerate(rules_raw, 1):
        rctx = f"{ctx} rule #{n}"
        if not isinstance(r, dict):
            raise RulesetError(f"{rctx}: must be a mapping")
        rid = r.get("id")
        if not isinstance(rid, str) or not re.fullmatch(r"[a-z0-9_]+", rid):
            raise RulesetError(f"{rctx}: id must be a lowercase ascii identifier")
        if rid in seen:
            raise RulesetError(f"{rctx}: duplicate id {rid!r}")
        seen.add(rid)
        rctx = f"{ctx} rule {rid!r}"
        category = r.get("category")
        if category not in CATEGORIES:
            raise RulesetError(f"{rctx}: category {category!r} not in {CATEGORIES}")
        screens_raw = r.get("screens") or list(SCREEN_KINDS)
        if not isinstance(screens_raw, list) or not screens_raw \
                or any(s not in SCREEN_KINDS for s in screens_raw):
            raise RulesetError(f"{rctx}: screens must be a non-empty subset of {SCREEN_KINDS}")
        match = _tokens(r.get("match"), f"{rctx} match")
        if not match:
            raise RulesetError(f"{rctx}: match must list at least one token")
        unless = _tokens(r.get("unless"), f"{rctx} unless")
        exclude = _tokens(r.get("exclude"), f"{rctx} exclude")
        unless_except = _tokens(r.get("unless_except"), f"{rctx} unless_except")
        if any(not any(tok in phrase for tok in unless) for phrase in unless_except):
            raise RulesetError(f"{rctx}: an unless_except phrase holds one of the unless tokens")
        if any(tok in m for tok in exclude for m in match):
            # an exclusion inside a match token would switch the rule off for
            # every row it matches; that is a deleted rule, not an exception
            raise RulesetError(f"{rctx}: an exclude token may not occur inside a match token")
        priority = r.get("priority", 0)
        if isinstance(priority, bool) or not isinstance(priority, int):
            raise RulesetError(f"{rctx}: priority must be an integer")
        basis_raw = r.get("basis")
        basis_list = basis_raw if isinstance(basis_raw, list) else [basis_raw]
        if not basis_list or basis_raw is None:
            raise RulesetError(f"{rctx}: basis missing; alıntısız kural sözlüğe giremez")
        bases = tuple(_parse_basis(b, sources, f"{rctx} basis") for b in basis_list)
        match_footnote = r.get("match_footnote", False)
        if not isinstance(match_footnote, bool):
            raise RulesetError(f"{rctx}: match_footnote must be a boolean")
        if match_footnote and category != "uygun":
            # a footnote may prove a row permissible; it never proves interest
            raise RulesetError(f"{rctx}: match_footnote is allowed on uygun rules only")
        rules.append(Rule(
            id=rid, category=category, screens=tuple(screens_raw), match=match,
            unless=unless, priority=priority, bases=bases,
            note=" ".join(str(r.get("note", "")).split()),
            match_footnote=match_footnote,
            exclude=exclude, unless_except=unless_except,
        ))
    phrases = _tokens(raw.get("declaration_phrases"), f"{ctx} declaration_phrases")
    return Lexicon(
        lexicon_id=lexicon_id,
        version=str(raw.get("version") or "belirtilmemiş"),
        rules=tuple(rules),
        declaration_phrases=phrases,
        default_category=default_category,
        source_path=source_path,
        raw=raw,
    )


def is_lexicon_file(raw: Any) -> bool:
    """A rulesets-dir YAML that is the lexicon, not a ruleset (loader/audit skip)."""
    return isinstance(raw, dict) and "sozluk_id" in raw and "screens" not in raw


def load_lexicon(path: Path | None = None) -> Lexicon:
    """Load ``gelir_kalemleri.yaml``; ``path`` may be the file or its directory."""
    p = Path(path) if path is not None else DEFAULT_RULESETS_DIR
    if p.is_dir():
        p = p / LEXICON_FILENAME
    if not p.is_file():
        raise RulesetError(f"lexicon file not found: {p}")
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise RulesetError(f"lexicon {p.name}: YAML parse failed: {exc}") from exc
    if not isinstance(raw, dict):
        raise RulesetError(f"lexicon {p.name}: top level must be a mapping")
    return parse_lexicon(raw, p)


# --------------------------------------------------------------------------- #
# notes file (NOTES_CONTRACT v0.1)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class NoteRow:
    label: str
    value: Decimal
    footnote: str = ""
    rate: str = ""                 # verbatim interest-rate cell (v0.2), empty when none
    # the row was read at the place a written instruction names
    # (ir/talimat.py): {"sinif", "kural", "sayfa", "sutun"[, "karar"]}
    talimat: dict[str, Any] | None = None
    bilanco: int | None = None     # the statement's own page the row was read on (a sub-line the note does not print)


@dataclass(frozen=True)
class Note:
    key: str                       # key as written in the file
    caption: str | None            # engine caption key; None = outside the screens
    dipnot_ref: str                # cleaned note number; empty when unknown
    pages: tuple[int, ...]
    heading: str
    statement_value: Decimal | None
    total_row: Decimal | None
    rows: tuple[NoteRow, ...]
    reconciles: bool
    warnings: tuple[str, ...]
    origin: str = ORIGIN_NOTE      # dipnot | bilanco (v0.2)
    joint_captions: tuple[str, ...] = ()
    # notes >= 0.2.4.8.6: the gross income rows of a net-only face line (AMB-12),
    # with the face line and the rows set apart (see :func:`net_presentation_gross`)
    net_sunum: dict[str, Any] | None = None
    # no note was read for the caption: the sub-lines the statement prints under it,
    # each with its amount and its own note number (ir/notes.py alt_satir_dipnotlari)
    alt_satirlar: tuple[tuple[Decimal, str], ...] = ()
    # the note number the statement prints for the line although the document has no such note (KOCMT p4: 28)
    olmayan_dipnot: str = ""

    @property
    def label(self) -> str:
        return note_label_tr(self.origin, self.dipnot_ref, self.pages)


@dataclass(frozen=True)
class NotesDocument:
    ticker: str
    period_end: str
    source: dict[str, Any]
    extractor_version: str
    extracted_at: str
    notes: dict[str, Note]
    path: str = ""
    condensed: bool = False        # the report announces itself as özet ara dönem (v0.2)
    talimat: dict[str, Any] = field(default_factory=dict)   # the reading instruction's stamp (ir/talimat.py)
    ek_suphe: tuple[dict[str, Any], ...] = ()               # undecided amounts outside the form's lines (same file)
    beyan_dusumu: dict[str, Any] | None = None              # participation loans the company declares (same file)
    oran_notu: dict[str, Any] | None = None                 # a printed loan rate that proves no row (same file)
    ticari_faiz: dict[str, Any] | None = None               # interest on trade the statement ties to no debt (same file)
    alt_dusumler: tuple[dict[str, Any], ...] = ()           # what comes off the proven loans (same file)
    j2_dusulmez: str = ""                                   # why the form's participation loans do not (same file)


def _amount(x: Any, ctx: str, *, optional: bool = False) -> Decimal | None:
    if x is None:
        if optional:
            return None
        raise DipnotError(f"{ctx}: amount missing")
    if isinstance(x, bool) or not isinstance(x, (int, float, str, Decimal)):
        raise DipnotError(f"{ctx}: not numeric: {x!r}")
    try:
        value = Decimal(str(x))
    except (InvalidOperation, ValueError) as exc:
        raise DipnotError(f"{ctx}: not numeric: {x!r}") from exc
    if not value.is_finite():
        raise DipnotError(f"{ctx}: amount must be finite")
    return value


def parse_notes(data: dict[str, Any], origin: str = "<dict>") -> NotesDocument:
    ctx = f"notes {origin}"
    if not isinstance(data, dict):
        raise DipnotError(f"{ctx}: top level must be a mapping")
    ticker = str(data.get("ticker") or "").upper()
    if not ticker:
        raise DipnotError(f"{ctx}: ticker missing")
    period_end = data.get("period_end")
    if not isinstance(period_end, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", period_end):
        raise DipnotError(f"{ctx}: period_end must be YYYY-MM-DD")
    source = data.get("source") or {}
    if not isinstance(source, dict):
        raise DipnotError(f"{ctx}: source must be a mapping")
    notes_raw = data.get("notes")
    if not isinstance(notes_raw, dict):
        raise DipnotError(f"{ctx}: notes must be a mapping")
    face_raw = data.get("bilanco")
    if face_raw is None:
        face_raw = {}
    if not isinstance(face_raw, dict):
        raise DipnotError(f"{ctx}: bilanco must be a mapping")
    condensed = data.get("condensed", False)
    if not isinstance(condensed, bool):
        raise DipnotError(f"{ctx}: condensed must be a boolean")
    notes: dict[str, Note] = {}
    for key, n in notes_raw.items():
        notes[str(key)] = _parse_note(str(key), n, f"{ctx} note {key!r}", ORIGIN_NOTE)
    for key, n in face_raw.items():
        file_key = f"{key}@{ORIGIN_FACE}"
        notes[file_key] = _parse_note(str(key), n, f"{ctx} bilanco {key!r}", ORIGIN_FACE)
    return NotesDocument(
        ticker=ticker,
        period_end=period_end,
        source=dict(source),
        extractor_version=str(data.get("extractor_version") or ""),
        extracted_at=str(data.get("extracted_at") or ""),
        notes=notes,
        path=origin,
        condensed=condensed,
        talimat=dict(data["talimat"]) if isinstance(data.get("talimat"), dict) else {},
        ek_suphe=_parse_ek_suphe(data.get("ek_suphe"), ctx),
        beyan_dusumu=_parse_beyan(data.get("beyan_dusumu"), ctx),
        oran_notu=dict(data["oran_notu"]) if isinstance(data.get("oran_notu"), dict) else None,
        ticari_faiz=dict(data["ticari_faiz"]) if isinstance(data.get("ticari_faiz"), dict) else None,
        alt_dusumler=_parse_alt_dusumler(data.get("alt_dusumler"), ctx),
        j2_dusulmez=str(data.get("j2_dusulmez") or ""),
    )


def _parse_alt_dusumler(raw: Any, ctx: str) -> tuple[dict[str, Any], ...]:
    out = []
    for x in raw or []:
        if not isinstance(x, dict) or x.get("tur") not in ALT_DUSUMLER or not isinstance(x.get("value"), int) or isinstance(x["value"], bool) or x["value"] <= 0:
            raise DipnotError(f"{ctx}: alt_dusumler needs a known kind and a positive whole amount")
        out.append(dict(x))
    return tuple(out)


def _parse_beyan(raw: Any, ctx: str) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, dict) or raw.get("ekran") != "borc" or raw.get("birim") != "TL" or not raw.get("form_donem") \
            or not isinstance(raw.get("value"), int) or isinstance(raw["value"], bool) or raw["value"] <= 0:
        raise DipnotError(f"{ctx}: beyan_dusumu needs a positive whole TL amount, its form period and the debt screen")
    return dict(raw)


def _parse_ek_suphe(raw: Any, ctx: str) -> tuple[dict[str, Any], ...]:
    out = []
    for x in raw or []:
        if not isinstance(x, dict) or EK_KURALLAR.get(str(x.get("kural"))) != x.get("ekran") \
                or not isinstance(x.get("value"), int) or isinstance(x["value"], bool) or x["value"] <= 0:
            raise DipnotError(f"{ctx}: ek_suphe needs a known rule, its screen and a positive whole amount")
        out.append(dict(x))
    return tuple(out)


def _parse_note(key: str, n: Any, nctx: str, origin: str) -> Note:
    if not isinstance(n, dict):
        raise DipnotError(f"{nctx}: must be a mapping")
    rows_raw = n.get("rows")
    if not isinstance(rows_raw, list):
        raise DipnotError(f"{nctx}: rows must be a list")
    reconciles = n.get("reconciles", False)
    if not isinstance(reconciles, bool):
        raise DipnotError(f"{nctx}: reconciles must be a boolean")
    rows: list[NoteRow] = []
    for i, r in enumerate(rows_raw, 1):
        if not isinstance(r, dict) or not isinstance(r.get("label"), str) or not r["label"].strip():
            raise DipnotError(f"{nctx} row {i}: label required")
        foot = r.get("footnote")
        rate = r.get("rate")
        if rate is not None and not isinstance(rate, str):
            raise DipnotError(f"{nctx} row {i}: rate must be a string")
        # A note the extractor already refused (reconciles false) may carry a
        # row it could not read; that row is evidence of nothing and must not
        # invalidate the other notes of the same company. A reconciled note
        # still requires every amount.
        value = _amount(r.get("value"), f"{nctx} row {i}", optional=not reconciles)
        if value is None:
            continue
        instruction = r.get("talimat")
        if instruction is not None and (not isinstance(instruction, dict)
                                        or instruction.get("sinif") not in CATEGORIES):
            raise DipnotError(f"{nctx} row {i}: talimat must state the row's class")
        rows.append(NoteRow(
            label=" ".join(r["label"].split()),
            value=value,
            footnote=" ".join(str(foot).split()) if foot else "",
            rate=" ".join(rate.split()) if rate else "",
            talimat=dict(instruction) if instruction is not None else None,
            bilanco=r["bilanco"] if isinstance(r.get("bilanco"), int) and not isinstance(r["bilanco"], bool) else None,
        ))
    pages_raw = n.get("pages") or []
    if not isinstance(pages_raw, list) or any(isinstance(p, bool) or not isinstance(p, int) for p in pages_raw):
        raise DipnotError(f"{nctx}: pages must be a list of integers")
    warnings = n.get("warnings") or []
    if not isinstance(warnings, list):
        raise DipnotError(f"{nctx}: warnings must be a list")
    joint_raw = n.get("joint_captions") or []
    if not isinstance(joint_raw, list) or any(not isinstance(j, str) for j in joint_raw):
        raise DipnotError(f"{nctx}: joint_captions must be a list of strings")
    net_sunum = n.get("net_sunum")
    if net_sunum is not None and not isinstance(net_sunum, dict):
        raise DipnotError(f"{nctx}: net_sunum must be a mapping")
    return Note(
        key=key,
        caption=NOTE_KEY_TO_CAPTION.get(key),
        dipnot_ref=heading_ref(clean_note_ref(n.get("dipnot_ref")), str(n.get("heading") or "") if rows else ""),
        pages=tuple(pages_raw),
        heading=str(n.get("heading") or ""),
        statement_value=_amount(n.get("statement_value"), f"{nctx} statement_value", optional=True),
        total_row=_amount(n.get("total_row"), f"{nctx} total_row", optional=True),
        rows=tuple(rows),
        reconciles=reconciles,
        warnings=tuple(str(w) for w in warnings),
        origin=origin,
        joint_captions=tuple(joint_raw),
        net_sunum=dict(net_sunum) if net_sunum is not None else None,
        alt_satirlar=tuple((Decimal(a["tutar"]), "" if a.get("dipnot_yok") else clean_note_ref(a.get("dipnot_ref"))) for a in n.get("alt_satirlar") or []),
        olmayan_dipnot=join_note_refs(clean_note_ref(a.get("dipnot_ref")) for a in n.get("alt_satirlar") or [] if a.get("dipnot_yok")),
    )


def load_notes(path: Path) -> NotesDocument:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise DipnotError(f"notes {path}: invalid JSON: {exc}") from exc
    except OSError as exc:
        raise DipnotError(f"notes {path}: unreadable: {exc}") from exc
    return parse_notes(data, origin=str(path))


# --------------------------------------------------------------------------- #
# evidence (notes x lexicon x statement)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class RowEvidence:
    label: str
    value: Decimal
    category: str
    rule_id: str | None
    basis_clause: str | None
    note: str
    footnote: str = ""
    rate: str = ""
    talimat: dict[str, Any] | None = None      # the row was read by a written instruction
    bilanco: int | None = None                 # read on the statement's own page, not in the note
    dipnot: str = ""                           # the row's own note, where the caption's rows come from more than one
    neden: str = ""                            # why the row is undecided: a code of ``ACIK_NEDENLER`` or a sentence of its own
    alinti: str = ""                           # the Rehber's sentence, where the page has to quote it (a deposit held by law)
    # a loss allowance the note prints as a row of its own and ties to no row (KPEKS Not 4 p. 22; decision of 24.12.2026): it may stand
    # against any of them, so it goes off the lower end and not off the upper one, like ARCLK's deduction
    karsilik: bool = False
    altta_yer_yok: bool = False                # nothing proven in this caption is large enough to take it off: only the upper end changes

    @property
    def dagitilmayan(self) -> bool:
        return self.karsilik or bool((self.talimat or {}).get("dagitilmayan"))

    def to_contract(self) -> dict[str, Any]:
        out = self._contract()
        if self.talimat is not None:
            # printed only on such a row, so every other record's bytes stay as they are
            out["okuma"] = {"sayfa": self.talimat.get("sayfa"), "goz": self.talimat.get("sutun") == "goz",
                            **({"dagitilmayan": True} if self.talimat.get("dagitilmayan") else {})}
        for ad in ("bilanco", "dipnot", "neden", "karsilik"):          # each only on a row that has one
            if getattr(self, ad):
                out[ad] = getattr(self, ad)
        return out

    def _contract(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "value": float(self.value),
            # a deduction the note ties to no row goes off the proven sums, so the page counts it on that side (ARCLK Not 4)
            "category": "faiz" if self.dagitilmayan and not self.altta_yer_yok else self.category,
            "rule_id": self.rule_id,
            "basis_clause": self.basis_clause,
            "note": self.note,
            "footnote": self.footnote,
            "rate": self.rate or None,
        }


@dataclass(frozen=True)
class CaptionEvidence:
    caption: str
    dipnot_ref: str
    pages: tuple[int, ...]
    reconciles: bool
    usable: bool
    statement_value: Decimal          # amount the usable notes cover
    rows: tuple[RowEvidence, ...]
    proven_impure: Decimal
    proven_clean: Decimal
    warnings: tuple[str, ...]
    origin: str = ORIGIN_NOTE         # dipnot | bilanco: where the usable rows come from
    label: str = ""                   # Turkish display label of the evidence ("Dipnot 11")
    joint_captions: tuple[str, ...] = ()
    # the parser codes the usable notes cover (a note keyed by the engine caption
    # or an alias covers every code of that caption)
    codes: tuple[str, ...] = ()
    # one table over several captions, not split between them (an instructed note, GLYHO
    # Not 8, SASA Not 6): the engine captions its rows stand for together
    ortak: tuple[str, ...] = ()
    # the statement lines of the caption whose note this measurement does not use (:class:`KullanilmayanSatir`)
    kullanilmayan: tuple["KullanilmayanSatir", ...] = ()

    def covers(self, code: str) -> bool:
        """The usable notes decompose the statement row read under ``code``:
        its lease rows, if any, are then classified from the note itself and a
        balance-sheet lease sub-row of that row is not deducted again."""
        return self.usable and code in self.codes

    def to_contract(self) -> dict[str, Any]:
        return {
            # only on such a table, so every other record's bytes stay as they are
            **({"rows_cover": list(self.ortak)} if self.ortak else {}),
            **({"codes": list(self.codes)} if self.usable and len(_parser_codes(self.caption)) > 1 else {}),
            **({"kullanilmayan": [{"kod": u.kod, "tutar": float(u.tutar), "dipnot": u.dipnot or None,
                                    **({"olmayan_dipnot": u.olmayan} if u.olmayan else {})} for u in self.kullanilmayan]}
               if self.kullanilmayan else {}),
            "dipnot_ref": self.dipnot_ref,
            "pages": list(self.pages),
            "reconciles": self.reconciles,
            "usable": self.usable,
            "statement_value": float(self.statement_value),
            # permissible rows that net below zero prove nothing (``proven_clean`` is 0), so the page may not call them clean
            "rows": [{**x, "category": "belirsiz"} if x["category"] == "uygun" and x["value"] < 0 and eksi else x
                     for eksi in (_exact_sum((r.value for r in self.rows if r.category == "uygun"), self.caption) < 0,)
                     for x in (r.to_contract() for r in self.rows)],
            "proven_impure": float(self.proven_impure),
            "proven_clean": float(self.proven_clean),
            "warnings": list(self.warnings),
            "origin": self.origin,
            "label": self.label,
            "joint_captions": list(self.joint_captions),
        }


@dataclass(frozen=True)
class NetGross:
    """The gross income a net-only face line hides, read from its own note
    (AMB-12; :func:`net_presentation_gross`). Amounts in the statement's unit."""

    caption: str                   # engine caption (finansman_gelirleri | yatirim_faaliyet_gelirleri)
    face_caption: str              # the face line as printed
    face_page: int | None
    face_value: Decimal            # the net amount printed on the face
    gross: Decimal                 # the note's income rows
    other: Decimal                 # the note's expense and loss rows (<= 0), set apart
    label: str                     # «Dipnot 22»
    pages: tuple[int, ...]
    presentation: str = "net_line"  # net_line | expense_line


@dataclass(frozen=True)
class ScreenEvidence:
    kind: str
    captions: dict[str, CaptionEvidence]
    warnings: tuple[str, ...] = ()
    source: dict[str, Any] = field(default_factory=dict)
    # gelir only: the gross income read behind net-only face lines (AMB-12)
    net_gross: tuple[NetGross, ...] = ()

    @property
    def usable_captions(self) -> list[CaptionEvidence]:
        return [c for c in self.captions.values() if c.usable]

    @property
    def proven_impure(self) -> Decimal:
        return _exact_sum((c.proven_impure for c in self.usable_captions), f"{self.kind} dipnot")

    @property
    def proven_clean(self) -> Decimal:
        return _exact_sum((c.proven_clean for c in self.usable_captions), f"{self.kind} dipnot")

    @property
    def has_usable(self) -> bool:
        return bool(self.usable_captions)

    def clean_items(self) -> tuple[AdjustmentItem, ...]:
        """The ``uygun`` rows (a negative row nets its caption, see
        :func:`_caption_evidence`) of the captions that prove a deduction, as
        partial-adjustment items (basis dipnot); they add up to ``proven_clean``."""
        return tuple(
            AdjustmentItem(
                label=r.label, value=r.value,
                note=f"{c.label}: {r.rule_id}, Rehber {r.basis_clause}",
            )
            for c in self.usable_captions if c.proven_clean > 0 for r in c.rows
            if r.category == "uygun" and r.value != 0
        ) + tuple(
            AdjustmentItem(label=r.label, value=r.value, note=f"{c.label}: dipnotun satırlara dağıtmadığı indirim")
            for c in self.usable_captions if c.proven_clean > 0 for r in c.rows if r.dagitilmayan
        )

    def to_contract(self, undecided: Decimal, unit: str | None) -> dict[str, Any]:
        return {
            "unit": unit,
            "source": dict(self.source),
            "captions": {cap: ev.to_contract() for cap, ev in self.captions.items()},
            "proven_impure_total": float(self.proven_impure),
            "proven_clean_total": float(self.proven_clean),
            "undecided_total": float(undecided),
            "warnings": list(self.warnings),
        }


def empty_dipnot_block(undecided: Decimal, unit: str | None, reason: str) -> dict[str, Any]:
    """The ratio block's ``dipnot`` field when no usable note evidence exists."""
    return {
        "unit": unit,
        "source": {},
        "captions": {},
        "proven_impure_total": 0.0,
        "proven_clean_total": 0.0,
        "undecided_total": float(undecided),
        "warnings": [reason],
    }


@dataclass(frozen=True)
class DipnotEvidence:
    ticker: str
    period_end: str
    source_sha256: str
    extractor_version: str
    path: str
    screens: dict[str, ScreenEvidence]
    usable: bool
    warnings: tuple[str, ...] = ()
    # caption -> the gross income of a net-only face line, read from its note
    net_gross: dict[str, NetGross] = field(default_factory=dict)
    ek_suphe: tuple[dict[str, Any], ...] = ()
    beyan_dusumu: dict[str, Any] | None = None
    oran_notu: dict[str, Any] | None = None
    ticari_faiz: dict[str, Any] | None = None
    alt_dusumler: tuple[dict[str, Any], ...] = ()
    j2_dusulmez: str = ""                      # why the declared participation loans are not among the priced loans

    def for_screen(self, kind: str) -> ScreenEvidence | None:
        if not self.usable:
            return None
        return self.screens.get(kind)

    def statement(self, stmt: ParsedStatement) -> ParsedStatement:
        """The statement the screens measure: ``stmt`` with the gross income of
        its net-only lines (AMB-12) when this evidence is usable and read them,
        and with what a reading instruction adds to a bound (these stand on
        their own page, whether a note of the captions is usable or not)."""
        if self.beyan_dusumu and stmt.unit != "TL":
            raise DipnotError(f"{self.ticker}: beyan_dusumu is in TL, the statement in {stmt.unit}")
        if self.ek_suphe or self.beyan_dusumu or self.oran_notu or self.ticari_faiz or self.alt_dusumler:
            stmt = dataclasses.replace(stmt, ek_suphe=self.ek_suphe, beyan_dusumu=self.beyan_dusumu, oran_notu=self.oran_notu,
                                       ticari_faiz=self.ticari_faiz, alt_dusumler=self.alt_dusumler)
        if stmt.beyan_j2 and (self.j2_dusulmez or self.beyan_dusumu or any(x.get("j2_yerine") for x in self.alt_dusumler)):
            stmt = dataclasses.replace(stmt, beyan_j2=None)       # the note or an instruction says more about these loans than row J-2
        if self.usable and self.net_gross:
            stmt = with_net_income_gross(stmt, {cap: g.gross for cap, g in self.net_gross.items()})
        return stmt


def effective_statement(stmt: ParsedStatement, dipnot: "DipnotEvidence | None") -> ParsedStatement:
    """The statement the screens measure (see :meth:`DipnotEvidence.statement`)."""
    return stmt if dipnot is None else dipnot.statement(stmt)


# gelir_kalemleri sürüm 6 (23.12.2026): among a bank's receivables from finance-sector
# activities «kredi kartı alacakları» are the loans it gives its card holders, not a
# merchant's claim on the bank (KCHOL 30.09.2026 Not 9 p41)
BANKA_ALACAK_KALEMI = "finans_sektoru_alacaklar"


YASAL_KURAL = "yasal_zorunlu_tutar"          # Standart 3.1.1, last sentence; Rehber 5.2, last sentence
_BANKA_SATIRI = re.compile(r"\bbanka|mevduat")


def _row_evidence(row: NoteRow, kind: str, lexicon: Lexicon, caption: str | None = None,
                  kardes: tuple[NoteRow, ...] = ()) -> RowEvidence:
    cls = lexicon.classify(row.label, row.footnote, kind)
    if cls.category == "belirsiz" and cls.rule_id in (None, "diger", "depozito_teminat"):
        cls = lexicon.whole_row_footnote(row.label, row.footnote, row.value, kind) or cls
    category, rule_id, clause, note = cls.category, cls.rule_id, cls.basis_clause, cls.note
    if kind == "varlik" and category == "belirsiz" and normalise_label(row.label) == "nakit" and \
            any(r is not row and _BANKA_SATIRI.search(normalise_label(r.label)) for r in kardes):
        # «Nakit» beside a row for the banks is the cash in hand (SAFKR, SUNTK, YKSLN 30.09.2026); alone it may hold deposits
        kasa = lexicon.classify("kasa", "", kind)
        category, rule_id, clause = kasa.category, kasa.rule_id, kasa.basis_clause
        note = f"{kasa.note}; bankadaki para kendi satırında, «Nakit» satırı kasadaki paradır"
    if caption == BANKA_ALACAK_KALEMI and rule_id == "kredi_karti_alacak":
        category, clause = "belirsiz", None
        note = ("kredi_karti_alacak: finans sektörü faaliyetinden kredi kartı alacağı, müşteriye açılan kredidir; "
                "belirsiz sayıldı")
    if kind == "borc" and row.rate and category == "belirsiz" and rate_rule_enabled():
        # A debt the note prices with an interest rate carries interest (Rehber
        # 6.1). The rate settles only what the label left undecided: a lease or
        # a participation-bank loan the lexicon already proved permissible stays
        # so, and a label that itself claims a profit share or a participation
        # instrument is not decided by the rate alone.
        basis = lexicon.rate_basis()
        label_norm = normalise_label(row.label)
        if basis is not None and not any(tok in label_norm for tok in _RATE_INCONCLUSIVE):
            category, rule_id, clause = "faiz", RATE_RULE_ID, basis.clause
            page = (row.talimat or {}).get("oran_sayfa")
            note = (f"{RATE_RULE_ID}: {CATEGORY_LABEL_TR['faiz']} (Rehber {basis.clause}); "
                    f"dipnot borcu faiz oranıyla fiyatlıyor ({row.rate}{f', sayfa {page}' if page else ''})")
        elif basis is not None:
            note += f"; dipnottaki faiz oranı ({row.rate}) etiketin kâr payı veya katılım ifadesiyle çelişiyor, karar verilmedi"
    if row.talimat is not None and row.talimat["sinif"] != category:
        category, rule_id, clause, note = _instructed_class(row, kind, lexicon, category)
    return RowEvidence(
        label=row.label, value=row.value, category=category, rule_id=rule_id,
        basis_clause=clause, note=note, footnote=row.footnote, rate=row.rate, talimat=row.talimat,
        bilanco=row.bilanco, neden=acik_neden(row, kind, category, clause, note),
        karsilik=kind == "varlik" and category == "belirsiz" and row.value < 0 and _ZARAR_KARSILIGI.search(normalise_label(row.label)) is not None,
        alinti=next((r.basis_for(kind).quote for r in lexicon.rules if r.id == rule_id == YASAL_KURAL), "") if kind == "varlik" else "",
    )


# Why a row is undecided, for a reader who knows neither the word list nor the program (web/lib/payKalemleri.ts holds the
# words in three languages). Until 24.12.2026 every page said «sözlükte karşılığı yok» or «satır iki ayrı kalemi
# adlandırıyor», the second also beside rows that name one item («Reeskont faiz gelirleri», about 50 rows).
ACIK_NEDENLER = ("kural_yok", "reeskont", "fon_banka", "iki_kalem", "iki_sinif", "borc_adi", "alt_sinir_disi", "bloke", "yuvarlama", "pay",
                 "fon", "nakit", "celiski", "karsilik")
_PAY_ADI = re.compile(r"\ba\.?\s?[şo]\.|\bholding\b|\bhisse|\bpaylar[ıi]?\b|\bltd\b|\bgmbh\b|\bllc\b|\bs\.?a\.?r\.?l\b|\binc\b")
_FON_ADI = re.compile(r"\bfon|\bgsyf\b|\bgyf\b|serbest fon")


def acik_neden(row: NoteRow, kind: str, category: str, clause: str | None, note: str) -> str:
    if (row.talimat or {}).get("karar") and (category == "belirsiz" or (row.talimat or {}).get("dagitilmayan")):
        return str((row.talimat or {})["karar"])
    if category != "belirsiz":
        return "celiski" if (row.talimat or {}).get("celiski") else ""
    lab = normalise_label(row.label)
    if "yuvarlama fark" in lab:
        return "yuvarlama"
    if kind == "varlik" and row.value < 0 and _ZARAR_KARSILIGI.search(lab):
        return "karsilik"
    if "reeskont" in lab:
        return "reeskont"
    if JOINED_ITEMS_NOTE_TR in note:
        return "iki_kalem"
    if "birden fazla sınıfla" in note:
        if "konvansiyonel_banka" in note and (_FON_ADI.search(lab) or "portföy" in lab):
            return "fon_banka"
        if "bloke" in lab:
            return "bloke"
        if kind == "borc":
            return "alt_sinir_disi"                 # the loans' accrued interest (TTKOM p24), a note issued to the group (TKNSA)
        return "iki_kalem" if re.search(r"\sve\s|\s/\s|/", lab) else "iki_sinif"
    if clause:
        return ""                                   # the Rehber clause itself is the reason
    if kind == "borc":
        return "borc_adi"
    if _FON_ADI.search(lab):
        return "fon"
    if kind == "varlik":
        return "nakit" if lab == "nakit" else "pay" if _PAY_ADI.search(lab) else "kural_yok"
    return "kural_yok"


def _instructed_class(row: NoteRow, kind: str, lexicon: Lexicon, own: str) -> tuple[str, str | None, str | None, str]:
    """The class a written instruction gives a row the lexicon reads otherwise
    (ir/talimat.py). The instruction must carry the adjudicator's decision and a
    rule of the ruleset whose class it is, or the document is refused: a class is
    never changed by the instruction alone."""
    t = row.talimat or {}
    wanted, rule_id, karar = t["sinif"], t.get("kural"), t.get("karar")
    where = f"okuma talimatı «{row.label}» ({kind})"
    if not karar:
        raise DipnotError(f"{where}: sözlük satırı {own!r} sayıyor, talimat {wanted!r} diyor ve hakem kararı adı yok")
    if wanted == "belirsiz":
        return "belirsiz", rule_id, None, f"hakem kararı: {karar}; belirsiz sayıldı"
    if rule_id == RATE_RULE_ID and kind == "borc" and wanted == "faiz":
        basis = lexicon.rate_basis() if rate_rule_enabled() else None
    else:
        rule = next((r for r in lexicon.rules if r.id == rule_id and kind in r.screens), None)
        if rule is None or (rule.category != wanted and not (wanted == "uygun" and rule.unless)):
            raise DipnotError(f"{where}: kural {rule_id!r} bu ekranda {wanted!r} sınıfı vermiyor")
        basis = rule.basis_for(kind)
    if basis is None:
        raise DipnotError(f"{where}: kural {rule_id!r} için Rehber dayanağı yok")
    return wanted, rule_id, basis.clause, (f"{rule_id}: {CATEGORY_LABEL_TR[wanted]} (Rehber {basis.clause}); "
                                           f"hakem kararı: {karar}")


def is_total_label(label: Any) -> bool:
    """A total line: «Toplam», «Genel toplam» … or a label that opens with
    «Toplam» (KLSER 30.06.2026 Dipnot 11: «Toplam uzun vadeli borçlanmaların
    kısa vadeli kısımları», read as the only row of the note; fix round
    17.10.2026). A note of several «Toplam …» rows can still decompose its
    caption (one subtotal per instrument), so the prefix decides a note of one
    row only."""
    text = normalise_label(label)
    return text in TOTAL_ROW_LABELS or text.startswith(("toplam ", "genel toplam "))


@dataclass(frozen=True)
class KullanilmayanSatir:
    """A statement line whose note this measurement does not use: its amount, the notes the
    statement cites for it (empty: none) and the part of it no note is cited for."""

    kod: str                      # the parser's line code
    tutar: Decimal
    dipnot: str = ""
    dipnotsuz: Decimal = Decimal(0)
    olmayan: str = ""             # the statement cites this note, the document has none of that number


def _kullanilmayan(n: Note) -> KullanilmayanSatir | None:
    """None when the line is empty this period: nothing of it is missing from the ratio."""
    if not n.statement_value or n.statement_value < 0:
        return None
    lines = [(v, r) for v, r in n.alt_satirlar if v]
    refs = join_note_refs(r for _v, r in lines)
    bare = _exact_sum((v for v, r in lines if not r), n.key) if refs else Decimal(0)
    # a number found by searching the headings is no reference of the line's own («Dipnot 2.08.08», the accounting
    # policies, ALBTN; «Dipnot 50», which was the amount 50, TABGD)
    if not refs and not any(str(w).startswith("ref_missing") for w in n.warnings):
        refs = n.dipnot_ref
    return KullanilmayanSatir(n.key, n.statement_value, refs, bare, "" if refs else n.olmayan_dipnot)


def note_not_used_tr(u: KullanilmayanSatir, unit: str | None, kiralama: Decimal = Decimal(0),
                     baska_satirda: frozenset[str] = frozenset(), tam: bool = True) -> str:
    """What the page says of a line whose note is not used: its amount, whether the
    statement names a note for it (or for a part of it), and that it counts whole in
    the upper bound. ``kiralama``: the lease the balance sheet deduction took off this
    line; that part is not in the ratio, and the sentence said it was (TRALT, TRMET,
    PENTA 30.09.2026). ``baska_satirda``: notes the same ratio does use, for another line.
    ``tam``: the read is proven complete (engine/okuma.py); a pending one names no bound."""
    nerede = "üst sınırda" if tam else "payda"
    head = f"{line_tr(u.kod)} ({format_amount_tr(u.tutar, unit)}): "
    if kiralama >= u.tutar:
        return head + "tamamı kiralama borcudur ve düşüldü."
    if u.dipnot:
        yer = "bu satır için" if set(u.dipnot.split(", ")) <= baska_satirda else "bu hesapta"
        why = f"Dipnot {note_refs_tr(u.dipnot)} {yer} kullanılmadı"
        if u.dipnotsuz:
            why += f", {format_amount_tr(u.dipnotsuz, unit)} tutarındaki bölümün dipnot numarası yok"
    elif u.olmayan:
        why = f"bilançonun gösterdiği Dipnot {note_refs_tr(u.olmayan)} raporda yok"
    else:
        why = "bu satırın dipnot numarası yok"
    if kiralama > 0:
        return head + (f"{why}; {format_amount_tr(kiralama, unit)} kiralama borcu düşüldü, kalan "
                       f"{format_amount_tr(u.tutar - kiralama, unit)} {nerede} sayıldı.")
    return head + f"{why}; tutarın tamamı {nerede} sayıldı."


def _usable_notes(notes: list[Note]) -> tuple[list[Note], list[Note]]:
    """(the notes of one caption that pass the gate, the others)."""
    usable: list[Note] = []
    refused: list[Note] = []
    for n in notes:
        # a note whose only rows are total lines decomposes nothing: «Toplam» is no item of the page
        only_total = bool(n.rows) and (all(normalise_label(r.label) in TOTAL_ROW_LABELS for r in n.rows)
                                       or (len(n.rows) == 1 and is_total_label(n.rows[0].label)))
        ok = n.reconciles and n.statement_value is not None and not only_total \
            and _exact_sum((r.value for r in n.rows), n.key) == n.statement_value
        (usable if ok else refused).append(n)
    return usable, refused


def _instructed_joint(notes: list[Note], kind: str) -> tuple[str, ...]:
    """The engine captions one instructed note covers together; empty when no
    note of the caption does (the notes reader splits its joint tables itself)."""
    for n in notes:
        if n.reconciles and len(n.joint_captions) > 1 and n.rows and all(r.talimat is not None for r in n.rows):
            caps = tuple(dict.fromkeys(NOTE_KEY_TO_CAPTION.get(c, c) for c in n.joint_captions))
            if any(_CAPTION_SCREEN.get(c) != kind for c in caps):
                raise DipnotError(f"okuma talimatı {n.key}: kalemler tek bir ekrana ait değil")
            if len(caps) > 1:
                return caps
    return ()


def _caption_evidence(
    caption: str, kind: str, notes: list[Note], stmt: ParsedStatement, lexicon: Lexicon,
) -> CaptionEvidence:
    caption_value = stmt.caption(caption)
    # one note table of a written instruction over several captions
    # of the screen («Finansal borçlar» by currency): it is set against their sum
    joint_caps = _instructed_joint(notes, kind)
    if joint_caps:
        caption_value = _exact_sum((stmt.caption(c) for c in joint_caps), caption)
    name = caption_tr(caption)
    warnings: list[str] = []
    real = [n for n in notes if n.origin != ORIGIN_FACE]
    face = [n for n in notes if n.origin == ORIGIN_FACE]
    usable_notes, refused = _usable_notes(real)
    origin = ORIGIN_NOTE
    if not usable_notes and face:
        # the statement page's own sub-rows: a fallback, never a second source
        face_usable, _ = _usable_notes(face)
        if face_usable:
            usable_notes, origin = face_usable, ORIGIN_FACE
            # the caption is decomposed after all, by its own sub-lines
            refused = [n for n in refused if n.key not in {f.key for f in face_usable}]
            pages_tr = ", ".join(str(p) for p in sorted({p for n in face_usable for p in n.pages}))
            warnings.append(f"{name}: dipnot yerine bilanço alt satırları kullanıldı (sayfa {pages_tr}).")
    shown = [n for n in usable_notes if n.rows] or usable_notes or real or face        # an empty half's note names no row
    refs = join_note_refs(n.dipnot_ref for n in shown)
    pages = tuple(sorted({p for n in shown for p in n.pages}))
    label = note_label_tr(shown[0].origin if shown else ORIGIN_NOTE, refs, pages)
    covered = _exact_sum((n.statement_value for n in usable_notes), caption)  # type: ignore[misc]
    # A caption read from one parser code must be covered whole. A caption the
    # engine sums from several codes (KV and UV halves, or borrowing rows
    # without a heading: LKMNH «Banka kredileri» + «İhraç Edilmiş Borçlanma
    # Araçları») may be covered in part: each note covers its own row.
    single_code = (len(_IR_PARSER_MAP.get(caption, (caption,))) == 1
                   and not any(n.key in COMPONENT_NOTE_KEYS for n in notes))
    if usable_notes and covered > caption_value:
        refused, usable_notes = [*usable_notes, *refused], []
    elif usable_notes and single_code and covered != caption_value:
        refused, usable_notes = [*usable_notes, *refused], []
    rows = tuple(dataclasses.replace(e, dipnot=(r.talimat or {}).get("dipnot") or (n.dipnot_ref if n.dipnot_ref != refs else ""))
                 for n in usable_notes for r in n.rows for e in (_row_evidence(r, kind, lexicon, caption, tuple(n.rows)),))
    # on an instructed note a negative faiz row («Peşin ödenmiş
    # faiz (268.343)» under the loans it was paid on, AKSA 30.09.2026 Dipnot 4
    # p19) is netted against the rows above it, as the adjudicator read it; it
    # only lowers the proven bound
    instructed = bool(rows) and all(r.talimat is not None for r in rows)
    impure = max(_exact_sum((r.value for r in rows if r.category == "faiz" and (instructed or r.value > 0)), caption),
                 Decimal(0))
    # A negative «uygun» row is the contra of a permissible row of the same
    # caption («Ertelenmiş finansal kiralama borçları (-)»): it is netted, so the
    # proven-clean amount never exceeds what the statement counts (USAK
    # 30.06.2026 Dipnot 4: lease 33.668.663 less 1.695.316 = the balance-sheet
    # lease row 31.973.347; fix round 17.10.2026). Netting only lowers the
    # deduction; a caption whose permissible rows net below 0 proves nothing.
    clean = max(_exact_sum((r.value for r in rows if r.category == "uygun"), caption), Decimal(0))
    # a deduction the note does not assign to its rows (ARCLK 30.09.2026
    # Not 4 p22 «Satış amaçlı elde tutulan varlıklara transfer (6.890.512)») may stand
    # against any of them: both proven sums go down by it, so each bound still holds
    acik_indirim = -_exact_sum((r.value for r in rows if r.dagitilmayan), caption)
    if impure < acik_indirim:
        rows = tuple(dataclasses.replace(r, altta_yer_yok=True) if r.karsilik else r for r in rows)
    clean, impure = max(clean - acik_indirim, Decimal(0)), max(impure - acik_indirim, Decimal(0))
    usable = bool(usable_notes)
    # a loss allowance the note prints as a row of its own (ULKER
    # 30.09.2026 Not 4 p16 «Değer düşüklüğü karşılığı (32.063)») makes the proven
    # rows exceed the net caption by exactly that much; on an instructed note,
    # whose every row is verified, it is no contradiction (the screen's own
    # bounds still hold, engine/screens.py)
    allowance = -_exact_sum((r.value for r in rows if r.category == "belirsiz" and r.value < 0 and not r.dagitilmayan), caption) if instructed else Decimal(0)
    if usable and (clean > caption_value + allowance or impure > caption_value + allowance - clean):
        refused = [*usable_notes, *refused]
        usable, rows, impure, clean = False, (), Decimal(0), Decimal(0)
    kullanilmayan = tuple(dataclasses.replace(u, tutar=caption_value) if single_code and not joint_caps else u       # the statement's own amount
                          for n in refused for u in (_kullanilmayan(n),) if u is not None)
    warnings += [note_not_used_tr(u, stmt.unit) for u in kullanilmayan]
    joint = tuple(dict.fromkeys(j for n in usable_notes for j in n.joint_captions))
    codes: list[str] = []
    for n in usable_notes if usable else ():
        if joint_caps:
            codes.extend(n.joint_captions)
        elif n.key in _IR_PARSER_MAP or n.key in _CAPTION_ALIASES:
            # a note keyed by the engine caption (or an alias) covers the whole caption
            engine_key = _CAPTION_ALIASES.get(n.key, n.key)
            codes.extend(_IR_PARSER_MAP.get(engine_key, ()) + _IR_PARSER_COMPONENTS.get(engine_key, ()))
        else:
            codes.append(n.key)
    return CaptionEvidence(
        caption=caption, dipnot_ref=refs, pages=pages,
        reconciles=all(n.reconciles for n in (real or face)), usable=usable,
        statement_value=covered if usable else Decimal(0), rows=rows,
        proven_impure=impure if usable else Decimal(0),
        proven_clean=clean if usable else Decimal(0),
        warnings=tuple(warnings),
        origin=origin if usable else ORIGIN_NOTE,
        label=label,
        joint_captions=joint,
        codes=tuple(dict.fromkeys(codes)),
        ortak=joint_caps if usable else (),
        kullanilmayan=kullanilmayan,
    )


def separate_line_evidence(evidence: CaptionEvidence) -> CaptionEvidence | None:
    """A separate face line that is not a lease caption («Diğer Finansal
    Yükümlülükler»: added whole to 6I as a precaution, method version 3) read
    against its own note, which ties to it exactly (notes reader 0.2.4.9). The
    note is evidence like any caption's note (AMB-14, AMB-18; the readers'
    template: separate-line leases and the other uygun rows go to 6J, the rows
    proven faiz to the lower bound): GMTAS 30.09.2026 Not 5 p25 «Kira
    yükümlülükleri (Kısa vade) 17.002.543» is deducted; EKGYO 30.06.2026 Not 5
    p23 «Faktoring işlemlerinden borçlar (*) 8.753.252» and RALYH Not 9 p30
    «Faktoring Borçları 293.400.000» enter the lower bound (red team class U14,
    review list of 4.11.2026, CONFIRMED by second blind readings). A row
    decides only by the lexicon: «Kullanım hakkı yükümlülüğü (*)» (GOLDA Not 47
    p54) proves nothing until the lexicon says so (L1). A note that decides
    nothing is left out of the evidence, exactly as when no note was read: the
    whole line stays in 6I and no sentence changes. None in that case."""
    if not evidence.usable or (evidence.proven_clean <= 0 and evidence.proven_impure <= 0):
        return None
    return evidence
NET_LINE_CAPTIONS = ("finansman_gelirleri", "yatirim_faaliyet_gelirleri")


def _whole(x: Any) -> Decimal | None:
    if isinstance(x, bool) or not isinstance(x, int):
        return None
    return Decimal(x)


def net_presentation_gross(stmt: ParsedStatement, doc: NotesDocument, warnings: list[str]) -> dict[str, NetGross]:
    """The gross income behind the statement's net-only lines (AMB-12).

    AMB-12 (rulesets/AMBIGUITIES.md): «Bazı şirketler finansman gelir ve
    giderini gelir tablosunda tek bir net satırda sunar; brüt faiz geliri yalnız
    dipnotta görünür … Ayrıştırıcının dipnottaki faiz gelirini okuması sonraki
    sürümün konusudur.» A note the reader wrote with a ``net_sunum`` block (ir/notes.py
    ``net_presentation_note``) is counted only when the whole chain holds: the
    statement names that very line (caption, page, printed net amount, note
    reference) in ``net_income_lines`` and prints no gross caption of its kind;
    the note's rows are whole and positive and add up to its amount; the rows it
    set apart are negative; income plus the rows set apart equals the printed net
    amount exactly. Anything else is refused with a Turkish warning, and the line
    stays as the reader left it (Policy A: nothing counted)."""
    out: dict[str, NetGross] = {}
    for note in doc.notes.values():
        ns = note.net_sunum
        if ns is None or note.origin != ORIGIN_NOTE:
            continue
        cap = note.caption
        name = caption_tr(cap) if cap else note.key

        def refuse(reason: str) -> None:
            warnings.append(f"{note.label} ({name}): net sunulan satırın brüt gelir satırları "
                            f"kullanılmadı; {reason}.")

        if cap not in NET_LINE_CAPTIONS:
            refuse("gelir tablosu kalemi değil")
            continue
        if cap in out:
            refuse("aynı kalem için ikinci bir dipnot okundu")
            continue
        face, gross, other = _whole(ns.get("face_value")), _whole(ns.get("gross_income")), \
            _whole(ns.get("other_rows_sum"))
        others = ns.get("other_rows")
        if face is None or gross is None or other is None or not isinstance(others, list):
            refuse("dipnot kaydı eksik")
            continue
        lines = [line for line in stmt.net_income_lines
                 if line.get("caption") == cap and line.get("page") == ns.get("face_page")
                 and line.get("value") == ns.get("face_value")
                 and normalise_label(line.get("caption_text")) == normalise_label(ns.get("face_caption"))
                 and str(line.get("dipnot_ref") or "") == str(ns.get("face_dipnot_ref") or "")]
        if len(lines) != 1:
            refuse("tablodaki net satırla eşleşmiyor")
            continue
        if stmt.caption(cap) != 0:
            refuse("tablo bu kalemi ayrıca yazıyor")
            continue
        values = [r.value for r in note.rows]
        other_values = [_whole(o.get("value")) if isinstance(o, dict) else None for o in others]
        if not note.reconciles or note.statement_value != gross or gross <= 0 or not values \
                or any(v <= 0 or v != v.to_integral_value() for v in values) \
                or _exact_sum(values, name) != gross:
            refuse("gelir satırları dipnot tutarına eşit değil")
            continue
        if any(v is None or v >= 0 for v in other_values) or _exact_sum(other_values, name) != other:  # type: ignore[arg-type]
            refuse("ayrılan gider satırları tutarsız")
            continue
        if gross + other != face:
            refuse("gelir ve gider satırları tablodaki net tutara eşit değil")
            continue
        out[cap] = NetGross(
            caption=cap, face_caption=str(ns.get("face_caption") or ""),
            face_page=ns.get("face_page") if isinstance(ns.get("face_page"), int) else None,
            face_value=face, gross=gross, other=other, label=note.label, pages=note.pages,
            presentation=str(ns.get("presentation") or "net_line"),
        )
    return out


def build_evidence(stmt: ParsedStatement, doc: NotesDocument, lexicon: Lexicon) -> DipnotEvidence:
    """Cross the notes document with the statement and the lexicon.

    A ticker mismatch raises (the file is simply not this company's). A period or
    source-document mismatch keeps the object but marks it unusable: the notes
    describe another statement, so no screen may consume them.
    """
    if doc.ticker != stmt.ticker.upper():
        raise DipnotError(f"notes {doc.path}: ticker {doc.ticker} != statement {stmt.ticker}")
    warnings: list[str] = []
    usable = True
    if doc.period_end != stmt.period_end:
        usable = False
        warnings.append(
            f"Dipnot dosyası {doc.period_end} dönemine ait, tablo {stmt.period_end}; "
            "kanıt kullanılmadı."
        )
    doc_sha = str(doc.source.get("sha256") or "").lower()
    stmt_sha = str((stmt.sources[0] if stmt.sources else {}).get("sha256") or "").lower()
    if doc_sha and stmt_sha and doc_sha != stmt_sha:
        usable = False
        warnings.append("Dipnot dosyası başka bir belgeden çıkarılmış (SHA-256 farklı); kanıt kullanılmadı.")
    source = {"sha256": doc_sha or None, "extractor_version": doc.extractor_version,
              "file": str(doc.source.get("file") or "")}
    joined_off = bekletme.held_screens(stmt.ticker, stmt_sha or None, "iki_kalem")
    if joined_off:
        lexicon = dataclasses.replace(lexicon, joined_rule_off=joined_off)
    # a release hold (engine/bekletme.py, «kademe_okuma»; release 1f, decision 57):
    # the heading / sub-line reading keeps its published behaviour (off) on the
    # named screen of this one document
    levels_off = bekletme.held_screens(stmt.ticker, stmt_sha or None, "kademe_okuma")
    if levels_off:
        lexicon = dataclasses.replace(lexicon, across_levels_off=levels_off)
    # a release hold (engine/bekletme.py, «kiralama_aciklama»; release 1f, decision 58):
    # the lease rule keeps its sürüm 4 reading on the named screen of this document
    lease_off = bekletme.held_screens(stmt.ticker, stmt_sha or None, "kiralama_aciklama")
    if lease_off:
        lexicon = dataclasses.replace(lexicon, lease_v5_off=lease_off)
    # a release hold (engine/bekletme.py, «dipnot_ekran»): the screen keeps the
    # figure published from the statement alone; the notes feed the other screens
    notes_off = bekletme.held_screens(stmt.ticker, stmt_sha or None, "dipnot_ekran")
    # AMB-12: the gross income behind a net-only face line, from the line's own
    # note; the screens measure the statement with it (DipnotEvidence.statement)
    net_gross = (net_presentation_gross(stmt, doc, warnings)
                 if usable and "gelir" not in notes_off else {})
    measured = with_net_income_gross(stmt, {cap: g.gross for cap, g in net_gross.items()})
    by_caption: dict[str, list[Note]] = {}
    for note in doc.notes.values():
        if note.caption is None or note.caption not in _CAPTION_SCREEN:
            warnings.append(f"{note.label} ({caption_tr(note.key)}): ekran kalemi değil; dikkate alınmadı.")
            continue
        if note.net_sunum is not None and note.caption not in net_gross:
            continue                      # refused above, with its reason
        by_caption.setdefault(note.caption, []).append(note)
    screens: dict[str, ScreenEvidence] = {}
    for kind in SCREEN_KINDS:
        if kind in notes_off:
            continue
        caps = {
            cap: _caption_evidence(cap, kind, notes, measured, lexicon)
            for cap, notes in sorted(by_caption.items()) if _CAPTION_SCREEN[cap] == kind
        }
        # a separate line's note is used only when it decides a row
        for cap in OTHER_EXTRA_LIABILITY_CAPTIONS:
            if cap in caps and separate_line_evidence(caps[cap]) is None:
                del caps[cap]
        if caps:
            screens[kind] = ScreenEvidence(
                kind=kind, captions=caps,
                warnings=tuple(w for c in caps.values() for w in c.warnings),
                source=source,
                net_gross=tuple(net_gross.values()) if kind == "gelir" else (),
            )
    return DipnotEvidence(
        ticker=doc.ticker, period_end=doc.period_end, source_sha256=doc_sha,
        extractor_version=doc.extractor_version, path=doc.path, screens=screens,
        usable=usable, warnings=tuple(warnings), net_gross=net_gross, ek_suphe=doc.ek_suphe,
        beyan_dusumu=doc.beyan_dusumu,
        oran_notu=doc.oran_notu, ticari_faiz=doc.ticari_faiz, alt_dusumler=doc.alt_dusumler, j2_dusulmez=doc.j2_dusulmez,
    )


def notes_path_for(notes_dir: Path, ticker: str) -> Path:
    return Path(notes_dir) / f"{ticker.upper()}.json"


def load_evidence(stmt: ParsedStatement, notes_dir: Path | None, lexicon: Lexicon) -> DipnotEvidence | None:
    """``None`` when no notes file exists for the statement's ticker."""
    if notes_dir is None:
        return None
    path = notes_path_for(notes_dir, stmt.ticker)
    if not path.is_file():
        return None
    doc = load_notes(path)
    if doc.talimat.get("durum") == "reddedildi":
        # a refused reading instruction refuses the document (ir/talimat.py): its
        # notes are not measured as if no instruction existed
        raise DipnotError(f"notes {path}: okuma talimatı reddedildi: {doc.talimat.get('neden')}")
    return build_evidence(stmt, doc, lexicon)
