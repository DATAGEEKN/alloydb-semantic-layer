"""Text-to-SQL on AlloyDB: does a semantic layer stop the agent picking the wrong table?

Each question is answered three ways, with the same model and prompt rules:
  schema    table and column names and types only
  comments  + PostgreSQL table and column comments
  semantic  + comments + the semantic layer read from semantic.* in AlloyDB

The generated SQL runs read-only; its result is compared with the gold SQL's result.

    python agent.py --list-models
    GEMINI_MODEL=<model> python agent.py --repeats 3 --workers 8
    python agent.py --fake      # no model: checks the harness end to end
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parent
TABLES = ["yellow_trips", "taxi_zones", "daily_revenue", "trips_sample", "zone_trip_summary"]
LOOKALIKES = {"daily_revenue", "trips_sample", "zone_trip_summary"}
MODES = ["schema", "comments", "semantic"]

SYSTEM = (
    "You write one PostgreSQL query that answers the user's question about NYC taxi data.\n"
    "Rules: use only the tables and columns listed; return only the SQL in a ```sql block; "
    "do not round results; express percentages on a 0-100 scale."
)


# ---------- context the agent sees ----------

def schema_text(conn: psycopg.Connection, with_comments: bool) -> str:
    rows = conn.execute(
        """
        SELECT c.table_name, c.column_name, c.data_type,
               col_description(format('%%I.%%I', c.table_schema, c.table_name)::regclass, c.ordinal_position),
               obj_description(format('%%I.%%I', c.table_schema, c.table_name)::regclass, 'pg_class')
        FROM information_schema.columns c
        WHERE c.table_schema = 'public' AND c.table_name = ANY(%s)
        ORDER BY array_position(%s, c.table_name::text), c.ordinal_position
        """,
        (TABLES, TABLES),
    ).fetchall()
    out, current = [], None
    for table, col, dtype, col_comment, tbl_comment in rows:
        if table != current:
            current = table
            out.append(f"\nTABLE {table}" + (f"  -- {tbl_comment}" if with_comments and tbl_comment else ""))
        out.append(f"  {col} {dtype}" + (f"  -- {col_comment}" if with_comments and col_comment else ""))
    return "\n".join(out).strip()


def semantic_text(conn: psycopg.Connection) -> str:
    guide = conn.execute(
        "SELECT table_name, grain, use_for, do_not_use_for FROM semantic.table_guide ORDER BY table_name"
    ).fetchall()
    concepts = conn.execute(
        "SELECT term, synonyms, definition, sql_expression, source_table, required_filter, notes "
        "FROM semantic.concept ORDER BY term"
    ).fetchall()
    lines = ["TABLE GUIDE"]
    for t, grain, use_for, avoid in guide:
        lines.append(f"- {t} ({grain}): use for {use_for}." + (f" Do NOT use for {avoid}." if avoid else ""))
    lines.append("\nBUSINESS TERMS")
    for term, syn, definition, expr, src, flt, notes in concepts:
        s = f"- {term}"
        if syn:
            s += f" (also: {', '.join(syn)})"
        s += f": {definition} SQL: {expr} FROM {src}"
        if flt:
            s += f" WHERE {flt}"
        if notes:
            s += f". {notes}"
        lines.append(s)
    return "\n".join(lines)


def build_contexts(conn: psycopg.Connection) -> dict[str, str]:
    plain = schema_text(conn, with_comments=False)
    commented = schema_text(conn, with_comments=True)
    return {
        "schema": f"SCHEMA\n{plain}",
        "comments": f"SCHEMA\n{commented}",
        "semantic": f"SCHEMA\n{commented}\n\nSEMANTIC LAYER\n{semantic_text(conn)}",
    }


# ---------- model ----------

def gemini_client():
    from google import genai  # type: ignore

    project = os.environ.get("PROJECT_ID") or sys.exit("Set PROJECT_ID (it's in ~/express.env)")
    from google.genai import types  # type: ignore

    location = os.environ.get("VERTEX_LOCATION", "us-central1")
    opts = {"timeout": 300_000}  # ms; a hung call fails and is retried instead of stalling the run
    if location in ("eu", "us"):  # multi-region endpoints keep processing inside the EU / US
        opts["base_url"] = f"https://aiplatform.{location}.rep.googleapis.com"
    return genai.Client(vertexai=True, project=project, location=location,
                        http_options=types.HttpOptions(**opts))


def make_model(fake: bool, questions: list[dict]):
    if fake:
        gold = {q["question"]: q["gold_sql"] for q in questions}

        def ask(_system: str, user: str, mode: str) -> str:
            question = user.rsplit("QUESTION\n", 1)[-1].strip()
            sql = gold[question]
            if mode == "schema":  # pretend the schema-only agent falls for the look-alikes
                sql = sql.replace("sum(total_amount) FROM yellow_trips", "sum(revenue) FROM daily_revenue")
            return f"```sql\n{sql}\n```"

        return ask, "fake"

    from google.genai import types  # type: ignore

    model = os.environ.get("GEMINI_MODEL") or sys.exit(
        "Set GEMINI_MODEL. Run `python agent.py --list-models` to see the names available to you."
    )
    client = gemini_client()
    thinking = os.environ.get("GEMINI_THINKING", "low").lower()  # minimal|low|medium|high|default
    config = {"system_instruction": None, "temperature": 0}
    if thinking != "default":
        config["thinking_config"] = types.ThinkingConfig(thinking_level=thinking.upper())

    def ask(system: str, user: str, _mode: str) -> str:
        for attempt in range(4):
            try:
                r = client.models.generate_content(
                    model=model, contents=user,
                    config=types.GenerateContentConfig(**{**config, "system_instruction": system}),
                )
                return r.text or ""
            except Exception as exc:  # rate limits, transient errors
                if attempt == 3:
                    raise
                wait = 5 * (attempt + 1)
                print(f"    model call failed ({type(exc).__name__}: {str(exc)[:80]}); retrying in {wait}s")
                time.sleep(wait)
        return ""

    return ask, f"{model}@thinking-{thinking}"


def list_models() -> None:
    client = gemini_client()
    for m in client.models.list():
        name = getattr(m, "name", "").split("/")[-1]
        if "gemini" in name.lower():
            print(name)


# ---------- running and scoring ----------

def extract_sql(text: str) -> str:
    m = re.search(r"```(?:sql)?\s*(.*?)```", text, re.S | re.I)
    return (m.group(1) if m else text).strip().rstrip(";")


def tables_used(sql: str) -> set[str]:
    names = re.findall(r"\b(?:from|join)\s+([\"\w.]+)", sql, re.I)
    return {n.strip('"').split(".")[-1].strip('"').lower() for n in names}


def norm(v) -> str:
    if v is None:
        return "null"
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, (int, float, Decimal)):
        x = round(float(v), 2)
        return f"{0.0 if x == 0 else x:.2f}"
    if isinstance(v, datetime):
        return v.date().isoformat() if (v.hour, v.minute, v.second) == (0, 0, 0) else v.isoformat()
    if isinstance(v, date):
        return v.isoformat()
    return str(v).strip().lower()


def matches(gold_rows: list[tuple], got_rows: list[tuple]) -> bool:
    """Same number of rows, and each gold row's values appear in a distinct result row.
    Extra columns in the agent's result are allowed; row order is ignored."""
    if len(gold_rows) != len(got_rows):
        return False
    pool = [Counter(norm(v) for v in r) for r in got_rows]
    for g in gold_rows:
        need = Counter(norm(v) for v in g)
        hit = next((i for i, c in enumerate(pool) if not (need - c)), None)
        if hit is None:
            return False
        pool.pop(hit)
    return True


def run_sql(conn: psycopg.Connection, sql: str) -> tuple[list[tuple] | None, str | None]:
    try:
        with conn.transaction():
            conn.execute("SET TRANSACTION READ ONLY")
            return conn.execute(sql).fetchall(), None
    except psycopg.Error as exc:
        return None, str(exc).splitlines()[0][:200]


def collect_replies(ask, model_name: str, questions: list[dict], modes: list[str], repeats: int,
                    contexts: dict[str, str], workers: int, fresh: bool) -> dict:
    """Ask the model every (question, mode, repeat) in parallel. Replies are appended to
    results/replies_<model>.jsonl as they arrive, so an interrupted run resumes where it stopped."""
    saved = ROOT / "results" / f"replies_{re.sub(r'[^\w.-]', '_', model_name)}.jsonl"
    saved.parent.mkdir(exist_ok=True)
    keep = model_name != "fake"
    replies = {}
    if keep and saved.exists() and not fresh:
        for line in saved.read_text().splitlines():
            if line.strip():
                d = json.loads(line)
                replies[(d["question_id"], d["mode"], d["repeat"])] = d
    jobs = [(q, m, r) for q in questions for m in modes for r in range(repeats)
            if (q["id"], m, r) not in replies]
    if replies:
        print(f"reusing {len(replies)} saved replies from {saved.relative_to(ROOT)}")
    print(f"asking the model {len(jobs)} times with {workers} workers")

    def work(job):
        q, m, r = job
        t0 = time.perf_counter()
        reply = ask(SYSTEM, f"{contexts[m]}\n\nQUESTION\n{q['question']}", m)
        return {"question_id": q["id"], "mode": m, "repeat": r, "reply": reply,
                "latency_s": round(time.perf_counter() - t0, 2)}

    lock = threading.Lock()
    with ThreadPoolExecutor(max_workers=workers) as ex, \
            (saved.open("w" if fresh else "a") if keep else open(os.devnull, "w")) as f:
        futures = [ex.submit(work, j) for j in jobs]
        for n, fut in enumerate(as_completed(futures), 1):
            d = fut.result()
            with lock:
                replies[(d["question_id"], d["mode"], d["repeat"])] = d
                f.write(json.dumps(d) + "\n")
                f.flush()
            print(f"  [{n}/{len(jobs)}] {d['question_id']} {d['mode']:<8} r{d['repeat']}  {d['latency_s']}s")
    return replies


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--repeats", type=int, default=3)
    p.add_argument("--modes", default=",".join(MODES))
    p.add_argument("--fake", action="store_true", help="no model calls; exercises the harness")
    p.add_argument("--list-models", action="store_true")
    p.add_argument("--workers", type=int, default=8, help="parallel model calls")
    p.add_argument("--fresh", action="store_true", help="ignore saved replies and ask again")
    a = p.parse_args()
    sys.stdout.reconfigure(line_buffering=True)  # progress shows live even when redirected to a file
    if a.list_models:
        list_models()
        return

    dsn = os.environ.get("DATABASE_URL") or sys.exit("Set DATABASE_URL first: source ~/express.env")
    questions = json.loads((ROOT / "questions.json").read_text())
    modes = [m for m in a.modes.split(",") if m in MODES]
    ask, model_name = make_model(a.fake, questions)

    records = []
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute("SET statement_timeout = '60s'")
        contexts = build_contexts(conn)
        gold = {}
        for q in questions:
            rows, err = run_sql(conn, q["gold_sql"])
            if err:
                sys.exit(f"Gold SQL for {q['id']} failed: {err}")
            gold[q["id"]] = rows

        print(f"model={model_name} questions={len(questions)} modes={','.join(modes)} repeats={a.repeats}")
        replies = collect_replies(ask, model_name, questions, modes, a.repeats, contexts, a.workers, a.fresh)
        print("running the generated SQL")
        for q in questions:
            line = [f"{q['id']}"]
            for mode in modes:
                ok_count = 0
                for r in range(a.repeats):
                    got = replies[(q["id"], mode, r)]
                    latency = got["latency_s"]
                    sql = extract_sql(got["reply"])
                    rows, err = run_sql(conn, sql)
                    ok = err is None and matches(gold[q["id"]], rows or [])
                    used = sorted(tables_used(sql))
                    ok_count += ok
                    records.append({
                        "question_id": q["id"], "question": q["question"], "mode": mode, "repeat": r,
                        "correct": ok, "error": err, "sql": sql, "tables": used,
                        "used_lookalike": bool(LOOKALIKES & set(used)), "latency_s": round(latency, 2),
                    })
                line.append(f"{mode} {ok_count}/{a.repeats}")
            print("  " + "  ".join(line))

    print("\nmode       correct   used a look-alike   SQL errors")
    summary = {}
    for mode in modes:
        rs = [r for r in records if r["mode"] == mode]
        acc = sum(r["correct"] for r in rs) / len(rs) * 100
        look = sum(r["used_lookalike"] for r in rs) / len(rs) * 100
        errs = sum(r["error"] is not None for r in rs)
        summary[mode] = {"accuracy_pct": round(acc, 1), "lookalike_pct": round(look, 1), "sql_errors": errs}
        print(f"{mode:<10} {acc:6.1f}%   {look:15.1f}%   {errs:10d}")

    out = ROOT / "results"
    out.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = out / f"text2sql_{stamp}.json"
    path.write_text(json.dumps({"model": model_name, "repeats": a.repeats, "summary": summary,
                                "records": records}, indent=2, default=str))
    print(f"\nwrote {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
