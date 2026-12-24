# Changelog

## 1.1.0 (24 December 2026)

The engine as saglama.com runs it since this morning, for 325 companies. The 16 companies here have moved on to their statements of 30 September 2026, and 16 of 16 give the figures the site prints today.

**What it can do now**

- **Prove loans by their own rate table.** Many notes say only "bank loans" and print the interest rates somewhere else. When the table with the rates adds up to the loans, they count as interest. The reader finds the table, this engine counts it, and one note may now cover several lines of the balance sheet. On the same statement, Türk Telekom's debt was 0.19 to 42.02 % with 1.0.0 and is 17.02 to 37.69 % now.
- **See debt outside the debt lines.** Among the trade debts of YEO Teknoloji are 4,422,567,878 lira that financing and leasing companies paid to its suppliers. Its note 10 says so. Version 1.0.0 passes over them and finds at most 21.83 % of debt. Now the upper end is 33.64 %, and the answer depends on the company's declaration. Interest inside revenue is treated the same way.
- **Notice income that was taken back inside the year.** Nine months can show less income than the first six, because the third quarter took some of it back. The engine tries it both ways. If only the taking back makes the answer better, the amount goes into the upper end.
- **Let the declared income of a business decide.** A statement does not show whether a company earns from a business the standard excludes. Its declaration form does. If that share and my upper end pass 5 % together, the answer is "depends on the company's declaration". My own figures do not move. On the site this decides three companies.
- **Add up on every page.** A line no note opens now stands in the table with its own amount. The rows marked interest give the lower end, and together with the undecided ones they give the upper end. Try `saglama-engine explain YEOTK`.

**In numbers.** I have 332 statements. Version 1.0.0 measures 315 of them and refuses 17. Version 1.1.0 measures 327 and refuses 5. For 23 companies the answer changes: 5 get a clearer one, and 18 now depend on the company's declaration.

**The rules.** The word list is at version 6, with 56 rules. A label that names participation and interest together is undecided. So is promotion income when the bank is not named. The [open questions](rulesets/AMBIGUITIES.md) have a nineteenth: amounts the statement calls interest where the form has no line for them.

**For those who use the code**

- `Ratio` has two new fields: `rows`, every amount behind the ratio with its page, and `lower_numerator`.
- `explain` prints those rows and both sums.
- `check --documents` fetches the 14 reports on the companies' own sites. For the two filed on KAP it gives you the number of the notice.
- Two new modules: `engine/tablo_kalemleri.py` for the rows, and `ir/talimat.py` for what the engine needs of the reader's instructions.
- The [glossary](docs/glossary.md) says who the "blind readers" and the "adjudicator" in the comments are: AI readings, made separately. I decide, and I am responsible.

## 1.0.0 (23 December 2026)

The first public version: the engine as it ran on the site that day, with its history, 16 companies to compute again, and [the story of one wrong figure](docs/the-3.38-percent.md).
