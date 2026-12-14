# S3 / SFTP CSV → Azure SQL MI: review of the proposed design (2026-12-14)

## Verdict

The split (Python reads files, T-SQL promotes) is right. Three separate conclusions, with different strength of evidence:

1. **The script as written is not safe to use.** Shown by running it: it lost or corrupted rows without raising an error.
2. **A small hand-written loader passes the same cases.** Shown: it is in this folder. Its tests were written by the same author as the code.
3. **Loader or a repaired dlt pipeline depends on your dataset count and schema drift.** Not tested. Most defects below are in the script's own code and configuration, so they do not rank dlt as a library below hand-written code.

**Assumptions behind the recommendation** (please correct them): a handful of fixed datasets with known columns, files up to a few hundred MB, tens to hundreds of files a day.
It flips if:
- many datasets, or partners adding columns often: a repaired dlt pipeline (schema evolution is built in);
- the team wants managed scheduling, retries and monitoring: ADF or Fabric for file movement, keeping the same procedure;
- files too large to hold in memory: this loader needs batching first.

## Defects reproduced in the proposed script

Method: the script's source, transformer and MERGE procedure, run with dlt 1.33.0 against SQL Server LocalDB 17 on local files.

| # | What happens | Effect |
|---|---|---|
| 1 | A data row with one extra delimiter makes pandas shift the columns: the amount `60.00` became the `order_id` | Silent corruption |
| 2 | Order 1 appears twice (`NEW` 10.50, then `PAID` 11.00): the **first** row is kept | Silent loss of the update |
| 3 | A later file sends `N/A` as the amount: `TRY_CAST` writes NULL over the good 20.00 | Silent data destruction |
| 4 | The process stops after dlt's load and before the MERGE: the rerun finds no new files | Batch never reaches the final table |
| 5 | A file arrives late with an older modification time | Skipped permanently |
| 6 | Blank `order_id` passes `IS NOT NULL` and is inserted as `''` | Junk key |
| 7 | `[sources.s3_source]` and `[sources.sftp_source]` in secrets.toml are not among the sections dlt searches | S3 keys not found |
| 8 | Its `pip install` pulls paramiko 5.1.0; dlt requires `<5` and SFTP fails on `gss_auth` | SFTP does not run |
| 9 | Two headers that map to one column: one is dropped with only a warning | Silent loss |

Also: `@customer_id` is unused, there is no reject table, and Key Vault and Event Hubs are described but not implemented. Defect 7 is about configuration lookup: on the SFTP side, defect 8 stops the run first.

**Throughput note, not a defect:** 200,000 four-column rows took 41 s with dlt's default `insert_values` path (one table, no MERGE, one measurement). A direct `bulkcopy` of the same shape took 0.8 s. dlt's parquet/ADBC path was not tried.

## Claims in the text that do not hold

- `Pranay777777/...` is described as Azure SQL + ADF + Databricks. Its own description says Microsoft Fabric with PySpark and Delta. It has 0 stars.
- `ZeroQuest/data-ingestion` targets PostgreSQL, not SQL Server. It has 0 stars.
- "Community consensus" cites no thread or document. Treat it as general advice, not evidence.

The other repositories exist and are active: dlt (Apache-2.0, ~6.2k stars), sling-cli (GPL-3.0, ~930), datacoolie (MIT, 11).

Worth knowing for a land-in-Blob design: on SQL MI, `BULK INSERT` and `OPENROWSET` read Azure Blob Storage and ADLS Gen2, not S3 or SFTP ([Microsoft Learn](https://learn.microsoft.com/sql/relational-databases/polybase/data-virtualization-guide)).

## Options

| Option | S3 + SFTP | Per-customer delimiter and headers | Evidence here | Verdict |
|---|---|---|---|---|
| This loader (Python + T-SQL) | Yes | Declared per feed | Tested: mocked S3, local SFTP, LocalDB | Recommended under the assumptions above |
| dlt, repaired | Yes | Your code | Only the unrepaired script was run | Choose for many or drifting datasets |
| Sling | Both listed in its README | Not checked | Not run | Worth a spike; check the GPL-3.0 licence |
| ADF / Fabric metadata-driven copy | Built-in connectors | Parameterised datasets | Docs only | Choose for managed operations |
| Pure T-SQL | No | Dynamic SQL | Docs only | Rejected |

## The recommended loader

Files: [loader.py](loader.py), [schema.sql](schema.sql), [test_loader.py](test_loader.py).

- A ledger keyed on customer, path and content hash decides what is new, instead of a timestamp watermark. The same content uploaded again with a later modification time is applied again, so a partner can revert a file.
- A file stays `loading` until the procedure commits, so a rerun redoes it.
- Wrong field count, blank key, unparsable amount and over-long values go to `etl.rejects`.
- A missing or repeated required column fails that file; the others still load.
- A blank value means "no change": it never erases a stored value.
- The last line wins inside a file. Across files, an older source file never overwrites a row written by a newer one, so a retry or late arrival is safe.
- One loader per customer at a time.

**Verified:** 14 end-to-end tests pass; the author's chosen mutations are all caught (this is not full mutation coverage). 200,000 rows loaded and merged in about 5 s on a warm LocalDB. The first run after a restart took 37 s, and one run took 78 s; the procedure was the slow step and the cause is not established.

```powershell
pip install -r poc/s3-sftp-sqlmi-etl/requirements.txt
```

```powershell
pytest poc/s3-sftp-sqlmi-etl/test_loader.py
```

## What was checked how

**Executed:** the script's source, transformer and procedure (LocalDB); this loader and its tests; the secrets-section lookup; Sling and ADF not included.

**Read only:** Microsoft Learn pages for SQL MI and ADF; Sling's README; repository metadata from the GitHub API.

**Not verified:** Azure SQL MI itself, real S3, a real partner SFTP server, Key Vault, Event Hubs, `Authentication=ActiveDirectoryMsi`, concurrent load on many customers, Sling, ADF, a repaired dlt pipeline. Timings are from a local pipe with no network.

## Before production

1. **Check the ordering rule.** "Newer" is the file's modification time at the source (S3 upload time, SFTP mtime). A re-upload of old data, or a bulk copy that resets modification times, counts as newer and is applied again. If that can happen, use a business date from the file instead.
2. **Decide the blank and reject rules** (the `YOUR CALL` comment in `schema.sql`). You may want blank to clear a value, or a file to fail above some reject percentage.
3. **Archive processed files.** Every run downloads every file to hash it.
4. **Large files:** each file is held in memory. Above a few hundred MB, bulk copy in batches.
5. Add Key Vault for the SFTP and AWS secrets, and publish `run()` results to Event Hubs.
6. A file that fails parsing is only in `run()`'s result, not in the database. Log it.
7. **Re-test staging on real MI sizing.** It is a heap because the clustered index timed out on LocalDB. Five 200k-row loads left no space allocated there.
8. **Not built:** delimiter detection (each feed declares its own), LLM header mapping, Key Vault, Event Hubs.

## Open Code Review

Run with the configured free model (nemotron), once on the script and once on this loader.

**Script** (an extract): 4 comments. One relevant (no source dedupe in the MERGE, though dlt dedupes first on this path), one minor (empty column name), two caused by the extraction. It did not find defects 1 to 5.

**Loader:** 7 findings, none accepted as a bug.

| Finding | Why it was not accepted |
|---|---|
| DELETE before bulk copy loses rows (reported four times) | It removes only leftovers of a file that is not yet `promoted`; they are reloaded from the source file. `orders_final` is untouched |
| `sp_getapplock` is never released | The lock owner is the transaction (the default), so `COMMIT` releases it. A test checks from a second connection that no application lock remains after a run |
| SFTP environment variables are not validated | Unset values make authentication fail; unknown hosts are still refused. A clearer error message would help |
| Blank means "no change" | A deliberate rule, listed under "Before production" |

Given these misses and false positives, have a person review `schema.sql` before production.
