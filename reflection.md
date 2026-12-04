# Reflection: PII Detection & Data Quality Pipeline

When I started this lab I thought cleaning the data would be the easy part. It wasn't. The file had 220 customers and 10 columns. At first glance it looked almost complete: 99% of the cells had something in them. But when I profiled it properly, 88 records (40%) had at least one problem. After cleaning, the validation errors went from 103 to 0, and the masked file passed the leak check with no PII found.

## 1. Top 5 data quality issues

**1. Duplicate customer IDs.** IDs 31, 57, 61 and 64 were each used by two different people. I think this was the most dangerous problem, because nothing crashes. If you join or group on `customer_id`, one person's data just gets mixed with another person's. To fix it, I kept the ID for the first person. For the second person I used the number inside their email (for example `anthony.davis165` became ID 165), because in every case that number was free and matched the original ID.

**2. Bad dates.** I found impossible dates like `2024-02-30` and `1990-13-05`, birth dates in the future, and four people supposedly over 150 years old. Some dates were real but in other formats (`March 25, 1972`, `21-04-1964`), so I converted those to YYYY-MM-DD. The impossible ones I blanked and flagged, because there is no way to know the correct date.

**3. Wrong income values.** There were 4 negative incomes and 4 above $10M. One of them was $48.6M. A single value like that would ruin any average or credit model. The large ones look about 100 times too big, so it could be a cents/dollars mistake. I didn't want to guess, so I blanked them and flagged them for someone to check at the source.

**4. Broken names.** Some first names were "Maximilianus" repeated five times (60 characters). There were also last names like `O'Br13n`, `Smith$` and `123456`, and some names were empty. I noticed the emails follow `first.last@`, so I recovered all 12 names from the email. I only did this when the other name on the row matched the email, to make sure the email really belonged to that person.

**5. Messy contact details and status.** I found:
- phones in different formats, plus junk like `555-CALL-NOW` and `12345`,
- invalid emails such as `not-an-email`,
- the placeholder address `1 A St`,
- status values like `SUSPENDED`, `closed` and `ACTIVE-ish`.

Real phone numbers I reformatted to XXX-XXX-XXXX, and status values that only needed lowercasing I fixed. Everything else I blanked and flagged. `closed`, `unknown` and `ACTIVE-ish` need a business decision, not a guess from me.

My main rule was: **fix it only if I'm sure, otherwise blank it and write the reason in a `dq_flags` column.** I didn't delete any rows and I didn't make up any values. In the end, 72 records are clearly marked for review.

## 2. Risk assessment

Seven of the ten columns are PII: names, email, phone, date of birth, address and income. 207 records (94%) have all of these together. That is basically everything someone needs for identity fraud or a convincing phishing attack.

Two things surprised me:
- **The email gives away the name.** 213 of 216 emails contain the person's first and last name, so hiding only the name columns doesn't hide who the person is.
- **Birth date plus ZIP code is enough to identify people.** That combination was unique for all 208 people who had both. Even without names, you could work out who they are.

Because this is a fintech dataset with financial information, a leak would cause legal problems under privacy laws like GDPR and POPIA, and it would damage customer trust. I rated the overall risk as **HIGH**.

## 3. Masking trade-offs

I masked the data the way the brief asked:
- names became `J***`,
- emails became `j***@domain`,
- phones show only the last 4 digits,
- addresses became `[MASKED ADDRESS]`,
- dates of birth show only the year.

I re-scanned the masked file with my regex patterns and found 0 leaks.

But when I measured it, I found this is not true anonymisation. Initials plus birth year are still unique for 97% of people, exact income is unique for everyone, and `customer_id` links straight back to the original data.

So I would only use this masked file **internally**, with access controls. The file is still useful there: you can do age groups, channel analysis by email domain and income analysis. If it was going outside the company, I would also:
- remove the initials,
- replace `customer_id` with a token,
- put income into bands,
- use 5-year age bands.

The trade-off is that the more private the data gets, the less detail you have for analysis.

## 4. Validation strategy

I wrote my own validator instead of using Pandera, because Pandera wasn't installed and I wanted to see exactly which rule failed on which line. Each rule is a small function. The same rules run on the raw data (103 errors) and the cleaned data (0 errors). After cleaning, a blank is only allowed if it has a flag explaining it. I also added a check that the account was not created before the person was born. That check caught the future birth dates a second time.

Some things the rules from the brief don't catch:
- **8 accounts were opened by children**, one at age 10. Every rule passes for these rows, but a real fintech would need a minimum-age rule.
- A phone or email can be in the right format and still not belong to the customer.
- `03/04/1990` could be March or April. I assumed the US format because the addresses are in the US, and I logged every conversion.
- I had to allow apostrophes and hyphens in names, otherwise a real name like O'Brien would fail.

## 5. Production operations

In production I would schedule the pipeline to run daily, or whenever a new file arrives. Cron would be enough for one job; Airflow would be better with more sources. The `--ref-date` option means a re-run on the same data gives exactly the same results.

The pipeline already handles failure:
- If a critical step fails, the run stops and the later steps are skipped.
- Report-only steps can fail without stopping everything.
- Quality gates stop the files being saved if the cleaned data still has errors or the masked file leaks PII.
- The execution report is always written, even when the run fails, and the exit code is 1 so a scheduler can send an alert.

I tested this by giving it a file that doesn't exist. It failed cleanly and still wrote the report.

## 6. Lessons learned

1. **Load everything as text first.** If pandas converts the types automatically, problems like `2024-02-30` get hidden instead of reported.
2. **"Not empty" doesn't mean "correct".** `N/A`, `1 A St` and `555-CALL-NOW` all look filled in, so 99% completeness was misleading.
3. **Keep track of which version of the code you are running.** When I ran the lab on my own Windows machine, `python profiling.py --ref-date 2026-12-02` failed with "Input file not found: --ref-date". The problem wasn't my data: I had an older copy of the code that didn't support that option. When I replaced it with the latest version, it worked. Using git from the start would have prevented this.
4. **Be careful what you delete.** I deleted the `output` folder to start fresh, and the reflection was inside it in that older version. Generated files and files you write yourself should be kept in separate places.
5. **Masking is not the same as anonymising.** I only understood this after measuring how many people were still unique in the masked file.
6. **A lot of data cleaning is business decisions, not code.** What `closed` should mean, or whether $48M is really $480k, is a question for the people who own the data. My job was to flag it clearly.
