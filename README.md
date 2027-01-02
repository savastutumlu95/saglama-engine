# Sağlama's calculation engine

[![checks](https://github.com/savastutumlu95/saglama-engine/actions/workflows/ci.yml/badge.svg)](https://github.com/savastutumlu95/saglama-engine/actions/workflows/ci.yml)

Is this company's stock acceptable under the rules of Islamic finance? In Turkey the published standard answers with three ratios: how much interest-bearing debt a company has, how much money it keeps in interest, and how much of its income comes from there. [saglama.com](https://www.saglama.com/en) works them out for more than 320 listed companies from their own financial statements, 232 of the 236 in Borsa Istanbul's participation index among them, and prints beside every figure the page or note it came from.

This is the code that does it. Clone it and run one command:

```sh
git clone https://github.com/savastutumlu95/saglama-engine
cd saglama-engine
make
```

It installs into a folder of its own, runs the linter, the type checks and the tests, and computes 16 real companies again:

```
         statement of  debt %            assets %          income %          as published?
  BIMAS  2026-09-30    0.00 to 0.22      0.00 to 9.31      0.00 to 1.56      yes
  EKSUN  2026-09-30    0.00 to 48.58     0.00 to 0.20      0.00 to 0.20      yes
  THYAO  2026-09-30    8.37 to 9.21      17.81 to 20.49    5.89 to 7.52      yes
  ...
16 of 16 give the figures saglama.com printed when the pages were read (2026-12-27).
```

Python 3.11 or newer. If your `python3` is older: `make PY=python3.13`. The only dependency is PyYAML. Without `make`: `pip install -e ".[dev]"`, then `saglama-engine check` and `pytest`.

| Command | What you see |
|---|---|
| `.venv/bin/saglama-engine explain BIMAS` | every line and note row behind BİM's three ratios, with its page. The rows add up to both ends of the range |
| `.venv/bin/saglama-engine check --live` | the same comparison against the site as it is now; it tells you when a page has moved on to a newer statement |
| `.venv/bin/saglama-engine check --documents` | fetches the 14 reports that stand on the companies' own sites and compares their SHA-256 with the one recorded here. On 24 December 2026 all 14 were unchanged |
| `.venv/bin/saglama-engine debt-lines` | how a printed debt line is placed or refused, on the page where that once failed |

## One wrong figure, and what keeps it from coming back

In the summer of 2026 the site printed a debt ratio of 3.38 % for a company. The right figure was about 34.2 %. The arithmetic was fine: the reader did not know the name "financial borrowings", passed over two lines, and a line that is passed over counts as zero. Since then a line with a debt name the reader cannot place stops the whole statement.

That still let a name pass that no list knew. Eight such names were found on 24 December 2026, and since version 1.2.0 the rule is turned round: a line counts as "not debt" only when its name is on the list of captions that are not debt. A name on neither list stops the statement, and the lines of every section must add up to the total the company prints. [All 6,388 liability lines](liabilities) of the 325 published statements are here, each with how it was placed.

[How it was found, what changed, and what can still go wrong](docs/the-3.38-percent.md) is the page I would read first.

## How it decides

**A range where the statement leaves a doubt.** A line that says only "bank loans" does not tell you whether the bank charges interest or shares profit. The lower end counts what the statement and its notes prove. The upper end counts everything they do not rule out. If the limit falls between the two, the answer is "depends on the company's declaration", and that is what the page says.

One thing a company declares moves the lower end. When it names loans from participation banks in its own form, that amount comes off the lower end, for every company, and the page says how much and from which form. A printed "interest rate" does not prove what kind of bank lent the money. The upper end never moves.

**A note counts only when it adds up.** The rows of a note must add up exactly to the line of the statement they explain. Some reports are off by one unit of their own rounding, 1 lira, 1 thousand or 1 million. That unit goes in as a row of its own, marked undecided. If a note is off by more, it is not used. The one exception so far, a rate table of the company IDGYO, is written down in [open question 18](rulesets/AMBIGUITIES.md).

**The rows add up.** The rows marked interest give the lower end. Together with the undecided ones they give the upper end. A test does this sum for all 48 ratios here.

**A liability line it does not know stops the company.** So does a section whose lines do not give the printed total, and so does a borrowing that a note explains and the statement lacks. No ratio is better than a wrong one.

**The rules are data.** Limits, quotes and page numbers of the standard are in [`rulesets/`](rulesets). A limit or a word rule without its quoted sentence does not load.

**Nothing is overwritten.** The store refuses to change or delete a row. A correction is a new row, and the [public log](https://www.saglama.com/en/method) keeps the wrong figure beside the right one.

## Fifteen minutes in the code

1. [`rulesets/tkbb_current.yaml`](rulesets/tkbb_current.yaml): the three limits, each with its sentence.
2. [`engine/screens.py`](src/saglama_engine/engine/screens.py), `decide_interval`: the decision on a range, one short function.
3. [`debt_lines.py`](src/saglama_engine/debt_lines.py) and [`tests/test_the_3_38_percent.py`](tests/test_the_3_38_percent.py): how a printed line is placed or refused.
4. [`engine/publication.py`](src/saglama_engine/engine/publication.py): the gate. It computes every published ratio again before a release and blocks the release if one differs. [`test_publication_gate.py`](tests/test_publication_gate.py) tries to get past it.
5. [`engine/pit.py`](src/saglama_engine/engine/pit.py): the store, and [`test_store_is_append_only.py`](tests/test_store_is_append_only.py), which tries to rewrite history.

The modules keep the Turkish names they have on the site, because the rules they carry out are Turkish and their words are exact. The [glossary](docs/glossary.md) explains each one once. [`api.py`](src/saglama_engine/api.py) gives you the same thing in English.

## Who reads the reports

AI does. Before a new statement reaches a page, two separate AI readings go through it without seeing each other, and a third settles the differences on the document itself. Where a comment in the code says "blind reader", "adjudicator" or "third review", it means these readings. No auditor and no committee has checked them. I decide what goes on the site, and I am responsible for it.

The program then takes each amount from the report's own page and calculates. The part that calculates is this one.

Where the program's reading rules miss an amount, an AI writes an instruction for that one report: the page, the line and the column, never the amount. On 27 December 2026, 248 of the 325 reports had one. In 227 of them amounts are read through it, in the others it mostly adds a remark. Rows read this way are marked `talimat` in [`companies/`](companies).

## What is not here

- **The PDF reader**, about 15,500 lines. It is the expensive part of the product and I keep it. So you can check my calculation here, and to check my reading you open the company's PDF at the page I give. The small part where the mistake happened is here, word for word: [`ir/parse.py`](src/saglama_engine/ir/parse.py).
- **Fetching, the exporter and the website.** They are plumbing for one site. One rule of the exporter is here because the index forecast needs it.
- **The companies' reports.** They belong to the companies and are to be read there: on the company's own site, or on KAP, the public disclosure platform. [`companies/`](companies) and [`liabilities/`](liabilities) hold single facts only, each with the page, and say where each report stands.
- **The other 309 companies,** except for their liability lines, which are in [`liabilities/`](liabilities). These 16 were chosen to cover every kind of answer and the known mistakes. 14 of the statements come from the companies' own sites, and 2 from the report the company filed on KAP, the public disclosure platform (RNPOL and MARBL).

This is the engine as it went live on the site on 27 December 2026. Apart from comments, its 18 modules were the same as in production. That day both gave the same result, to the last word, for all 327 statements I had, and the figures printed for all 325 companies on the site. The site has had two releases since, on 28 December and 2 January, mostly about which amounts a note really proves. Those changes come here with the next version. The [changelog](CHANGELOG.md) says what each version can do that the one before could not.

## The history is real, and it is cut

The commits before the release come from the private repository, with their dates, order and authors. A script kept only these files. I shortened most messages, because the originals also spoke of other work, and each commit names the private one it came from. [How that was done](docs/history.md).

I decide what it does, I check it, and I answer for what it prints.

## What I would tidy

- `screens.py` writes the Turkish sentences of the page while it computes. They belong in a module of their own.
- One check in `statements.py` is 277 lines long. It works, and nobody should have to read it in one go.
- The type checker still has 52 remarks in thirteen modules. [`pyproject.toml`](pyproject.toml) lists them.
- The comments tell which company and which page taught me each rule. That helps me and slows you down.

I left them alone here, because the code should be the code that runs.

## What it does not prove

- That the figures were read correctly. The gate computes from the reading, so a wrong reading passes it. That has happened.
- That a company is permissible. It measures against a published standard. A ruling is for scholars, and none of this is investment advice.
- Any tie to Borsa Istanbul or to the body that wrote the standard. There is none.

## Licence

[AGPL-3.0-or-later](LICENSE): use it, change it, and if you run it for others, share your changes. For a closed product, write to savas@saglama.com. To cite it, use [`CITATION.cff`](CITATION.cff).

A smaller program beside this one lets you check [my forecast of the October index review](https://github.com/savastutumlu95/index-forecast-241): 238 of 241 calls were right.

[Türkçe](README.tr.md) · Savaş Tutumlu, Istanbul
