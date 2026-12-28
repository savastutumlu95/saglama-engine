# Changelog

## 1.2.1 (28 December 2026)

**A correction: a sentence about a company was wrong.** Since 1.2.0, `liabilities/README.md` said that KIMMR prints two subtotals that its own breakdown contradicts, and two remarks in `lines.csv` named amounts for them. That is not true. On page 4 of its report nine heading lines stand without any amount, and there is nothing for the breakdown to contradict. The mistake was mine and not the company's. README and remarks now say what the page shows: these nine amounts are the sums of the lines below them.

- No amount in the list changes, and no ratio and no answer of any company.
- I then held every amount of the list against a picture of its page. KIMMR is the only company with such lines.
- SELVA's printed total of the short-term liabilities stands on page 4 of its report. The list said page 8.

## 1.2.0 (27 December 2026)

**An unknown liability line stops the statement.** Until now a line stopped it when its name was on a list of debt wordings and could not be placed. A name on no list passed as "something else", and eight names for a loan did. The rule is turned round: a line counts as "not debt" only when its name is on the list of captions that are not debt. The 16 tests that were expected to fail pass now as ordinary tests.

**Every section must add up.** The lines of the short-term and long-term liabilities, the assets and the equity must give the totals the company prints, and the lines with a debt name must give the debt that was read. None of the 51 borrowing lines of the 16 companies here can be taken out any more. It was 48 in 1.1.1.

**All 6,388 liability lines are here.** [`liabilities/`](liabilities) holds what the 325 published balance sheets print on that side: the name, the amount, the page, and whether I counted it as debt. A test adds up all 650 sections and places every line again by its name. `reports.csv` says where each report stands, and `check_reports.py` asks whether it is still the document that was read.

**The rules**

- Loans that a note prices together count as interest when the note prints an "interest rate" for the day of the balance sheet and the amount it prices is known to the lira. ASELSAN's debt was 0.00 to 14.70 % and is 14.06 to 14.39 % now.
- A loan from a participation bank that a company declares in its form comes off the lower end, for every company. Until now it did so only when it decided a limit. MARBL, OTKAR, TUPRS and YEOTK are such cases. `declaration.json` in their folders holds what they declare.
- What the report itself calls interest-free, murabaha or owed to a participation bank comes off both ends. A dividend that is not paid yet is no debt: BİM's upper end went from 0.85 to 0.22 %.
- Money lent to a related party at written interest counts in the upper end of the assets (LKMNH). So do cash and investments inside a group held for sale, and debt inside such a group counts in the upper end of the debt.
- The word list is at version 7, with 61 rules.
- No limit stands in the code any more: all are read from the rule file. Five more rules there do not load without their quoted sentence, among them the excluded businesses, the rule on printed rates and purification.

**The 16 companies** give the figures the site prints since 27 December 2026. The ranges of ten moved, and no answer changed.

## 1.1.1 (24 December 2026)

No figure changes. This version answers a critical AI reading of the public repository.

- **Refuses a statement that lost a borrowing.** When a note explains a borrowing and the statement lacks that line or holds another amount, `measure` stops, and `check` prints the refusal and goes on with the other companies. The notes and the statements of all 325 companies on the site agree. Of the 51 borrowing lines in the 16 companies here, 48 can no longer be taken out unnoticed. Two of the others are leases that move no ratio. The third, RNPOL's long-term line, needs the section totals of the next version.
- **Says exactly what the debt list can do.** A line whose name is on the list is placed or the statement is refused. A name that is not on it can pass. Eight such names stand in the tests as expected failures until the next version.
- **Says what a reading instruction is,** and that 234 of the 325 reports have one. See the README.
- **`make` recovers** when the first try ran with an old Python, and the README says how to name another one.
- README, story, glossary and rules are more exact: what happens when a report's own rounding is one unit off, the one case in which a declaration moves the lower end, and which limits still stand in the code.

## 1.1.0 (24 December 2026)

The engine as saglama.com runs it since this morning, for 325 companies. The 16 companies here have moved on to their statements of 30 September 2026, and 16 of 16 give the figures the site prints today.

**What it can do now**

- **Prove loans by their own rate table.** Many notes say only "bank loans" and print the interest rates somewhere else. When the table with the rates adds up to the loans, they count as interest. The reader finds the table, or for an unusual layout is told where it stands (as for Türk Telekom), and this engine counts it. One note may now cover several lines of the balance sheet. On the same statement, Türk Telekom's debt was 0.19 to 42.02 % with 1.0.0 and is 17.02 to 37.69 % now.
- **See debt outside the debt lines.** Among the trade debts of YEO Teknoloji are 4,422,567,878 lira that financing and leasing companies paid to its suppliers. Its note 10 says so. Version 1.0.0 passes over them and finds at most 21.83 % of debt. Now the upper end is 33.64 %, and the answer depends on the company's declaration. Interest inside revenue is treated the same way.
- **Notice income that was taken back inside the year.** Nine months can show less income than the first six, because the third quarter took some of it back. The engine tries it both ways. If only the taking back makes the answer better, the amount goes into the upper end.
- **Let the declared income of a business decide.** A statement does not show whether a company earns from a business the standard excludes. Its declaration form does. If that share and my upper end pass 5 % together, the answer is "depends on the company's declaration". My own figures do not move. On the site this decides three companies.
- **Take a declared participation loan off the lower end** in the one case where that amount decides whether a limit is crossed. The page prints the ratio both ways. None of the 16 companies here is such a case.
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
