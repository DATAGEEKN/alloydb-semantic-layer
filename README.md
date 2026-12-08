# How do I stop a Text-to-SQL agent picking the wrong table?

Real databases collect look-alike tables: a sample someone made once, a daily summary whose `revenue` means something narrower, a per-zone rollup that quietly filters to card payments. A Text-to-SQL agent that sees only table and column names can pick them and return a confident wrong answer.

This repo measures how much a **semantic layer stored in AlloyDB** fixes that. Gemini answers 16 questions about NYC taxi trips (January 2024, about 2.9 million rows) three ways:

| Mode | What the agent sees |
|---|---|
| `schema` | Table and column names and types |
| `comments` | + PostgreSQL table and column comments |
| `semantic` | + comments + business terms and a table guide read from `semantic.*` in AlloyDB |

Each generated query runs read-only, and its result is compared with a hand-written gold query.

## Results

![Text-to-SQL accuracy by mode for gemini-3.5-flash and gemini-3.5-flash-lite](accuracy_by_mode.png)

16 questions × 3 runs per mode, temperature 0, thinking level low, Vertex AI EU endpoint, 1-vCPU AlloyDB Express instance.

| Mode | gemini-3.5-flash | gemini-3.5-flash-lite |
|---|---|---|
| Schema only | 75.0% | 64.6% |
| + comments | 75.0% | 75.0% |
| + semantic layer | **100%** | **100%** |

Why each miss failed (`python analyze.py`):

| Mode | Model | Wrong table | Wrong definition | SQL error |
|---|---|---|---|---|
| Schema only | flash | 6 | 6 | 0 |
| | flash-lite | 6 | 10 | 1 |
| + comments | flash | 3 | 9 | 0 |
| | flash-lite | 3 | 9 | 0 |
| + semantic layer | both | 0 | 0 | 0 |

What the runs show:

- **Only one look-alike actually caught the models out.** `daily_revenue`, which has a column literally called `revenue`, was read for "total revenue" (q02) and "revenue on 15 January" (q03). `trips_sample` and `zone_trip_summary`, whose names say what they are, were never used by either model in any mode.
- **Most misses were wrong business definitions, not wrong tables.** Treating "JFK trips" as trips to or from the JFK zone rather than the JFK flat-fare rate code, averaging tip percentage across cash trips whose tips aren't recorded, and computing it as a ratio of sums rather than an average of per-trip percentages.
- **Comments fixed some answers and broke others.** They fixed q02 (both models) and the JFK questions, because the `rate_code_id` comment names code 2. But with comments, both models switched to summing `fare_amount` for "revenue by borough" (q14), and to a ratio of sums for "average tip percentage for card payments" (q06). From the schema alone, flash had answered q14 and q06 correctly in every run, and flash-lite q14 in every run and q06 in two of three. q03 still read `daily_revenue` even though its comment says "not total revenue". For gemini-3.5-flash the gains and losses cancel out exactly.
- **The semantic layer fixed both kinds of miss**, and didn't over-steer: q04 and q16, where `daily_revenue` *is* the right table, kept using it in every mode.
- **The extra context cost nothing in speed.** Median latency per call was 3.8 s (schema) and 2.6 s (semantic) for flash, and 0.7 s in every mode for flash-lite.

Each miss is listed per question in `python analyze.py`, and every generated query is in `results/text2sql_*.json`.

## Limits

- **16 questions, one dataset.** At temperature 0 the three runs per mode were almost always identical, so treat this as 16 questions, not 48 independent samples.
- **The semantic layer was written alongside the questions.** Every business term the questions use has a concept row. This shows that definitions stored in the database are used when they exist. It doesn't show how a layer copes with questions nobody wrote a concept for; keeping it complete is the real work.
- **Some "wrong definition" answers are defensible readings.** Identifying JFK trips by zone, or a ratio of sums for tip percentage, isn't absurd. The gold queries encode one business's definitions, which is exactly what an agent can't guess.
- **Two scoring quirks to know.** The dataset holds only January 2024, so a query without a date filter still answers "in January 2024" correctly. In q10, gemini-3.5-flash with comments ranked zones by fares instead of total revenue and still matched, because the top five zones are the same either way.
- **gemini-3.8-flash isn't in the results.** On the EU endpoint it took 30 s to several minutes per call at the time of the run, too slow to finish.

## What's in the repo

| File | What it does |
|---|---|
| `sql/lookalikes.sql` | Creates the traps: `trips_sample` (10% sample), `daily_revenue` (revenue = fare only), `zone_trip_summary` (card payments only) |
| `sql/comments.sql` | Table and column comments: PostgreSQL's built-in metadata |
| `sql/semantic_layer.sql` | `semantic.table_guide` (grain, use for, do not use for) and `semantic.concept` (term, synonyms, definition, SQL expression, source table, required filter, notes) |
| `questions.json` | 16 questions with gold SQL and the trap each one tests. q04 and q16 are answered correctly by a look-alike, to check the layer doesn't over-steer |
| `agent.py` | Asks the model every question in every mode (in parallel, resumable), runs and scores the SQL, saves `results/text2sql_<time>.json` |
| `analyze.py` | Accuracy per mode, the per-question grid and why each miss failed; `--chart` draws `accuracy_by_mode.png` |
| `results/` | The two runs above |

## Run it (one evening)

Needs an AlloyDB Express instance with the NYC taxi data from [alloydb-express-analytics](https://github.com/DATAGEEKN/alloydb-express-analytics). The columnar engine isn't needed.

**1. Instance and data (about 20 minutes).** Follow steps 1–3 of that repo's README (variables, cluster and instance, IP allowlist and `DATABASE_URL`), then load the data:

```bash
cd ~/alloydb-express-analytics && source .venv/bin/activate && python load.py
```

**2. Look-alikes, comments and the semantic layer (2 minutes):**

```bash
cd ~/alloydb-semantic-layer
psql "$DATABASE_URL" -f sql/lookalikes.sql
psql "$DATABASE_URL" -f sql/comments.sql
psql "$DATABASE_URL" -f sql/semantic_layer.sql
```

**3. Gemini on Vertex AI:**

```bash
gcloud services enable aiplatform.googleapis.com
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python agent.py --fake                 # checks the harness end to end, no model calls
export VERTEX_LOCATION=eu              # EU multi-region endpoint; or us-central1, global, ...
python agent.py --list-models
GEMINI_MODEL=gemini-3.5-flash python agent.py --repeats 3 --workers 8
```

- `VERTEX_LOCATION=eu` or `us` uses the multi-region endpoint, which keeps processing inside the EU or US. Not every model is served from every location; a 404 means try another.
- `GEMINI_THINKING` sets the thinking level (`minimal`, `low`, `medium`, `high`, or `default` for the model's own). It defaults to `low`.
- Replies are saved to `results/replies_<model>.jsonl` as they arrive, so an interrupted run picks up where it stopped. `--fresh` asks again.
- If the model call fails with a credentials error, run `gcloud auth application-default login`.

**4. Read the results:**

```bash
python analyze.py --chart
```

**5. Clean up:**

```bash
gcloud alloydb clusters delete $CLUSTER_ID --region=$REGION --force --project=$PROJECT_ID
```

## How scoring works

- A result matches when it has the same number of rows as the gold result and every gold row's values appear in a distinct result row. Extra columns are allowed, row order is ignored, and numbers are compared to 2 decimal places.
- The agent is told not to round and to give percentages on a 0–100 scale.
- Generated SQL runs in a read-only transaction with a 60-second timeout.
- A miss is **wrong table** if the query read a look-alike, **SQL error** if it didn't run, and **wrong definition** otherwise.
