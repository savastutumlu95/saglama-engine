# The Turkish words, once

The rules this engine carries out are written in Turkish, and the code keeps their terms so that a line of code can be held against a line of the rule.

## The three ratios

| In the code | English | Limit |
|---|---|---|
| `borc` | interest-bearing debt / total assets | 33 % |
| `varlik` | interest-bearing assets / total assets | 33 % |
| `gelir` | income the rules exclude / total income | 5 % |

A ratio may stand up to ten percent above its limit (36.3 %, 5.5 %) until the next review of the index. That margin is the *bant*, the band.

## The answers

| In the code | Meaning |
|---|---|
| `uygun` | within the limits. Said of a single row: permissible |
| `yakin` | near a limit, or above it and inside the band |
| `beyana_bagli` | the limit lies inside the range, so it depends on what the company declares |
| `degil` | above a limit, proven |
| `kesin` | certain: both ends of the range give the same answer |
| `okuma_bekliyor` | the statement has to be read again before anything is called certain |
| `faiz` | interest. Said of a row: proven interest-bearing |
| `belirsiz` | undecided from the row's label |

## The modules

| Module | What it does |
|---|---|
| `rulesets` | loads the rule files; a limit or a word rule without its quote does not load |
| `statements` | the input: one statement, every amount checked. A line the reader does not report counts as zero only when the reader says it read the whole statement |
| `dipnot` | *footnote*: which rows of the notes prove what |
| `screens` | the three ratios as ranges, and the decision |
| `okuma` | *reading*: whether the statement was read completely enough to claim anything |
| `beyan_siniri` | *declaration bound*: what is said when a company declares more than I measured |
| `arindirma` | *purification*: the share of a dividend to give away |
| `faaliyet` | *activity*: businesses the standard excludes before any ratio |
| `duzeltmeler` | *corrections*: the public log and its checks |
| `bekletme` | *hold*: a published figure stays until a second reading confirms its correction |
| `publication` | the gate before a release |
| `pit` | *point in time*: the store that can only grow |
| `cagri` | *call*: the forecast before each review of the index |
| `tablo_kalemleri` | *table rows*: the lines of a ratio no note opens, so that the printed rows add up to it |
| `fon_etiketi` | *fund label*: a fund is printed by its code and name, without its manager |
| `export` | one rule of the exporter: a declared ratio against limit and band |
| `ir/kaynak` | *source*: where a document came from |
| `ir/bolumler` | *sections*: every liability line has a known name, and the lines of each section give its printed total |
| `ir/parse` | the reader's part for debt lines |
| `ir/talimat` | *instruction*: the part the engine needs of the reader's written instructions, which say where an amount stands in one report: the page, the line and the column, never the amount |

## Who the readers are

Some comments in the code and in the tests sound as if people had read the reports. They mean AI readings.

| In the code | What it is |
|---|---|
| reader, blind reader, `okuma_A`, `okuma_B` | an AI reading of a company's report. Two are made separately, and neither sees the other. That is what "blind" means |
| adjudicator, `hakem` | a third AI reading. It settles the differences between the two on the document itself |
| third review, last readers, red team | later AI readings that look for mistakes in the pages and in the code |
| decision, ruling | a point of method, settled on that date |

Savaş Tutumlu decides and is responsible. None of these readings is a review by an auditor, an advisory committee or another human expert.

## Other names

| Term | Meaning |
|---|---|
| TKBB | the Participation Banks Association of Turkey, which publishes the standard and its guide |
| Rehber | the guide: which line of a statement belongs where |
| Kural Seti | Borsa Istanbul's ground rules for the index |
| KAFİF | the form in which a company declares its own three ratios. Its tables give the letters 4B, 4C, 5F, 5G, 6I and 6J in the code |
| KAP | the platform on which Turkish companies publish their reports |
| 4B | the line of the form where a company declares income from an excluded business of its own. A financial statement does not show it |
| `ek_suphe` | *extra doubt*: an amount the statement itself calls interest, or debt to a financing company, outside the lines the form lists. It counts in the upper end |
| `donem_ici_netlesme` | *netting inside the period*: income of the first half that the third quarter took back |
| `beyan_dusumu` | *deduction by declaration*: a loan from a participation bank that the company declares in its form, taken off the lower end |
| AMB-12 | item 12 of the open questions, [`rulesets/AMBIGUITIES.md`](../rulesets/AMBIGUITIES.md) |
| wave, release 1f | working names of review rounds and releases in October and November 2026 |
| 2026/6A, 2026/9A, Yıllık | statement of six months, of nine months, of the year |
