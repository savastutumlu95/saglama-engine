# Every liability line of the published statements

`lines.csv` holds what the balance sheets print on their liability side: **6,388 lines of 325 companies**. 2,506 hold or may hold debt, 3,881 are something else, 1 is undecided. None of them is unexplained.

It is here because of [one missed line](../docs/the-3.38-percent.md). You can see for each company which line I counted as debt and which I did not, and argue with it.

**The reports belong to the companies and are to be read there.** [`reports.csv`](reports.csv) says for every company where its report stands: the address on the company's own site, or the number and the link of its disclosure on KAP, the public disclosure platform. The SHA-256 beside it is the fingerprint of the file the lines were read from. For four companies, ADGYO, ENKAI, GUNDG and TUKAS, that was a copy on the company's own site which has since been removed or exchanged, or which a browser no longer opens without a warning. Their links lead to KAP, and the remark says how the file there compares with the one that was read.

**Are the sources still the ones I read?** Run this by hand. It fetches each report on a company's own site once and compares the fingerprint. On 27 December 2026 all 173 were still the same documents.

```sh
.venv/bin/python liabilities/check_reports.py
```

This list is for checking. It holds the liability lines of one statement for each company and nothing else of the report.

| Column of `lines.csv` | What it says |
|---|---|
| `company`, `period_end`, `unit` | the company's code, the date of its statement, and what the amounts are counted in |
| `section`, `line` | short-term or long-term, and the line's place in it |
| `row` | `line` counts towards the section's total. `breakdown` splits the line named in `part_of`. `total` is the total the company prints |
| `printed_label` | the name as printed. A name that runs over two lines is joined, note numbers and bullets are left out |
| `under` | the heading above it, where the name alone does not say what the line is |
| `placed`, `kind` | `debt`, `other` or `undecided`, and for other lines what they are |
| `page` | the page of the company's report |
| `remark` | anything unusual, in words |

**`debt` is the widest reading.** It holds loans, bonds, leases, derivatives and other payables. The notes then decide which part is permissible. The debt ratio of a company is on its page, `saglama.com/en/hisse/` and its code.

**The sums.** In all 650 sections the lines give the printed total. In two they are off by one unit, which is the report's own rounding. `tests/test_liabilities.py` does the sums, and places every line again by its printed name with the lists in [`ir/bolumler.py`](../src/saglama_engine/ir/bolumler.py).

**Three companies need a word.**

- SELVA left a line out of its own table. The section is short by 423,599 thousand lira. Its cash flow statement on page 8 shows that this is deferred income.
- KIMMR prints two subtotals that its own breakdown contradicts. The amounts here are those of the breakdown, and the remark says what is printed.
- TTRAK prints a line that only says "short-term liabilities", with no note. It is undecided and counts in the upper end.
