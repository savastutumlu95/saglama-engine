"""The engine in plain English: measure one company, read the answer.

The modules under ``engine/`` keep the Turkish terms of the rule texts they carry out
(``docs/glossary.md`` explains them). This module gives them English names and nothing else:
no figure is computed here.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from .engine.beyan_siniri import beyanli, faaliyet_geliri_baglar
from .engine.dipnot import DipnotEvidence, build_evidence, load_lexicon, load_notes
from .engine.errors import StatementError
from .engine.okuma import okuma_durumu
from .engine.rulesets import Ruleset, load_all
from .engine.screens import OlcumResult, ScreenResult, compute_olcum
from .engine.statements import _IR_PARSER_COMPONENTS, _IR_PARSER_MAP, TR_CAPTIONS, ParsedStatement, load_statement
from .engine.tablo_kalemleri import tablo_kalemleri

PACKAGE = Path(__file__).resolve().parent
_REPOSITORY = PACKAGE.parents[1]

# our name for each of the three ratios -> the name the rule texts use
RATIOS = {"debt": "borc", "assets": "varlik", "income": "gelir"}
VERDICTS = {
    "uygun": "within the limits",
    "yakin": "near a limit",
    "beyana_bagli": "depends on the company's declaration",
    "degil": "above a limit",
}


def data_dir(name: str) -> Path:
    """``rulesets`` or ``companies``: beside the source in a clone, inside the package once installed."""
    packaged = PACKAGE / name
    return packaged if packaged.is_dir() else _REPOSITORY / name


# why a row that no usable note explains stands in a ratio
REASONS = {
    "dokum_yok": "no note opens this line",
    "dokum_kullanilmadi": "its note does not tie to this line",
    "ortaklik": "shares in associates",
    "ortaklik_gelir": "profit from associates",
    "hasilat_ici_faiz": "interest inside revenue, outside the form's lines",
    "celisen_dipnot": "the report gives two different amounts",
    "finansman_kurulusuna_borc": "owed to financing companies, outside the form's lines",
    "faizli_ticari_borc": "trade debt that bears interest, outside the form's lines",
    "faizi_sahipsiz_ticari_borc": "trade debt; the report does not say which debt the interest belongs to",
    "imtiyaz_varligi": "the asset behind a concession's interest, outside the form's lines",
    "donem_ici_netlesme": "income taken back inside the year",
    "beyan_dusumu": "participation loans the company declares",
    "dagitilmayan": "a deduction the note ties to no row",
    "kiralama_dusumu": "leases inside a borrowing line",
    "adsiz_yukumluluk": "a liability line whose name does not say what it is",
    "satis_amacli_borc": "debt inside liabilities held for sale, outside the form's lines",
    "satis_amacli_varlik": "cash or investments inside assets held for sale, outside the form's lines",
    "faizli_alacak": "money lent at interest, outside the form's lines",
    "ticari_borctaki_faiz": "interest owed to others, inside trade payables",
    "beyan_sertifika": "lease certificates the company declares",
    "alt_oransiz_kredi": "a loan for which the note prints no rate",
    "alt_faizsiz_kredi": "a loan the note itself calls interest-free",
    "alt_murabaha": "murabaha financing, by the note's own words",
    "alt_murabaha_alindi": "murabaha financing, by the note's own words",
    "alt_katilim_bankasi": "owed to a participation bank, by the note's own words",
    "alt_faizsiz_banka": "owed to a bank without interest, by the note's own words",
    "alt_katilim_kredisi": "a participation bank's loan, by the note's own words",
    "": "derivative on the balance sheet",
}


@dataclass(frozen=True)
class Row:
    """One amount behind a ratio, with its place in the report."""

    label: str
    amount: Decimal
    category: str       # faiz (interest), uygun (permissible) or belirsiz (undecided)
    note: str
    pages: tuple[int, ...]
    reason: str         # for a line no usable note explains: a value of ``REASONS``


@dataclass(frozen=True)
class Ratio:
    """One ratio in percent. The true figure lies between ``lower`` and ``upper``.

    In ``rows`` interest and undecided amounts add up to ``numerator``, and interest
    alone to ``lower_numerator``.
    """

    name: str
    lower: Decimal
    upper: Decimal
    limit: Decimal
    verdict: str
    read_complete: bool
    numerator: Decimal
    denominator: Decimal
    lower_numerator: Decimal
    rows: tuple[Row, ...]


@dataclass(frozen=True)
class Measurement:
    ticker: str
    period_end: str
    unit: str
    verdict: str
    read_complete: bool
    ratios: dict[str, Ratio]
    document: dict[str, Any]
    statement: ParsedStatement
    notes: DipnotEvidence | None
    result: OlcumResult


def rules(name: str = "tkbb_current") -> Ruleset:
    """One rule set. ``tkbb_current`` is in force; ``bmd_legacy`` and ``aaoifi_ss21`` need a market value."""
    return load_all(data_dir("rulesets"))[name]


def _amount(value: float) -> Decimal:
    exact = Decimal(str(value))
    return exact.quantize(Decimal(1)) if exact == exact.to_integral_value() else exact


def _rows(screen: ScreenResult, open_lines: list[dict[str, Any]], lines: dict[str, Any]) -> tuple[Row, ...]:
    """The note rows the engine used, then the lines of the statement no usable note explains."""
    out = []
    for caption in (screen.dipnot or {}).get("captions", {}).values():
        for r in caption["rows"] if caption["usable"] else ():
            pages = (r["bilanco"],) if r.get("bilanco") else tuple(caption["pages"])
            note = "" if r.get("bilanco") else str(r.get("dipnot") or caption["dipnot_ref"] or "")
            out.append(Row(r["label"], _amount(r["value"]), r["category"], note, pages, ""))
    for x in open_lines:
        code = x["kod"]
        printed = str(lines.get(code, {}).get("caption_text", "")).split(" (alt kalemlerden:")[0]
        reason = REASONS[x.get("neden", "")]
        out.append(Row(x.get("ad") or printed or TR_CAPTIONS.get(code, reason), _amount(x["tutar"]), x["sinif"],
                       str(x.get("dipnot") or ""), tuple(x["sayfalar"]), reason))
    return tuple(out)


# the statement lines that hold a company's borrowings, by the reader's codes
BORROWINGS = frozenset(
    code
    for caption in ("kisa_vadeli_borclanmalar", "uv_borclanmalarin_kv_kisimlari", "uzun_vadeli_borclanmalar",
                    "ek_finansal_borclanmalar", "ek_diger_finansal_yukumlulukler", "ek_finansal_kiralama_borclari")
    for code in (*_IR_PARSER_MAP.get(caption, ()), *_IR_PARSER_COMPONENTS.get(caption, ())))


def _refuse_missing_borrowings(ticker: str, lines: dict[str, Any], notes: dict[str, Any]) -> None:
    """A note that explains a borrowing proves that the line is on the balance sheet.

    The engine refuses a statement whose lines do not give the printed total of their section
    (``ir/bolumler.py``). This is a second look from another side: the amount a note explains must
    be the line's, or the sum of the lines the note explains together.
    """
    def amount(code: str) -> int:
        return (lines.get(code) or {}).get("value") or 0

    for code, note in notes.items():
        explained = note.get("statement_value")
        if code not in BORROWINGS or not explained:
            continue
        if explained not in (amount(code), sum(amount(c) for c in note.get("joint_captions") or [code])):
            raise StatementError(
                f"{ticker}: note {note.get('dipnot_ref')} explains {explained:,} of borrowings ({code}), and the "
                f"statement holds {amount(code):,}; refused, absence is not zero")


def measure(folder: Path) -> Measurement:
    """Measure the company whose ``statement.json`` and ``notes.json`` lie in ``folder``.

    ``declaration.json`` holds what the company declares in its own form. It can lower the lower end
    of the debt ratio (loans from participation banks) and make an answer depend on the declaration.
    """
    lines = json.loads((folder / "statement.json").read_text(encoding="utf-8"))["line_items"]
    notes, notes_file = None, folder / "notes.json"
    if notes_file.is_file():
        printed = json.loads(notes_file.read_text(encoding="utf-8"))["notes"]
        _refuse_missing_borrowings(folder.name, lines, printed)
    statement = load_statement(folder / "statement.json")
    if notes_file.is_file():
        lexicon = load_lexicon(data_dir("rulesets") / "gelir_kalemleri.yaml")
        notes = build_evidence(statement, load_notes(notes_file), lexicon)
    reading = okuma_durumu(statement)
    form_file = folder / "declaration.json"
    form = json.loads(form_file.read_text(encoding="utf-8")) if form_file.is_file() else None
    statement = beyanli(statement, form)
    result = faaliyet_geliri_baglar(compute_olcum(statement, rules(), dipnot=notes, okuma_tam=reading.okuma_tam), form)
    table = tablo_kalemleri(result, notes.statement(statement) if notes is not None else statement, lines)
    ratios = {}
    for name, kind in RATIOS.items():
        screen = result.screens[kind]
        ratios[name] = Ratio(
            name=name,
            lower=screen.lower_pct_effective,
            upper=screen.upper_pct,
            limit=screen.threshold_pct,
            verdict=VERDICTS[screen.status],
            read_complete=screen.okuma_tam,
            numerator=screen.numerator,
            denominator=screen.denominator,
            lower_numerator=screen.components["alt_sinir_pay"],
            rows=_rows(screen, table[kind]["kalemler"], lines),
        )
    return Measurement(
        ticker=result.ticker,
        period_end=result.period_end,
        unit=statement.unit,
        verdict=VERDICTS[result.status],
        read_complete=all(r.read_complete for r in ratios.values()),
        ratios=ratios,
        document=dict(statement.sources[0]),
        statement=statement,
        notes=notes,
        result=result,
    )


def companies(root: Path | None = None) -> list[Path]:
    """The company folders of this repository, in alphabetical order."""
    base = root or data_dir("companies")
    return sorted(p for p in base.iterdir() if (p / "statement.json").is_file())


def published(folder: Path) -> dict[str, Any]:
    """What saglama.com printed for this company on the day ``read_at`` names."""
    data: dict[str, Any] = json.loads((folder / "published.json").read_text(encoding="utf-8"))
    return data
