"""Command line: ``saglama-engine check | explain TICKER | debt-lines``."""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any

from . import live
from .api import RATIOS, Measurement, Ratio, companies, data_dir, measure, published
from .debt_lines import PrintedLine, UnknownDebtLine, debt_total, place
from .engine.errors import EngineError

CLASS = {"faiz": "interest: lower bound", "uygun": "permissible: deducted", "belirsiz": "undecided"}
SUBTOTALS = {"toplam_kv_yukumlulukler": "(printed total of the short-term liabilities)",
             "toplam_uv_yukumlulukler": "(printed total of the long-term liabilities)"}


def _range(low: Decimal, high: Decimal) -> str:
    return f"{low:.2f} to {high:.2f}"


def _printed(entry: dict[str, dict[str, str]], name: str) -> tuple[Decimal, Decimal]:
    return Decimal(entry[name]["lower"]), Decimal(entry[name]["upper"])


def check(folders: Sequence[Path], *, against_site: bool, against_documents: bool) -> int:
    print(f"Computing {len(folders)} companies again from the lines in their own statements.\n")
    print(f"  {'':<7}{'statement of':<14}{'debt %':<18}{'assets %':<18}{'income %':<18}{'as published?'}")
    same = moved = 0
    different: list[str] = []
    for folder in folders:
        try:
            m = measure(folder)
        except EngineError as refusal:
            print(f"  {folder.name:<7}REFUSED  {refusal}")
            different.append(folder.name)
            continue
        record = published(folder)
        cells = "".join(f"{_range(m.ratios[n].lower, m.ratios[n].upper):<18}" for n in RATIOS)
        ours = {n: (m.ratios[n].lower, m.ratios[n].upper) for n in RATIOS}
        verdict = "yes"
        if any(ours[n] != _printed(record["ratios"], n) for n in RATIOS) or record["period_end"] != m.period_end:
            verdict = "NO: the recorded page prints something else"
            different.append(m.ticker)
        else:
            same += 1
        if against_site:
            try:
                page = live.read_page(m.ticker)
            except live.PageError as problem:
                verdict += f"; site not read ({problem})"
            else:
                if page.period_end != m.period_end or record["document_url"] not in page.links:
                    verdict += f"; the page has moved on to the statement of {page.period_end}"
                    moved += 1
                elif page.ratios == ours:
                    verdict += ", and today's page prints the same"
                else:
                    now = ", ".join(f"{n} {_range(*page.ratios[n])}" for n in RATIOS if page.ratios[n] != ours[n])
                    verdict += f"; the page has changed since: {now}"
                    moved += 1
        if against_documents:
            verdict += "; " + _document(m)
        print(f"  {m.ticker:<7}{m.period_end:<14}{cells}{verdict}")
    day = min(published(f)["read_at"][:10] for f in folders)
    print(f"\n{same} of {len(folders)} give the figures saglama.com printed when the pages were read ({day}).")
    if against_site:
        print(f"{moved} of these pages have changed since. The old figures still follow from the old statement."
              if moved else "Every page read today still prints them.")
    if different:
        print("Different or refused: " + ", ".join(different))
    return 1 if different else 0


def _document(m: Measurement) -> str:
    if notice := m.document.get("kap_bildirim"):
        return f"filed on KAP, notice {notice}: open it there"
    try:
        digest = live.document_hash(m.document["url"])
    except live.Gone:
        return "the company has taken its document off this address"
    except live.PageError as problem:
        return f"document not reached from here ({getattr(problem.__cause__, 'reason', problem)})"
    finally:
        time.sleep(1)                       # one request a second, these are the companies' own servers
    return "document unchanged" if digest == m.document["sha256"] else "another file stands at this address now"


def _steps(kind: str, parts: dict[str, Any]) -> list[tuple[str, Decimal]]:
    """The upper bound as a sum: every line that may hold interest, minus what is proven permissible."""
    extra = parts.get("ek_suphe")
    named = [("named by the statement itself, outside the form's lines", extra)] if extra else []
    if kind == "borc":
        return [("every line that may hold interest-bearing debt", parts["I_toplam"]), *named,
                ("proven permissible in the notes", -parts["J_dipnot"]),
                ("lease liabilities on the balance sheet", -parts["J_bilanco_kiralama"])]
    if kind == "varlik":
        return [("every line that may hold interest-bearing assets", parts["F_toplam"]), *named,
                ("proven permissible in the notes", -parts["G_toplam"])]
    return [("every income line but revenue", parts["B_toplam"] + parts["C_toplam"]), *named,
            ("proven permissible in the notes", -parts["D_toplam"])]


def _explain_ratio(m: Measurement, r: Ratio) -> None:
    kind = RATIOS[r.name]
    print(f"\n{r.name.upper()}: {_range(r.lower, r.upper)} %, limit {r.limit.normalize():f} %: {r.verdict}"
          + ("" if r.read_complete else " (this statement is to be read again)"))
    for text, amount in _steps(kind, m.result.screens[kind].components):
        print(f"  {text:<68}{amount:>20,}")
    base = "total income" if kind == "gelir" else "total assets"
    print(f"  {'upper bound':<68}{r.numerator:>20,}  of {r.denominator:,} {base}")
    for row in r.rows:
        pages = ", ".join(str(p) for p in row.pages)
        where = (f"note {row.note}, " if row.note else "") + (f"p. {pages}" if pages else "")
        reason = f" ({row.reason})" if row.reason else ""
        print(f"  {where:<22}{row.label[:45]:<46}{row.amount:>20,}  {CLASS[row.category]}{reason}")
    print(f"  {'interest and undecided rows together, the upper bound':<68}{r.numerator:>20,}")
    print(f"  {'interest rows alone, the lower bound':<68}{r.lower_numerator:>20,}")


def explain(folder: Path) -> int:
    try:
        m = measure(folder)
    except EngineError as refusal:
        print(f"REFUSED  {refusal}")
        return 1
    print(f"{m.ticker}, statement of {m.period_end}: {m.verdict}")
    print(f"  {m.document['url']}\n  SHA-256 {m.document['sha256']}")
    lines = json.loads((folder / "statement.json").read_text(encoding="utf-8"))["line_items"]
    print(f"\nWhat the statement prints ({m.unit}):")
    for code, item in sorted(lines.items(), key=lambda x: x[1]["page"]):
        label = SUBTOTALS.get(code) or str(item["caption_text"]).split(" (alt kalemlerden:")[0]
        print(f"  p. {item['page']:<4}{label[:62]:<63}{item['value']:>18,}")
    for ratio in m.ratios.values():
        _explain_ratio(m, ratio)
    return 0


def debt_lines() -> int:
    data = json.loads((data_dir("companies") / "rnpol-2025-09-30-page-4.json").read_text(encoding="utf-8"))
    assets = Decimal(data["total_assets"]["value"])
    print(f"{data['company']} ({data['ticker']}), {data['period_end']}, page {data['document']['page']}, in TL\n")
    print(f"  {'printed line':<52}{'amount':>16}   {'July 2026':<16}{'since 5 September 2026'}")
    placed = []
    for section in data["sections"]:
        rows = [PrintedLine(x["label"], section["section"], Decimal(x["amount"])) for x in section["lines"]]
        for line in rows:
            p = place(line)
            placed.append(p)
            before = "passed over" if p.kind != "other" and not p.by_dictionary else p.kind
            print(f"  {line.label:<52}{line.amount:>16,}   {before:<16}{p.kind}")
        total = sum(x.amount for x in rows)
        proof = "equals" if total == section["printed_total"] else "DIFFERS FROM"
        print(f"  {'':<52}{total:>16,}   {proof} the printed {section['section']} total\n")
    for when, only in (("July 2026", True), ("since 5 September 2026", False)):
        debt = debt_total(placed, dictionary_only=only)
        print(f"  {when:<24}{debt:>14,} / {assets:,} = {debt / assets * 100:.2f} %")
    print("\nA debt wording the reader has no place for:")
    try:
        place(PrintedLine("Faktoring borçları", "short-term", Decimal(10_000_000)))
    except UnknownDebtLine as refusal:
        print(f"  refused: {refusal}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="saglama-engine", description="Sağlama's calculation engine.")
    commands = parser.add_subparsers(dest="command")
    c = commands.add_parser("check", help="compute the companies again and compare with saglama.com (the default)")
    c.add_argument("tickers", nargs="*", help="only these companies, e.g. BIMAS")
    c.add_argument("--live", action="store_true", help="also read the pages as they are now")
    c.add_argument("--documents", action="store_true", help="also fetch each company's PDF and compare its hash")
    e = commands.add_parser("explain", help="every line and note row behind one company's ratios")
    e.add_argument("ticker")
    commands.add_parser("debt-lines", help="how a printed debt line is placed or refused, line by line")
    args = parser.parse_args(argv)
    by_ticker = {p.name: p for p in companies()}
    wanted = [args.ticker] if args.command == "explain" else getattr(args, "tickers", [])
    unknown = [t for t in wanted if t.upper() not in by_ticker]
    if unknown:
        parser.error(f"not in this repository: {', '.join(unknown)} (there are {', '.join(by_ticker)})")
    if args.command == "explain":
        return explain(by_ticker[args.ticker.upper()])
    if args.command == "debt-lines":
        return debt_lines()
    chosen = [by_ticker[t.upper()] for t in wanted] or list(by_ticker.values())
    return check(chosen, against_site=getattr(args, "live", False), against_documents=getattr(args, "documents", False))
