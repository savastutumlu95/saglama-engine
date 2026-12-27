# The 3.38 percent

From 18 July to 5 September 2026 my site said that Rainbow Polikarbonat, a listed company, had a debt ratio of 3.38 %. The limit is 33 %. The right figure was about 34.2 %.

## What the page said, and what the statement said

I had counted 81,404,923 lira of debt against 2,410,225,481 lira of assets. That is 3.38 %.

Page 4 of the company's balance sheet of 30 September 2025 prints two lines called *Finansal Borçlanmalar*, financial borrowings: 549,941,232 lira short-term and 193,286,956 long-term. A third line, *Diğer Finansal Yükümlülükler*, has another 649,039. With them the debt is 825,282,150 lira, and the ratio is 34.24 %.

My reader had a list of names for debt lines. Most companies write "short-term borrowings". This name was not on the list, so the line was skipped, and what is skipped counts as zero.

## Why the check agreed

On the night of 5 September I had a new version of the reader. An agent compared it with the old one over every report I had. The percentages were the same everywhere. Both versions said 3.38 %, because both had the same list of names.

Three companies differed in something else, the unit of their amounts, so those three PDFs were opened. On one of them stood the two debt lines nobody had counted. That was luck, and it taught me something: two programs that agree prove little when they share the same blind spot.

## What I changed

At 03:06 that night the reader learned one rule: **a line whose name is on my list of debt wordings is placed, or the whole statement is refused.** No ratio is better than a wrong one.

In the morning I withdrew the figure and opened a public log with it. Every entry needs the fingerprint of the document it cites, or the release stops.

The new reader flagged 67 of the companies still on the site. For 61 the result held. I withdrew three and put a note beside two. The last one had lines the program could not read; ten days later I had them, and its result held too. One of the three withdrawals was wrong: Tureks had printed its leases inside the borrowings, and I had counted them twice. By the afternoon its 25.26 % was back, and the log says that too. The log counts six withdrawals for that day: Rainbow, these three, and two companies with mistakes in their income.

The test is `test_unmapped_financial_liability_cannot_disappear_into_zero`, here in [`tests/test_the_3_38_percent.py`](../tests/test_the_3_38_percent.py). On the site the refusal runs inside my PDF reader, which is not public. Here [`debt_lines.py`](../src/saglama_engine/debt_lines.py) repeats it line by line with the reader's own word list, and this test runs that. You can watch it happen:

```sh
.venv/bin/saglama-engine debt-lines
```

My full reader still refuses that page, because one row of it does not come out cleanly. The company's record now rests on its statement of 30 September 2026. It prints the same two lines, 1,373,140,042 lira and 212,095,041, and both are counted.

## October, the same thing again

On 16 October I found its brother. Eksun Gıda prints "bank loans" as a line of its own, with no heading above it, and my rule did not know that shape. The site said 7.18 %. The right upper end was 41.85 %. The result changed from "within the limits" to "depends on the company's declaration".

By then a gate computed every published ratio again before each release. It let the page through. It had computed from the same wrong reading.

Seven other companies had the same gap, and none of their results changed. The fix went live on 17 October. The wordings I know for a loan, a bond or factoring now count as debt, and one of them the reader cannot place stops the statement.

## December, the rule turned round

On 24 December 2026 an AI went through this repository and tried other names for a loan. Eight of them passed as "something else", without a word: *Kullanılan Krediler* (loans used), *Faizli Borçlar*, *Mali Borçlar*, *Bankalara Borçlar* and four more. My list held the wordings I had met, and these I had not.

None of the eight stands in any of the 325 published statements, so no figure was wrong because of them. That was luck again. A list of what is debt will always lack a name.

So the rule was turned round. A liability line now counts as "not debt" only when its name is on the list of captions that are not debt. A name on neither list stops the statement. And the lines of every section must add up to the total the company prints, so a line cannot get lost on the way.

It went live on 27 December 2026, with version 1.2.0 of this engine. Before that, a separate program read every balance sheet again: 6,388 printed lines, of which 2,506 hold or may hold debt. No loan had been missed. One line had been passed over, the tractor maker TTRAK's 246,938,934 lira under the bare name "short-term liabilities". It is undecided and counts in the upper end now. All the lines are in [`liabilities/`](../liabilities).

The eight names are ordinary tests today, in the same file as the first one.

## What can still go wrong

- **A debt under a harmless name.** "Trade payables" is on the list of captions that are not debt. YEO Teknoloji books 4.4 billion lira there that financing companies paid to its suppliers. I count it because its note says so. If a note is silent, I will not see it.
- **The gate proves the sum, not the reading.** Only a second reading of the page finds a wrong one.
- **A fix waits for the next release.** Until then the page carries a dated note beside the old figure.
- **Some statements wait to be read again.** Their pages say so and give no result.

Every correction is in the [public log](https://www.saglama.com/en/method), the wrong figure beside the right one.

Savaş Tutumlu
