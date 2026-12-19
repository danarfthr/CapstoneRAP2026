"""Pipelines and background analysis runs (ERD v2, phase 2a).

A pipeline = one model setup (model, temperature, prompts per step) that writes its labels under
its own labeler. A run = one background job for a pipeline, queued here and processed later by
the worker (phase 3). Results stay hidden until the run completes (ref.labeler.published_at).

Reading is open; every change needs the X-Admin-Token header (require_admin in main.py).
Included at the bottom of main.py with app.include_router(router).
"""
from datetime import date
from typing import List, Literal, Optional

import psycopg2
import psycopg2.errors
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, model_validator

from auth import require_admin
from db import query, transaction

router = APIRouter()

SOURCES = Literal["youtube", "news"]
TASKS = Literal["relevance", "stance", "sentiment", "actor_stance"]
# which tasks exist for which source (news has actor stance, YouTube has stance + sentiment)
VALID_STEPS = {("youtube", "relevance"), ("youtube", "stance"), ("youtube", "sentiment"),
               ("news", "relevance"), ("news", "actor_stance")}
OPEN = ("queued", "running")
STALE_MINUTES = 10  # a running run whose heartbeat is older than this has probably lost its worker


class StepIn(BaseModel):
    source: SOURCES
    task: TASKS
    prompt_id: Optional[int] = None  # a ref.prompt row; empty until prompts are loaded


class PipelineIn(BaseModel):
    name: str = Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9 ._+-]+$")
    model_id: str = Field(min_length=1, max_length=200)
    temperature: float = Field(0, ge=0, le=2)
    batch_size: Optional[int] = Field(None, gt=0, le=500)
    credential_id: Optional[int] = None
    relevance_from: Optional[str] = Field(None, description="labeler whose relevance results to reuse")
    steps: List[StepIn] = Field(min_length=1)


class PipelineUpdate(BaseModel):
    """credential_id and status can change any time. model_id, temperature and batch_size only
    while the pipeline has never run (changing them later would mix two setups under one labeler)."""
    credential_id: Optional[int] = None
    status: Optional[Literal["active", "archived"]] = None
    model_id: Optional[str] = Field(None, min_length=1, max_length=200)
    temperature: Optional[float] = Field(None, ge=0, le=2)
    batch_size: Optional[int] = Field(None, gt=0, le=500)


class RunIn(BaseModel):
    sources: Literal["youtube", "news", "both"] = "both"
    target_code: Optional[Literal["PLTU", "PLTN", "UMUM"]] = None  # empty = all topics
    date_from: Optional[date] = None
    date_to: Optional[date] = None

    @model_validator(mode="after")
    def dates_in_order(self):
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("date_from must be on or before date_to")
        return self


def _id_cols(cur, schema: str, table: str, column: str):
    """('', '') when the id column fills itself; otherwise SQL that picks the next free number."""
    cur.execute("""select (is_identity = 'YES' or column_default is not null) as fills
                   from information_schema.columns
                   where table_schema = %s and table_name = %s and column_name = %s""", (schema, table, column))
    row = cur.fetchone()
    if row and row["fills"]:
        return "", ""
    cur.execute(f"LOCK TABLE {schema}.{table} IN EXCLUSIVE MODE")
    return f"{column}, ", f"(select coalesce(max({column}), 0) + 1 from {schema}.{table}), "


PIPELINE_SQL = """
    select p.pipeline_id, p.name, p.model_id, p.temperature, p.batch_size, p.status, p.created_at,
           l.name as labeler, l.published_at, r.name as relevance_from,
           p.credential_id, c.name as credential_name, c.provider,
           coalesce((select json_agg(json_build_object('source', s.source, 'task', s.task,
                                                       'prompt_id', s.prompt_id, 'step_order', s.step_order)
                                     order by s.step_order, s.source)
                     from ref.pipeline_step s where s.pipeline_id = p.pipeline_id), '[]') as steps,
           (select row_to_json(x) from (
              select a.run_id, a.status, a.done_items, a.total_items, a.queued_at, a.finished_at
              from ops.analysis_run a where a.pipeline_id = p.pipeline_id
              order by a.run_id desc limit 1) x) as latest_run
    from ref.pipeline p
    join ref.labeler l on l.labeler_id = p.labeler_id
    left join ref.labeler r on r.labeler_id = p.relevance_from_labeler_id
    left join ref.api_credential c on c.credential_id = p.credential_id"""

RUN_SQL = """
    select a.run_id, a.pipeline_id, p.name as pipeline, l.name as labeler, a.requested_by,
           a.sources, a.target_code, a.date_from, a.date_to, a.status, a.current_step,
           a.total_items, a.done_items, a.failed_items,
           case when a.status in ('completed', 'cancelled') then a.failed_items end as not_labeled,
           case when a.total_items > 0 then round(100.0 * a.done_items / a.total_items, 1) end as progress_pct,
           a.worker_id, a.queued_at, a.started_at, a.heartbeat_at, a.finished_at, a.error,
           (a.status = 'running' and a.heartbeat_at < now() - make_interval(mins => %(stale)s)) as stale
    from ops.analysis_run a
    join ref.pipeline p on p.pipeline_id = a.pipeline_id
    join ref.labeler l on l.labeler_id = p.labeler_id"""


def _pipeline(pipeline_id: int) -> dict:
    rows = query(PIPELINE_SQL + " where p.pipeline_id = %(id)s", {"id": pipeline_id})
    if not rows:
        raise HTTPException(status_code=404, detail="Pipeline not found")
    return rows[0]


def _run(run_id: int) -> dict:
    rows = query(RUN_SQL + " where a.run_id = %(id)s", {"id": run_id, "stale": STALE_MINUTES})
    if not rows:
        raise HTTPException(status_code=404, detail="Run not found")
    return rows[0]


# ---- pipelines -------------------------------------------------------------------------------

@router.get("/api/pipelines")
def list_pipelines(include_archived: bool = Query(False)):
    """Every pipeline with its labeler, steps, credential and latest run."""
    where = "" if include_archived else " where p.status = 'active'"
    return query(PIPELINE_SQL + where + " order by p.pipeline_id")


@router.get("/api/pipelines/{pipeline_id}")
def get_pipeline(pipeline_id: int):
    return _pipeline(pipeline_id)


@router.post("/api/pipelines", dependencies=[Depends(require_admin)], status_code=201)
def create_pipeline(body: PipelineIn):
    """Create a pipeline and its labeler (hidden until a run completes)."""
    steps = [(s.source, s.task) for s in body.steps]
    bad = [f"{s}:{t}" for s, t in steps if (s, t) not in VALID_STEPS]
    if bad:
        raise HTTPException(status_code=400, detail=f"Not a valid step: {', '.join(bad)} "
                            "(YouTube: relevance, stance, sentiment; news: relevance, actor_stance)")
    if len(set(steps)) != len(steps):
        raise HTTPException(status_code=400, detail="The same step is listed twice")
    has_relevance = {s for s, t in steps if t == "relevance"}
    if body.relevance_from and has_relevance:
        raise HTTPException(status_code=400, detail="Either reuse relevance (relevance_from) or run a relevance "
                            "step, not both")
    if not body.relevance_from:
        missing = sorted({s for s, t in steps if t != "relevance"} - has_relevance)
        if missing:
            raise HTTPException(status_code=400, detail=f"{', '.join(missing)}: labeling needs relevance first. "
                                "Add a relevance step for it, or set relevance_from to reuse another labeler's")

    try:
        with transaction() as cur:
            rel_id = None
            if body.relevance_from:
                cur.execute("select labeler_id, published_at from ref.labeler where name = %(n)s",
                            {"n": body.relevance_from})
                row = cur.fetchone()
                if not row:
                    raise HTTPException(status_code=400, detail=f"Unknown labeler: {body.relevance_from}")
                if row["published_at"] is None:
                    raise HTTPException(status_code=400, detail=f"Relevance labeler '{body.relevance_from}' is not published yet")
                rel_id = row["labeler_id"]
                needed = sorted({s for s, t in steps if t != "relevance"})
                missing = []
                for source in needed:
                    table = "silver.yt_relevance" if source == "youtube" else "silver.news_relevance"
                    cur.execute(f"select 1 from {table} where labeler_id = %(id)s limit 1", {"id": rel_id})
                    if not cur.fetchone():
                        missing.append(source)
                if missing:
                    raise HTTPException(status_code=400, detail=f"Relevance labeler '{body.relevance_from}' has no "
                                        f"relevance results for: {', '.join(missing)}")
            prompted = [s for s in body.steps if s.prompt_id is not None]
            if prompted:
                cur.execute("select prompt_id, source, task from ref.prompt where prompt_id = any(%(ids)s)",
                            {"ids": [s.prompt_id for s in prompted]})
                prompts = {r["prompt_id"]: r for r in cur.fetchall()}
                for s in prompted:
                    p = prompts.get(s.prompt_id)
                    if not p:
                        raise HTTPException(status_code=400, detail=f"Unknown prompt_id: {s.prompt_id}")
                    if p["source"] != s.source or p["task"] != s.task:
                        raise HTTPException(status_code=400, detail=f"prompt_id {s.prompt_id} is for "
                                            f"{p['source']}:{p['task']}, not {s.source}:{s.task}")
            provider = None
            if body.credential_id is not None:
                cur.execute("select provider from ref.api_credential where credential_id = %(c)s",
                            {"c": body.credential_id})
                row = cur.fetchone()
                if not row:
                    raise HTTPException(status_code=400, detail="Unknown credential_id")
                provider = row["provider"]

            # the pipeline's own labeler, named after it, hidden (published_at stays null)
            tasks = {t for _, t in steps}
            only = next(iter(tasks)) if len(tasks) == 1 else None
            labeler_task = only if only in ("relevance", "stance", "sentiment") else "multi"
            c, v = _id_cols(cur, "ref", "labeler", "labeler_id")
            cur.execute(f"""insert into ref.labeler ({c}labeler_type, name, provider, task, temperature, notes)
                            select {v}'model', %(name)s, %(provider)s, %(task)s, %(temp)s, %(notes)s
                            returning labeler_id""",
                        {"name": body.name, "provider": provider, "task": labeler_task,
                         "temp": body.temperature,
                         "notes": f"Pipeline '{body.name}': {body.model_id}, steps "
                                  + ", ".join(f"{s}:{t}" for s, t in steps)})
            labeler_id = cur.fetchone()["labeler_id"]

            cur.execute("""insert into ref.pipeline (name, credential_id, labeler_id, relevance_from_labeler_id,
                                                     model_id, temperature, batch_size)
                           values (%(name)s, %(cred)s, %(lab)s, %(rel)s, %(model)s, %(temp)s, %(batch)s)
                           returning pipeline_id""",
                        {"name": body.name, "cred": body.credential_id, "lab": labeler_id, "rel": rel_id,
                         "model": body.model_id, "temp": body.temperature, "batch": body.batch_size})
            pipeline_id = cur.fetchone()["pipeline_id"]

            # relevance runs first, then the labeling steps in request order
            ordered = sorted(body.steps, key=lambda s: s.task != "relevance")
            for order, s in enumerate(ordered, start=1):
                cur.execute("""insert into ref.pipeline_step (pipeline_id, source, task, prompt_id, step_order)
                               values (%(p)s, %(s)s, %(t)s, %(prompt)s, %(o)s)""",
                            {"p": pipeline_id, "s": s.source, "t": s.task, "prompt": s.prompt_id,
                             "o": order})
    except psycopg2.errors.UniqueViolation as e:
        constraint = e.diag.constraint_name or ""
        if constraint == "labeler_name_key":
            detail = f"A labeler named '{body.name}' already exists"
        elif constraint == "pipeline_name_key":
            detail = f"A pipeline named '{body.name}' already exists"
        elif constraint == "pipeline_step_pkey":
            detail = "The same step is listed twice"
        else:
            detail = "A database conflict stopped this pipeline from being created"
        raise HTTPException(status_code=409, detail=detail)
    except psycopg2.errors.ForeignKeyViolation:
        raise HTTPException(status_code=400, detail="A prompt_id does not exist")
    return _pipeline(pipeline_id)


@router.put("/api/pipelines/{pipeline_id}", dependencies=[Depends(require_admin)])
def update_pipeline(pipeline_id: int, body: PipelineUpdate):
    values = body.model_dump(exclude_unset=True)
    if not values:
        raise HTTPException(status_code=400, detail="Nothing to change")
    frozen = {"model_id", "temperature", "batch_size"} & values.keys()
    for k in ("status", "model_id", "temperature"):
        if k in values and values[k] is None:
            raise HTTPException(status_code=400, detail=f"{k} cannot be empty")
    try:
        with transaction() as cur:
            cur.execute("select labeler_id from ref.pipeline where pipeline_id = %(id)s for update", {"id": pipeline_id})
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Pipeline not found")
            if frozen:
                cur.execute("select count(*) as n from ops.analysis_run where pipeline_id = %(id)s", {"id": pipeline_id})
                if cur.fetchone()["n"]:
                    raise HTTPException(status_code=409, detail=f"{', '.join(sorted(frozen))} can't change after a "
                                        "run has started; create a new pipeline instead")
            sets = ", ".join(f"{k} = %({k})s" for k in values)  # names come from the model's fixed fields
            cur.execute(f"update ref.pipeline set {sets} where pipeline_id = %(id)s", {**values, "id": pipeline_id})
            labeler_values = {}
            if "temperature" in values:
                labeler_values["temperature"] = values["temperature"]
            if "credential_id" in values:
                provider = None
                if values["credential_id"] is not None:
                    cur.execute("select provider from ref.api_credential where credential_id = %(c)s",
                                {"c": values["credential_id"]})
                    credential = cur.fetchone()
                    if not credential:
                        raise HTTPException(status_code=400, detail="Unknown credential_id")
                    provider = credential["provider"]
                labeler_values["provider"] = provider
            if labeler_values:
                labeler_sets = ", ".join(f"{k} = %({k})s" for k in labeler_values)
                cur.execute(f"update ref.labeler set {labeler_sets} where labeler_id = %(l)s",
                            {**labeler_values, "l": row["labeler_id"]})
    except psycopg2.errors.ForeignKeyViolation:
        raise HTTPException(status_code=400, detail="Unknown credential_id")
    return _pipeline(pipeline_id)


# ---- runs ------------------------------------------------------------------------------------

@router.post("/api/pipelines/{pipeline_id}/runs", dependencies=[Depends(require_admin)], status_code=201)
def start_run(pipeline_id: int, body: RunIn):
    """Start analysis: queue a run for the worker and return at once."""
    p = _pipeline(pipeline_id)
    if p["status"] != "active":
        raise HTTPException(status_code=400, detail="This pipeline is archived")
    if p["credential_id"] is None:
        raise HTTPException(status_code=400, detail="Set a credential (API key) on this pipeline first")
    have = {s["source"] for s in p["steps"]}
    want = {"youtube", "news"} if body.sources == "both" else {body.sources}
    if not want & have:
        raise HTTPException(status_code=400, detail=f"This pipeline has no steps for {body.sources}")
    sources = body.sources if want <= have else next(iter(want & have))
    try:
        with transaction() as cur:
            # one open run per pipeline: lock per pipeline, then check, so concurrent starts serialize
            cur.execute("select pg_advisory_xact_lock(%(p)s::bigint)", {"p": pipeline_id})
            cur.execute("select run_id from ops.analysis_run where pipeline_id = %(p)s and status = any(%(open)s) "
                        "for update", {"p": pipeline_id, "open": list(OPEN)})
            row = cur.fetchone()
            if row:
                raise HTTPException(status_code=409, detail=f"Run {row['run_id']} for this pipeline is still open")
            cur.execute("""insert into ops.analysis_run (pipeline_id, sources, target_code, date_from, date_to)
                           values (%(p)s, %(s)s, %(t)s, %(f)s, %(to)s) returning run_id""",
                        {"p": pipeline_id, "s": sources, "t": body.target_code,
                         "f": body.date_from, "to": body.date_to})
            run_id = cur.fetchone()["run_id"]
    except psycopg2.errors.UniqueViolation:
        raise HTTPException(status_code=409, detail="This pipeline already has an open run")
    return _run(run_id)


@router.get("/api/runs")
def list_runs(pipeline_id: Optional[int] = None,
              status: Optional[Literal["queued", "running", "completed", "failed", "cancelled"]] = None,
              limit: int = Query(50, ge=1, le=200)):
    """Runs, newest first."""
    return query(RUN_SQL + """ where (%(p)s::int is null or a.pipeline_id = %(p)s)
                                 and (%(st)s::text is null or a.status = %(st)s)
                               order by a.run_id desc limit %(limit)s""",
                 {"p": pipeline_id, "st": status, "limit": limit, "stale": STALE_MINUTES})


@router.get("/api/runs/{run_id}")
def get_run(run_id: int):
    """One run, for the progress bar: status, progress, heartbeat and the latest errors."""
    run = _run(run_id)
    run["recent_errors"] = query(
        """select step, item_ref, message, occurred_at from ops.run_error
           where run_id = %(id)s order by error_id desc limit 10""", {"id": run_id})
    return run


@router.post("/api/runs/{run_id}/continue", dependencies=[Depends(require_admin)], status_code=201)
def continue_run(run_id: int):
    """'Continue labeling': a new run with the same pipeline and scope. The worker only labels the
    comments still 'not labeled yet'; everything already labeled is kept."""
    old = _run(run_id)
    if old["status"] in OPEN:
        raise HTTPException(status_code=409, detail=f"Run {run_id} is still {old['status']}")
    return start_run(old["pipeline_id"], RunIn(sources=old["sources"], target_code=old["target_code"],
                                               date_from=old["date_from"], date_to=old["date_to"]))


@router.post("/api/runs/{run_id}/cancel", dependencies=[Depends(require_admin)])
def cancel_run(run_id: int):
    """Stop a queued or running run. A running worker stops after its current batch and shows what was
    labeled so far (the rest stays 'not labeled yet'; continue later with /continue)."""
    with transaction() as cur:
        cur.execute("""update ops.analysis_run set status = 'cancelled', finished_at = now()
                       where run_id = %(id)s and status = any(%(open)s) returning run_id""",
                    {"id": run_id, "open": list(OPEN)})
        if not cur.fetchone():
            cur.execute("select status from ops.analysis_run where run_id = %(id)s", {"id": run_id})
            row = cur.fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Run not found")
            raise HTTPException(status_code=409, detail=f"Run is already {row['status']}")
    return _run(run_id)