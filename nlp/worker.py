"""
What it does for one run:
  1. claims the oldest queued run (two workers never take the same one)
  2. gives every comment in the run's scope a row straight away, empty at first: on the website an
     empty label shows as "not labeled yet"
  3. labels the empty ones in batches with the pipeline's model, prompt and API key (decrypted here);
     a batch that still fails after its retries stays "not labeled yet" and the run moves on
  4. saves each batch to gold with the run_id, and updates progress + heartbeat
  5. stops when everything has been tried, or after RUN_HOURS (default 24), whichever comes first,
     then marks the run completed and publishes the labeler: the results become visible, including
     the comments still "not labeled yet". Starting another run (POST /api/runs/{id}/continue)
     labels only those.
  6. a cancel also stops it and shows what was labeled so far; a rejected API key or model fails the
     run without showing anything
"""
import argparse
import importlib.util
import os
import signal
import socket
import sys
import time
import traceback
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

NLP = Path(__file__).resolve().parent
REPO = NLP.parent
sys.path.insert(0, str(NLP / "stance" / "youtube"))
sys.path.insert(0, str(NLP / "relevance" / "youtube"))
sys.path.insert(0, str(NLP / "shared"))
import stance_v2 as sv  # noqa: E402  prompts rendering, parsing, retries, Throttle, StubClient
from settings_client import SettingsClient  # noqa: E402

STALE_MINUTES = 10
POLL_SECONDS = 15
RUN_HOURS = float(os.getenv("WORKER_RUN_HOURS", "24"))  # a run shows its results after this long at most

# step -> how to label it
STEPS = {
    ("youtube", "stance"): {"field": "stance", "batch": 8, "context": "full",
                            "prompt": NLP / "stance" / "youtube" / "prompts" / "stance_youtube_v2.txt"},
    ("youtube", "sentiment"): {"field": "sentiment", "batch": 8, "context": "full",
                               "prompt": NLP / "sentiment" / "youtube" / "prompts" / "sentiment_youtube_v2.txt"},
}


def _load_sentiment_module():
    path = NLP / "sentiment" / "youtube" / "run_sentiment_full.py"
    spec = importlib.util.spec_from_file_location("run_sentiment_full", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sent = _load_sentiment_module()


def env(name: str) -> str:
    """From the environment, or from backend/.env."""
    value = os.getenv(name)
    if value:
        return value
    path = REPO / "backend" / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith(name + "="):
                return line.split("=", 1)[1].split(" #", 1)[0].strip().strip('"').strip("'")
    raise SystemExit(f"{name} not found: set it as an environment variable or put it in backend/.env")


# ---- database ----------------------------------------------------------------------------------

class DB:
    """One autocommit connection, reconnected once if Supabase drops it during a long run."""

    def __init__(self, url: str):
        import psycopg2
        self.psycopg2, self.url, self.conn = psycopg2, url, None

    def _connect(self):
        from psycopg2.extras import RealDictCursor
        self.conn = self.psycopg2.connect(self.url, cursor_factory=RealDictCursor)
        self.conn.autocommit = True

    def run(self, sql: str, params=None, fetch: str = "all"):
        for attempt in (1, 2):
            try:
                if self.conn is None or self.conn.closed:
                    self._connect()
                with self.conn.cursor() as cur:
                    cur.execute(sql, params or {})
                    if fetch == "all":
                        return cur.fetchall() if cur.description else []
                    if fetch == "one":
                        return cur.fetchone() if cur.description else None
                    return cur.rowcount
            except (self.psycopg2.OperationalError, self.psycopg2.InterfaceError):
                self.conn = None
                if attempt == 2:
                    raise
                time.sleep(5)


def fills_itself(db: DB, schema: str, table: str, column: str) -> bool:
    row = db.run("""select (is_identity = 'YES' or column_default is not null) as fills
                    from information_schema.columns
                    where table_schema = %(s)s and table_name = %(t)s and column_name = %(c)s""",
                 {"s": schema, "t": table, "c": column}, fetch="one")
    return bool(row and row["fills"])


def decrypt(token):
    if not token:
        return None
    from cryptography.fernet import Fernet, InvalidToken
    try:
        return Fernet(env("ENCRYPTION_KEY").encode()).decrypt(token.encode()).decode()
    except InvalidToken:
        raise RuntimeError("The API key can't be decrypted: ENCRYPTION_KEY differs from the one used to save it")


# one run

class Cancelled(Exception):
    pass


class Worker:
    def __init__(self, db: DB, stub: bool):
        self.db, self.stub = db, stub
        self.id = f"{socket.gethostname()}-{uuid.uuid4().hex[:6]}"
        self.label_id_fills = fills_itself(db, "gold", "yt_comment_label", "label_id")
        self.vctx = sv.load_video_context(sv.SHARED / "video_context.csv")

    # queue
    def requeue_stale(self):
        rows = self.db.run(f"""update ops.analysis_run set status = 'queued', worker_id = null
                               where status = 'running'
                                 and heartbeat_at < now() - interval '{STALE_MINUTES} minutes'
                               returning run_id""")
        for r in rows:
            print(f"Run {r['run_id']}: its worker stopped answering, put back in the queue")

    def claim(self):
        return self.db.run("""update ops.analysis_run
                              set status = 'running', worker_id = %(w)s, heartbeat_at = now(),
                                  started_at = coalesce(started_at, now()), error = null
                              where run_id = (select run_id from ops.analysis_run where status = 'queued'
                                              order by queued_at for update skip locked limit 1)
                              returning *""", {"w": self.id}, fetch="one")

    def beat(self, run_id: int, **fields):
        """Heartbeat + progress. Raises Cancelled if the run was cancelled (or taken back)."""
        sets = "".join(f", {k} = %({k})s" for k in fields)
        n = self.db.run(f"""update ops.analysis_run set heartbeat_at = now(){sets}
                            where run_id = %(id)s and status = 'running' and worker_id = %(w)s""",
                        {**fields, "id": run_id, "w": self.id}, fetch="count")
        if n == 0:
            raise Cancelled()

    def finish(self, run_id: int, status: str, error: str = None):
        self.db.run("""update ops.analysis_run set status = %(s)s, finished_at = now(), current_step = null,
                              heartbeat_at = now(), error = %(e)s
                       where run_id = %(id)s and status = 'running' and worker_id = %(w)s""",
                    {"s": status, "e": error, "id": run_id, "w": self.id}, fetch="count")

    def log_errors(self, run_id: int, step: str, items: list, message: str):
        for it in items:
            self.db.run("""insert into ops.run_error (run_id, step, item_ref, message)
                           values (%(r)s, %(s)s, %(i)s, %(m)s)""",
                        {"r": run_id, "s": step, "i": it["cid"], "m": message}, fetch="count")

    # work
    def todo(self, run: dict, labeler_id: int, rel_labeler_id: int, field: str) -> list:
        """Relevant comments in the run's scope that this labeler has no `field` for yet."""
        return self.db.run(f"""
            select r.relevance_id, c.cid, coalesce(nullif(c.text_clean, ''), c.text_raw) as text,
                   coalesce(c.is_reply, false) as is_reply, coalesce(k.target_code, 'UMUM') as target,
                   v.video_id, coalesce(v.title, '') as video_title, coalesce(v.channel, '') as channel
            from silver.yt_relevance r
            join bronze.yt_comment c on c.cid = r.cid
            join bronze.yt_video v on v.video_id = c.video_id
            left join ref.keyword k on k.keyword_id = v.keyword_id
            left join gold.yt_comment_label g on g.relevance_id = r.relevance_id and g.labeler_id = %(lab)s
            where r.labeler_id = %(rel)s and r.is_relevant
              and (%(target)s::text is null or k.target_code = %(target)s)
              and (%(from)s::date is null or (c.published_at at time zone 'Asia/Jakarta')::date >= %(from)s)
              and (%(to)s::date is null or (c.published_at at time zone 'Asia/Jakarta')::date <= %(to)s)
              and g.{field} is null
            order by v.video_id, r.relevance_id""",
                           {"lab": labeler_id, "rel": rel_labeler_id, "target": run["target_code"],
                            "from": run["date_from"], "to": run["date_to"]})

    def items(self, rows: list) -> list:
        """The item dicts the existing prompt code expects; 'i' is a small number per item."""
        out = []
        for i, r in enumerate(rows):
            v = self.vctx.get(r["video_id"], {})
            out.append({"i": i, "cid": r["cid"], "relevance_id": r["relevance_id"],
                        "text": " ".join(str(r["text"] or "").split())[:600], "is_reply": bool(r["is_reply"]),
                        "target": r["target"], "video_id": r["video_id"],
                        "title": v.get("title") or r["video_title"], "channel": v.get("channel") or r["channel"],
                        "desc": v.get("desc", ""), "tags": v.get("tags", "")})
        return out

    def _values_insert(self, sql: str, rows: list, template: str):
        from psycopg2.extras import execute_values
        for attempt in (1, 2):
            try:
                if self.db.conn is None or self.db.conn.closed:
                    self.db._connect()
                with self.db.conn.cursor() as cur:
                    execute_values(cur, sql, rows, template=template, page_size=1000)
                return len(rows)
            except (self.db.psycopg2.OperationalError, self.db.psycopg2.InterfaceError):
                self.db.conn = None
                if attempt == 2:
                    raise
                time.sleep(5)

    def _ids(self):
        if self.label_id_fills:
            return "", ""
        return "label_id, ", "(select coalesce(max(label_id), 0) from gold.yt_comment_label) + row_number() over (), "

    def placeholders(self, run_id: int, labeler_id: int, relevance_ids: list) -> int:
        """An empty row for every comment in scope that has none yet: shown as 'not labeled yet'."""
        if not relevance_ids:
            return 0
        id_col, id_val = self._ids()
        sql = f"""insert into gold.yt_comment_label ({id_col}relevance_id, labeler_id, run_id)
                  select {id_val}v.relevance_id, {int(labeler_id)}, {int(run_id)}
                  from (values %s) as v(relevance_id)
                  on conflict (relevance_id, labeler_id) do nothing"""
        return self._values_insert(sql, [(r,) for r in relevance_ids], "(%s::bigint)")

    def save(self, run_id: int, labeler_id: int, field: str, batch: list, got: dict) -> int:
        rows = []
        for it in batch:
            if it["i"] not in got:
                continue
            value = got[it["i"]]
            label, reason = (value[0], value[2]) if field == "stance" else (value[0], value[1])
            rows.append((it["relevance_id"], label.lower(), reason or None))
        if not rows:
            return 0
        id_col, id_val = self._ids()
        sql = f"""insert into gold.yt_comment_label ({id_col}relevance_id, labeler_id, {field}, run_id, reason)
                  select {id_val}v.relevance_id, {int(labeler_id)}, v.label, {int(run_id)}, v.reason
                  from (values %s) as v(relevance_id, label, reason)
                  on conflict (relevance_id, labeler_id) do update
                  set {field} = excluded.{field}, run_id = excluded.run_id,
                      reason = coalesce(gold.yt_comment_label.reason, excluded.reason)"""
        return self._values_insert(sql, rows, "(%s::bigint, %s, %s)")

    def publish(self, labeler_id: int):
        self.db.run("update ref.labeler set published_at = coalesce(published_at, now()) where labeler_id = %(l)s",
                    {"l": labeler_id}, fetch="count")

    def process(self, run: dict):
        rid = run["run_id"]
        p = self.db.run("""select p.*, c.provider, c.base_url, c.api_key_encrypted, c.rpm_limit, c.tpm_limit
                           from ref.pipeline p left join ref.api_credential c using (credential_id)
                           where p.pipeline_id = %(p)s""", {"p": run["pipeline_id"]}, fetch="one")
        steps = self.db.run("""select s.source, s.task, s.step_order, pr.template
                               from ref.pipeline_step s left join ref.prompt pr using (prompt_id)
                               where s.pipeline_id = %(p)s order by s.step_order, s.source, s.task""",
                            {"p": run["pipeline_id"]})
        steps = [s for s in steps if run["sources"] in ("both", s["source"])]
        unsupported = [f"{s['source']}:{s['task']}" for s in steps if (s["source"], s["task"]) not in STEPS]
        if not steps:
            return self.finish(rid, "failed", "This pipeline has no steps for the run's sources")
        if unsupported:
            return self.finish(rid, "failed", "Step(s) not supported by the worker yet: " + ", ".join(unsupported))
        if not p["relevance_from_labeler_id"]:
            return self.finish(rid, "failed", "YouTube labeling needs relevance: set relevance_from on the pipeline")

        if self.stub:
            client, throttle = sv.StubClient(), sv.Throttle(10 ** 6, 10 ** 9, 0.0)
            sv.SLEEP_SCALE = 0.0
        else:
            key = decrypt(p["api_key_encrypted"])
            if not key:
                return self.finish(rid, "failed", "The pipeline's credential has no API key")
            cfg = {"provider": p["provider"], "base_url": p["base_url"], "api_key": key,
                   "model_id": p["model_id"], "temperature": float(p["temperature"] or 0)}
            client = SettingsClient(cfg, fatal_error=sv.FatalAPIError, json_mode=True)
            throttle = sv.Throttle(p["rpm_limit"] or 25, p["tpm_limit"] or 13000, 2.0)

        plan = []
        for s in steps:
            spec = STEPS[(s["source"], s["task"])]
            rows = self.todo(run, p["labeler_id"], p["relevance_from_labeler_id"], spec["field"])
            template = s["template"] or spec["prompt"].read_text(encoding="utf-8")
            plan.append((s, spec, template, self.items(rows)))
        remaining = sum(len(x[3]) for x in plan)
        made = self.placeholders(rid, p["labeler_id"], sorted({it["relevance_id"] for x in plan for it in x[3]}))
        deadline = run["started_at"] + timedelta(hours=RUN_HOURS)
        print(f"Run {rid} ({p['name']}, {p['model_id']}): {remaining} labels to make for {made} comments "
              f"(empty ones show as 'not labeled yet'); results show by "
              f"{deadline.astimezone():%Y-%m-%d %H:%M} at the latest")
        done = run["done_items"] or 0
        failed, timed_out = 0, False
        try:
            self.beat(rid, total_items=done + remaining, failed_items=0)
            for s, spec, template, items in plan:
                step = f"{s['source']}:{s['task']}"
                size = p["batch_size"] or spec["batch"]
                batches = sv.make_batches(items, size)
                self.beat(rid, current_step=step)
                for n, batch in enumerate(batches, 1):
                    if datetime.now(timezone.utc) >= deadline:
                        timed_out = True
                        break
                    self.beat(rid)  # also notices a cancel before spending a call
                    if spec["field"] == "stance":
                        got, errs = sv.classify_batch(client, throttle, template, spec["context"], batch, 6,
                                                      f"{step} b{n}")
                    else:
                        got, errs = sent.classify_batch(client, throttle, template, spec["context"], batch, 6,
                                                        f"{step} b{n}")
                    saved = self.save(rid, p["labeler_id"], spec["field"], batch, got)
                    missed = [it for it in batch if it["i"] not in got]
                    if missed:
                        self.log_errors(rid, step, missed, "no readable answer after retries")
                    done += saved
                    failed += len(missed)
                    self.beat(rid, done_items=done, failed_items=failed)
                    print(f"  {step} batch {n}/{len(batches)}: {saved}/{len(batch)} saved")
                if timed_out:
                    break
        except Cancelled:
            row = self.db.run("select status from ops.analysis_run where run_id = %(id)s", {"id": rid}, fetch="one")
            if row and row["status"] == "cancelled":  # the user stopped it: show what we have
                not_labeled = (run["done_items"] or 0) + remaining - done
                self.db.run("""update ops.analysis_run set done_items = %(d)s, failed_items = %(n)s,
                                      current_step = null, heartbeat_at = now()
                               where run_id = %(id)s and status = 'cancelled'""",
                            {"d": done, "n": not_labeled, "id": rid}, fetch="count")
                self.publish(p["labeler_id"])
                print(f"Run {rid} was cancelled: stopped, {done} labels so far are now visible")
                return
            raise  # taken back by the queue (this worker was too slow): the next worker continues it

        not_labeled = (run["done_items"] or 0) + remaining - done
        note = None
        if not_labeled:
            why = f"time limit of {RUN_HOURS:g} hours reached" if timed_out else "no readable answer after retries"
            note = (f"{not_labeled} labels not labeled yet ({why}). "
                    f"Continue labeling (POST /api/runs/{rid}/continue) to label only those.")
        self.beat(rid, failed_items=not_labeled)
        self.finish(rid, "completed", note)
        self.publish(p["labeler_id"])
        print(f"Run {rid} completed: {done} labeled, {not_labeled} not labeled yet. Results are now visible.")

    def handle(self, run: dict):
        self.current = run["run_id"]
        try:
            self.process(run)
        except Cancelled:
            print(f"Run {run['run_id']} was taken back by the queue; another worker will continue it")
        except sv.FatalAPIError as e:
            self.finish(run["run_id"], "failed", f"The model provider refused the key or model: {str(e)[:300]}")
            print(f"Run {run['run_id']} failed: {e}")
        except Exception as e:
            self.finish(run["run_id"], "failed", f"{type(e).__name__}: {str(e)[:300]}")
            traceback.print_exc()
        except KeyboardInterrupt:
            self.release()  # Ctrl+C mid-run: hand the run back before stopping
            raise
        self.current = None

    def release(self):
        """Ctrl+C during a run: put it straight back in the queue (finished batches stay saved)."""
        rid, self.current = getattr(self, "current", None), None
        if rid:
            self.db.run("""update ops.analysis_run set status = 'queued', worker_id = null
                           where run_id = %(id)s and status = 'running' and worker_id = %(w)s""",
                        {"id": rid, "w": self.id}, fetch="count")
            self.released = rid
        return getattr(self, "released", None)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--once", action="store_true", help="do at most one run, then exit")
    ap.add_argument("--stub", action="store_true", help="fake model, no API calls (for testing)")
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    db_url = env("DATABASE_URL")
    if args.stub:
        from urllib.parse import urlparse
        if urlparse(db_url).hostname not in ("localhost", "127.0.0.1", "::1"):
            raise SystemExit("--stub writes fake labels: refusing a non-local DATABASE_URL")
    db = DB(db_url)
    w = Worker(db, args.stub)
    print(f"Worker {w.id} started{' (stub model)' if args.stub else ''}. Ctrl+C to stop.")
    stop = {"now": False}
    signal.signal(signal.SIGTERM, lambda *_: stop.update(now=True))
    try:
        while not stop["now"]:
            w.requeue_stale()
            run = w.claim()
            if run:
                print(f"Claimed run {run['run_id']}")
                w.handle(run)
                if args.once:
                    break
                continue
            if args.once:
                print("No queued runs.")
                break
            time.sleep(POLL_SECONDS)
    except KeyboardInterrupt:
        rid = w.release()
        print(f"\nStopped." + (f" Run {rid} is back in the queue and will continue where it left off." if rid else ""))


if __name__ == "__main__":
    main()