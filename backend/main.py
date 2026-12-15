import calendar
import hmac
import json
import math
import os
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from datetime import date
from typing import Dict, List, Literal, Optional

import psycopg2
import psycopg2.errors
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from psycopg2.extras import RealDictCursor
from psycopg2.pool import SimpleConnectionPool
from pydantic import BaseModel, Field

load_dotenv()
DATABASE_URL = os.getenv("DATABASE_URL")
DEFAULT_LABELER = os.getenv("DEFAULT_LABELER", "final")  # fallback when ref.app_setting has no default_labeler
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN")  # required for every settings change (POST/PUT/DELETE)

app = FastAPI(title="PLTU vs PLTN Opinion Dashboard API")

#Before the public test set ALLOWED_ORIGINS to the real dashboard address.
ORIGINS = [o.strip() for o in os.getenv("ALLOWED_ORIGINS", "*").split(",") if o.strip()]
app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["*"])

_pool = None


def get_pool():
    global _pool
    if _pool is None:
        if not DATABASE_URL:
            raise RuntimeError("DATABASE_URL is not set in .env")
        _pool = SimpleConnectionPool(1, 5, DATABASE_URL)
    return _pool


@contextmanager
def cursor():
    pool = get_pool()
    conn = pool.getconn()
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            yield cur
    finally:
        pool.putconn(conn)


def query(sql, params=None):
    with cursor() as cur:
        cur.execute(sql, params or {})
        return cur.fetchall()


@contextmanager
def transaction():
    """Cursor for writes: commits when the block ends, rolls back if anything raises."""
    pool = get_pool()
    conn = pool.getconn()
    try:
        conn.rollback()  
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        pool.putconn(conn)


def default_labeler(source: Optional[str] = None) -> str:
    """Labeler the dashboard shows when the request doesn't name one (set on the Settings page).
    source 'youtube' / 'news' reads default_labeler_youtube / default_labeler_news first, because
    YouTube and news results usually come from different models; default_labeler is the fallback."""
    keys = ([f"default_labeler_{source}"] if source else []) + ["default_labeler"]
    try:
        rows = {r["key"]: r["value"] for r in query(
            "select key, value from ref.app_setting where key = any(%(k)s)", {"k": keys})}
        for k in keys:
            if rows.get(k):
                return rows[k]
    except psycopg2.Error:
        pass
    return DEFAULT_LABELER



#Shared filters: labeler + topic (PLTU/PLTN/UMUM) + date range
def resolve_labelers(
    labeler: Optional[str] = Query(None, description="Labeler for both sources, e.g. final (empty = defaults from Settings)"),
    labeler_youtube: Optional[str] = Query(None, description="Labeler for YouTube only (overrides labeler)"),
    labeler_news: Optional[str] = Query(None, description="Labeler for news only (overrides labeler)"),
) -> dict:
    """{'youtube': name, 'news': name}: per-source choice > ?labeler= > Settings default for that source.
    A model labeler whose run hasn't finished (not published) is refused: its results stay hidden."""
    chosen = {"youtube": labeler_youtube or labeler or default_labeler("youtube"),
              "news": labeler_news or labeler or default_labeler("news")}
    hidden = [r["name"] for r in query(
        """select name from ref.labeler where name = any(%(n)s)
           and labeler_type = 'model' and published_at is null""", {"n": sorted(set(chosen.values()))})]
    if hidden:
        raise HTTPException(status_code=404, detail=f"Results of {', '.join(hidden)} aren't available yet: "
                                                    "its labeling run hasn't finished")
    return chosen


Labeler = Depends(resolve_labelers)
TargetQ = Query(None, pattern="^(PLTN|PLTU|UMUM)$", description="Topic: PLTU, PLTN or UMUM (empty = all)")
DateFrom = Query(None, description="First day, YYYY-MM-DD (inclusive)")
DateTo = Query(None, description="Last day, YYYY-MM-DD (inclusive)")


def _check_dates(date_from, date_to):
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=400, detail="date_from must be on or before date_to")


def filters(
    labelers: dict = Labeler,
    target: Optional[str] = TargetQ,
    date_from: Optional[date] = DateFrom,
    date_to: Optional[date] = DateTo,
) -> dict:
    _check_dates(date_from, date_to)
    return {"labeler_yt": labelers["youtube"], "labeler_news": labelers["news"],
            "target": target, "date_from": date_from, "date_to": date_to}


#SQL fragments used by every endpoint that reads a YouTube / news view (each source has its own labeler)
_SCOPE = """
  and (%(target)s::text is null or target_code = %(target)s)
  and (%(date_from)s::date is null or item_date >= %(date_from)s)
  and (%(date_to)s::date is null or item_date <= %(date_to)s)"""
WHERE_YT = "labeler = %(labeler_yt)s" + _SCOPE
WHERE_NEWS = "labeler = %(labeler_news)s" + _SCOPE

#Basics
@app.get("/api/health")
def health():
    """Check that the API can reach the database."""
    return {"ok": query("select 1 as ok")[0]["ok"] == 1}


@app.get("/api/labelers")
def labelers(include_hidden: bool = Query(False, description="also list model labelers whose run hasn't finished")):
    """List labelers for the dashboard's model picker, with how much each one has labeled.

    relevance = rows this labeler judged in silver (how many it found relevant).
    youtube / news = its stance/sentiment rows in gold, and coverage against the relevant items
    of the relevance run its labels are built on (e.g. gemma relevance: 13,199 relevant comments).
    News coverage counts articles with at least one actor stance."""
    rows = query(
        """
        with yt_rel as (
          select labeler_id, count(*) as judged, count(*) filter (where is_relevant) as relevant
          from silver.yt_relevance group by labeler_id),
        news_rel as (
          select labeler_id, count(*) as judged, count(*) filter (where is_relevant) as relevant
          from silver.news_relevance group by labeler_id),
        yt_gold as (
          select g.labeler_id, count(*) as labeled,
                 count(g.stance) as with_stance, count(g.sentiment) as with_sentiment,
                 array_agg(distinct r.labeler_id) as rel_ids
          from gold.yt_comment_label g join silver.yt_relevance r using (relevance_id)
          group by g.labeler_id),
        news_gold as (
          select s.labeler_id, count(*) as stances, count(distinct r.article_id) as articles,
                 array_agg(distinct r.labeler_id) as rel_ids
          from gold.news_actor_stance s join silver.news_relevance r using (relevance_id)
          group by s.labeler_id)
        select l.name, l.labeler_type, l.task, l.provider, l.prompt_version, l.temperature, l.published_at,
               (select p.name from ref.pipeline p where p.labeler_id = l.labeler_id) as pipeline,
               coalesce(yr.judged, 0) as yt_judged,   coalesce(yr.relevant, 0) as yt_relevant,
               coalesce(nr.judged, 0) as news_judged, coalesce(nr.relevant, 0) as news_relevant,
               yg.labeled, yg.with_stance, yg.with_sentiment,
               (select sum(x.relevant)::int from yt_rel x where x.labeler_id = any(yg.rel_ids)) as yt_out_of,
               ng.stances, ng.articles,
               (select sum(x.relevant)::int from news_rel x where x.labeler_id = any(ng.rel_ids)) as news_out_of
        from ref.labeler l
        left join yt_rel yr    using (labeler_id)
        left join news_rel nr  using (labeler_id)
        left join yt_gold yg   using (labeler_id)
        left join news_gold ng using (labeler_id)
        where l.labeler_type = 'human' or l.published_at is not null or %(all)s
        order by l.name""", {"all": include_hidden})

    def pct(n, total):
        return round(100.0 * n / total, 1) if total else None

    out = []
    for r in rows:
        out.append({
            "name": r["name"], "labeler_type": r["labeler_type"], "task": r["task"],
            "provider": r["provider"], "prompt_version": r["prompt_version"], "temperature": r["temperature"], "published_at": r["published_at"], "pipeline": r["pipeline"],
            "relevance": {
                "youtube": {"judged": r["yt_judged"], "relevant": r["yt_relevant"]},
                "news": {"judged": r["news_judged"], "relevant": r["news_relevant"]},
            },
            "youtube": None if r["labeled"] is None else {
                "labeled": r["labeled"], "with_stance": r["with_stance"], "with_sentiment": r["with_sentiment"],
                "out_of": r["yt_out_of"], "coverage_pct": pct(r["labeled"], r["yt_out_of"]),
            },
            "news": None if r["stances"] is None else {
                "stances": r["stances"], "articles": r["articles"],
                "out_of": r["news_out_of"], "coverage_pct": pct(r["articles"], r["news_out_of"]),
            },
        })
    return out

def _metrics(pairs, classes):
    """pairs: [(predicted, reference)]. Returns accuracy (+95% CI), macro-F1, per-class scores and
    a confusion matrix (reference -> predicted -> count). Pairs where either side is missing are skipped."""
    pairs = [(p, r) for p, r in pairs if p is not None and r is not None]
    n = len(pairs)
    if n == 0:
        return None
    correct = sum(p == r for p, r in pairs)
    acc = correct / n
    z = 1.96  # Wilson interval: honest error bars for small n
    centre = (acc + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(acc * (1 - acc) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    per_class, f1s = {}, []
    for c in classes:
        tp = sum(p == c and r == c for p, r in pairs)
        fp = sum(p == c and r != c for p, r in pairs)
        fn = sum(p != c and r == c for p, r in pairs)
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
        per_class[c] = {"precision": round(prec, 3), "recall": round(rec, 3), "f1": round(f1, 3),
                        "support": tp + fn}
        if tp + fp + fn:  # leave out classes that never appear on either side
            f1s.append(f1)
    return {
        "n": n,
        "accuracy": round(acc, 3),
        "accuracy_95ci": [round(centre - half, 3), round(centre + half, 3)],
        "macro_f1": round(sum(f1s) / len(f1s), 3) if f1s else None,
        "per_class": per_class,
        "confusion": {r: {p: sum(pp == p and rr == r for pp, rr in pairs) for p in classes} for r in classes},
    }


def _relevance_label(v):
    return None if v is None else ("relevant" if v else "not_relevant")


@app.get("/api/labelers/{name}/metrics")
def labeler_metrics(name: str, reference: str = Query("final", description="Labeler to compare against")):
    """How well a labeler agrees with a reference labeler (default: the team's final human labels),
    on the items both of them labeled. YouTube is matched by comment, news by article (and actor)."""
    ids = {r["name"]: r["labeler_id"] for r in query(
        "select name, labeler_id from ref.labeler where name in (%(a)s, %(b)s)", {"a": name, "b": reference})}
    for n_ in (name, reference):
        if n_ not in ids:
            raise HTTPException(status_code=404, detail=f"Unknown labeler: {n_}")
    p = {"m": ids[name], "r": ids[reference]}

    yt_rel = query(
        """select a.is_relevant as pred, b.is_relevant as ref
           from silver.yt_relevance a join silver.yt_relevance b on b.cid = a.cid
           where a.labeler_id = %(m)s and b.labeler_id = %(r)s""", p)
    news_rel = query(
        """select a.is_relevant as pred, b.is_relevant as ref
           from silver.news_relevance a join silver.news_relevance b on b.article_id = a.article_id
           where a.labeler_id = %(m)s and b.labeler_id = %(r)s""", p)
    # gold rows point to each labeler's own silver row, so match on the comment (cid), not relevance_id
    yt_gold = query(
        """select distinct on (ra.cid) ga.stance as p_stance, gb.stance as r_stance,
                  ga.sentiment as p_sentiment, gb.sentiment as r_sentiment
           from gold.yt_comment_label ga
           join silver.yt_relevance ra on ra.relevance_id = ga.relevance_id
           join silver.yt_relevance rb on rb.cid = ra.cid
           join gold.yt_comment_label gb on gb.relevance_id = rb.relevance_id
           where ga.labeler_id = %(m)s and gb.labeler_id = %(r)s
           order by ra.cid""", p)
    # news stance: the same actor in the same article (actor names must match exactly)
    news_gold = query(
        """select distinct on (ra.article_id, sa.actor_id) sa.stance as pred, sb.stance as ref
           from gold.news_actor_stance sa
           join silver.news_relevance ra on ra.relevance_id = sa.relevance_id
           join silver.news_relevance rb on rb.article_id = ra.article_id
           join gold.news_actor_stance sb on sb.relevance_id = rb.relevance_id and sb.actor_id = sa.actor_id
           where sa.labeler_id = %(m)s and sb.labeler_id = %(r)s
           order by ra.article_id, sa.actor_id""", p)

    stances, rel = ("support", "neutral", "oppose"), ("relevant", "not_relevant")
    return {
        "labeler": name,
        "reference": reference,
        "youtube": {
            "relevance": _metrics([(_relevance_label(r["pred"]), _relevance_label(r["ref"])) for r in yt_rel], rel),
            "stance": _metrics([(r["p_stance"], r["r_stance"]) for r in yt_gold], stances),
            "sentiment": _metrics([(r["p_sentiment"], r["r_sentiment"]) for r in yt_gold],
                                  ("positive", "neutral", "negative")),
        },
        "news": {
            "relevance": _metrics([(_relevance_label(r["pred"]), _relevance_label(r["ref"])) for r in news_rel], rel),
            "stance": _metrics([(r["pred"], r["ref"]) for r in news_gold], stances),
        },
    }


@app.get("/api/overview")
def overview(labelers: dict = Labeler):
    """Headline numbers, per-source and per-topic counts, and date ranges."""
    totals = query(
        """
        select
          (select count(*) from bronze.news_article)  as n_articles,
          (select count(*) from bronze.yt_video)      as n_videos,
          (select count(*) from bronze.yt_comment)    as n_comments,
          (select count(*) from gold.yt_comment_label g
             join ref.labeler b on b.labeler_id = g.labeler_id
             where b.name = %(labeler_yt)s)           as n_labeled_comments,
          (select count(*) from gold.news_actor_stance s
             join ref.labeler b on b.labeler_id = s.labeler_id
             where b.name = %(labeler_news)s)         as n_actor_stances
        """,
        {"labeler_yt": labelers["youtube"], "labeler_news": labelers["news"]},
    )[0]
    by_source = query(
        """select source_id, count(*) as n_articles
           from bronze.news_article group by source_id order by n_articles desc"""
    )
    by_target = query(
        """select target_code,
                  sum(n_articles)::int as n_articles,
                  sum(n_videos)::int   as n_videos,
                  sum(n_comments)::int as n_comments
           from public.v_topic_keywords group by target_code order by target_code"""
    )
    ranges = query(
        """select (select min(published_at) from bronze.news_article) as first_article,
                  (select max(published_at) from bronze.news_article) as last_article,
                  (select min(published_at) from bronze.yt_comment)   as first_comment,
                  (select max(published_at) from bronze.yt_comment)   as last_comment"""
    )[0]
    return {"labeler": labelers["youtube"], "labelers": labelers, "totals": totals, "articles_by_source": by_source,
            "by_target": by_target, "date_range": ranges}


#real topic modelling would need its own table, keywords are the stand-in for now.
@app.get("/api/topics")
def topics(
    target: Optional[str] = TargetQ,
    by: str = Query("comments", pattern="^(articles|videos|comments)$", description="Rank by"),
    limit: int = Query(20, ge=1, le=100),
):
    """Keywords ranked by how much data they found."""
    col = {"articles": "n_articles", "videos": "n_videos", "comments": "n_comments"}[by]
    return query(
        f"""select keyword, target_code, n_articles, n_videos, n_comments
            from public.v_topic_keywords
            where (%(target)s::text is null or target_code = %(target)s)
            order by {col} desc, keyword
            limit %(limit)s""",
        {"target": target, "limit": limit},
    )


#YouTube comments: sentiment + stance
@app.get("/api/yt/sentiment/summary")
def yt_sentiment_summary(f: dict = Depends(filters)):
    """Comments per sentiment (positive/neutral/negative) with percentage."""
    return query(
        f"""select sentiment, count(*)::int as n_comments,
                   round(100.0 * count(*) / sum(count(*)) over (), 1) as pct
            from public.v_yt_label_detail
            where {WHERE_YT} and sentiment is not null
            group by sentiment order by sentiment""", f)


@app.get("/api/yt/sentiment/monthly")
def yt_sentiment_monthly(f: dict = Depends(filters)):
    """Comments per sentiment per month."""
    return query(
        f"""select date_trunc('month', item_date)::date as month, sentiment, count(*)::int as n_comments
            from public.v_yt_label_detail
            where {WHERE_YT} and sentiment is not null
            group by 1, 2 order by 1, 2""", f)


@app.get("/api/yt/stance/summary")
def yt_stance_summary(f: dict = Depends(filters)):
    """Comments per stance (support/neutral/oppose) with percentage."""
    return query(
        f"""select stance, count(*)::int as n_comments,
                   round(100.0 * count(*) / sum(count(*)) over (), 1) as pct
            from public.v_yt_label_detail
            where {WHERE_YT} and stance is not null
            group by stance order by stance""", f)


@app.get("/api/yt/stance/monthly")
def yt_stance_monthly(f: dict = Depends(filters)):
    """Comments per stance per month."""
    return query(
        f"""select date_trunc('month', item_date)::date as month, stance, count(*)::int as n_comments
            from public.v_yt_label_detail
            where {WHERE_YT} and stance is not null
            group by 1, 2 order by 1, 2""", f)


@app.get("/api/yt/stance-vs-sentiment")
def yt_stance_vs_sentiment(f: dict = Depends(filters)):
    """Cross-table: every stance + sentiment combination."""
    return query(
        f"""select stance, sentiment, count(*)::int as n_comments
            from public.v_yt_label_detail
            where {WHERE_YT} and stance is not null and sentiment is not null
            group by 1, 2 order by 1, 2""", f)


#News articles: stance per actor
@app.get("/api/news/stance/summary")
def news_stance_summary(f: dict = Depends(filters)):
    """Actor stances per stance (support/neutral/oppose) with percentage."""
    return query(
        f"""select stance, count(*)::int as n_stances,
                   count(distinct article_id)::int as n_articles,
                   round(100.0 * count(*) / sum(count(*)) over (), 1) as pct
            from public.v_news_stance_detail
            where {WHERE_NEWS} and stance is not null
            group by stance order by stance""", f)


@app.get("/api/news/stance/monthly")
def news_stance_monthly(f: dict = Depends(filters)):
    """Actor stances per month."""
    return query(
        f"""select date_trunc('month', item_date)::date as month, stance, count(*)::int as n_stances
            from public.v_news_stance_detail
            where {WHERE_NEWS} and stance is not null
            group by 1, 2 order by 1, 2""", f)


@app.get("/api/news/stance-by-actor")
def news_stance_by_actor(f: dict = Depends(filters), limit: int = Query(20, ge=1, le=100)):
    """Stance counts for the top N most-mentioned actors."""
    return query(
        f"""with scoped as (
              select actor_name, actor_role, stance
              from public.v_news_stance_detail
              where {WHERE_NEWS} and stance is not null
            ),
            top as (
              select actor_name, count(*) as total
              from scoped group by actor_name order by total desc, actor_name limit %(limit)s
            )
            select s.actor_name, s.actor_role, s.stance, count(*)::int as n_stances
            from scoped s join top t on t.actor_name = s.actor_name
            group by s.actor_name, s.actor_role, s.stance, t.total
            order by t.total desc, s.actor_name, s.stance""",
        {**f, "limit": limit})


@app.get("/api/news/stance-by-actor/monthly")
def news_stance_by_actor_monthly(f: dict = Depends(filters), actor: Optional[str] = None):
    """Stance per month, optionally for one actor (exact actor_name)."""
    return query(
        f"""select date_trunc('month', item_date)::date as month, actor_name, stance,
                   count(*)::int as n_stances
            from public.v_news_stance_detail
            where {WHERE_NEWS} and stance is not null
              and (%(actor)s::text is null or actor_name = %(actor)s)
            group by 1, 2, 3 order by 1, 2, 3""",
        {**f, "actor": actor})


@app.get("/api/news/volume")
def news_volume(
    target: Optional[str] = TargetQ,
    source: Optional[str] = None,
    date_from: Optional[date] = DateFrom,
    date_to: Optional[date] = DateTo,
):
    """Articles per month (all collected articles), by source and topic."""
    _check_dates(date_from, date_to)
    return query(
        """select month, source_id, target_code, n_articles
           from public.v_news_volume_monthly
           where (%(target)s::text is null or target_code = %(target)s)
             and (%(source)s::text is null or source_id = %(source)s)
             and (%(date_from)s::date is null or month >= date_trunc('month', %(date_from)s::date))
             and (%(date_to)s::date   is null or month <= %(date_to)s::date)
           order by month, source_id""",
        {"target": target, "source": source, "date_from": date_from, "date_to": date_to})


#Dashboard comparison page (PLTU vs PLTN). Returns the same three distributions for both topics, with percentages per topic so the two can be drawn side by side.
@app.get("/api/compare")
def compare(
    labelers: dict = Labeler,
    date_from: Optional[date] = DateFrom,
    date_to: Optional[date] = DateTo,
):
    """YouTube sentiment, YouTube stance and news stance for PLTU vs PLTN."""
    _check_dates(date_from, date_to)
    p = {"labeler_yt": labelers["youtube"], "labeler_news": labelers["news"],
         "target": None, "date_from": date_from, "date_to": date_to}

    def dist(view, col, count_col):
        where = WHERE_NEWS if view.startswith("v_news") else WHERE_YT
        return query(
            f"""select target_code, {col}, count(*)::int as {count_col},
                       round(100.0 * count(*) / sum(count(*)) over (partition by target_code), 1) as pct
                from public.{view}
                where {where} and target_code in ('PLTU', 'PLTN') and {col} is not null
                group by target_code, {col} order by target_code, {col}""", p)

    return {
        "labeler": labelers["youtube"],
        "labelers": labelers,
        "yt_sentiment": dist("v_yt_label_detail", "sentiment", "n_comments"),
        "yt_stance": dist("v_yt_label_detail", "stance", "n_comments"),
        "news_stance": dist("v_news_stance_detail", "stance", "n_stances"),
    }

#new endpoints for frontend Node.js
PLANT_TYPES = ("pltu", "pltn") 
PLATFORMS = ("youtube", "news")
STANCE_TO_SENTIMENT = {"support": "positive", "neutral": "neutral", "oppose": "negative"}
SENTIMENT_TO_SCORE = "case sentiment when 'positive' then 1 when 'negative' then -1 else 0 end"
STANCE_TO_SCORE = "case stance when 'support' then 1 when 'oppose' then -1 else 0 end"
 
SECTION_TEXT = {
    "pltu": "Public perception and discussion insights surrounding coal-fired power plants (PLTU), "
            "based on YouTube comments and national news articles.",
    "pltn": "Public perception and discussion insights surrounding nuclear power plants (PLTN), "
            "based on YouTube comments and national news articles.",
}
 
 
def _pick(value: Optional[str], allowed) -> List[str]:
    """'pltu,PLTN' -> ['pltu', 'pltn'] (unknown values dropped; empty = everything)."""
    wanted = {v.strip().lower() for v in (value or "").split(",")}
    picked = [a for a in allowed if a in wanted]
    return picked or list(allowed)
 
 
def _resolve_dates(range_: Optional[str], date_from, date_to, labelers: dict):
    """Explicit from/to win. '3m'/'6m' count back from the newest labeled item
    (not from today), because the collected data stops at a fixed date."""
    _check_dates(date_from, date_to)
    if date_from or date_to:
        return date_from, date_to
    months = {"3m": 3, "6m": 6}.get(range_)
    if not months:
        return None, None
    anchor = query(
        """select max(d) as d from (
             select item_date as d from public.v_yt_rows   where labeler = %(yt)s
             union all
             select item_date      from public.v_news_rows where labeler = %(news)s) x""",
        {"yt": labelers["youtube"], "news": labelers["news"]})[0]["d"] or date.today()
    anchor = min(anchor, date.today())
    year, month = anchor.year, anchor.month - months
    while month < 1:
        month, year = month + 12, year - 1
    start = date(year, month, min(anchor.day, calendar.monthrange(year, month)[1]))
    return start, anchor
 
 
def _dist(counts: Dict[str, int], keys) -> dict:
    total = sum(counts.get(k, 0) for k in keys)
    out = {k: {"count": counts.get(k, 0),
               "percentage": round(100.0 * counts.get(k, 0) / total, 1) if total else 0} for k in keys}
    out["total"] = total
    return out
 
 
def _ranked(rows, group_key: str, label_key: str, groups, name: str, limit: int = 5) -> dict:
    """rows: [{group_key, label_key, n}] -> {group: [{rank, name, mentions}]} (top `limit` per group)."""
    out = {g: [] for g in groups}
    for r in sorted(rows, key=lambda r: (-r["n"], r[label_key])):
        bucket = out.get(r[group_key])
        if bucket is not None and len(bucket) < limit:
            bucket.append({"rank": len(bucket) + 1, name: r[label_key], "mentions": r["n"]})
    return out
 
 
def _score_label(score, positive: str, negative: str, neutral: str = "neutral"):
    if score is None:
        return None
    return positive if score >= 0.2 else negative if score <= -0.2 else neutral
 
 
def _clip(text: Optional[str], n: int = 220) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1].rstrip() + "..."
 
 
def _section(plant: str, labelers: dict, d_from, d_to, platforms: List[str]) -> dict:
    p = {"labeler_yt": labelers["youtube"], "labeler_news": labelers["news"],
         "target": plant.upper(), "date_from": d_from, "date_to": d_to}
    yt, nw = "youtube" in platforms, "news" in platforms
    rows = lambda sql: query(sql, p) 
 
    def counts(view, col):
        where = WHERE_NEWS if view.startswith("v_news") else WHERE_YT
        return {r[col]: r["n"] for r in rows(
            f"select {col}, count(*)::int as n from public.{view} where {where} and {col} is not null group by 1")}
 
    yt_sent = counts("v_yt_rows", "sentiment") if yt else {}
    yt_stance = counts("v_yt_rows", "stance") if yt else {}
    nw_stance = counts("v_news_rows", "stance") if nw else {}
    both = {k: yt_stance.get(k, 0) + nw_stance.get(k, 0) for k in ("support", "neutral", "oppose")}
    stance_dist = _dist({"support": both["support"], "against": both["oppose"], "neutral": both["neutral"]},
                        ("support", "against", "neutral"))
 
    topics_by_sentiment, topics_by_stance = {}, {}
    if yt:
        topics_by_sentiment = _ranked(rows(
            f"""select keyword, sentiment, count(*)::int as n from public.v_yt_rows
                where {WHERE_YT} and sentiment is not null and keyword is not null group by 1, 2"""),
            "sentiment", "keyword", ("negative", "neutral", "positive"), "topic")
    if nw and not yt:
        topics_by_stance = _ranked(rows(
            f"""select keyword, stance, count(*)::int as n from public.v_news_rows
                where {WHERE_NEWS} and stance is not null and keyword is not null group by 1, 2"""),
            "stance", "keyword", ("oppose", "neutral", "support"), "topic")
 
    #top actors for news 
    actors_by_stance, actors_by_sentiment, actor_detail = {}, {}, {"actors": [], "newsPerActor": {}}
    if nw:
        actor_rows = rows(
            f"""select actor_name, stance, count(*)::int as n from public.v_news_rows
                where {WHERE_NEWS} and stance is not null group by 1, 2""")
        actors_by_stance = _ranked(actor_rows, "stance", "actor_name", ("oppose", "neutral", "support"), "name")
        actors_by_sentiment = {STANCE_TO_SENTIMENT[k]: v for k, v in actors_by_stance.items()}
        top_actors = [r["actor_name"] for r in rows(
            f"""select actor_name from public.v_news_rows where {WHERE_NEWS} and stance is not null
                group by 1 order by count(*) desc, actor_name limit 5""")]
        if top_actors:
            articles = query(
                f"""select actor_name, title, stance from (
                      select actor_name, title, stance,
                             row_number() over (partition by actor_name order by item_date desc, stance_id) as rn
                      from public.v_news_rows
                      where {WHERE_NEWS} and stance is not null and actor_name = any(%(actors)s)) x
                    where rn <= 10 order by actor_name, rn""", {**p, "actors": top_actors})
            actor_detail = {"actors": top_actors,
                            "newsPerActor": {a: [{"news": r["title"], "stance": r["stance"]}
                                                 for r in articles if r["actor_name"] == a] for a in top_actors}}
 
    #stance sources
    sources = None
    if yt and nw:
        n_yt, n_nw = sum(yt_sent.values()), sum(nw_stance.values())
        share = lambda n, tot: round(100.0 * n / tot, 1) if tot else 0
        nw_as_sent = {STANCE_TO_SENTIMENT[k]: v for k, v in nw_stance.items()}
        sources = {
            "sourcePercentage": [{"source": "YouTube", "percentage": share(n_yt, n_yt + n_nw)},
                                 {"source": "News", "percentage": share(n_nw, n_yt + n_nw)}],
            "sourceBreakdown": [
                {"source": "YouTube", **{k: share(yt_sent.get(k, 0), n_yt) for k in ("positive", "neutral", "negative")}},
                {"source": "News", **{k: share(nw_as_sent.get(k, 0), n_nw) for k in ("positive", "neutral", "negative")}},
            ]}
 
    #most discussed topics: top keywords, with average sentiment (YouTube) / stance (news)
    yt_kw = {r["keyword"]: r for r in rows(
        f"""select keyword, count(*)::int as n, avg({SENTIMENT_TO_SCORE})::float as score
            from public.v_yt_rows where {WHERE_YT} and sentiment is not null and keyword is not null
            group by 1""")} if yt else {}
    nw_kw = {r["keyword"]: r for r in rows(
        f"""select keyword, count(*)::int as n, avg({STANCE_TO_SCORE})::float as score
            from public.v_news_rows where {WHERE_NEWS} and stance is not null and keyword is not null
            group by 1""")} if nw else {}
    basis = yt_kw if yt else nw_kw
    most = []
    for kw, r in sorted(basis.items(), key=lambda kv: (-kv[1]["n"], kv[0]))[:8]:
        most.append({"topic": kw,
                     "avgSentiment": _score_label(yt_kw[kw]["score"], "positive", "negative") if kw in yt_kw else None,
                     "stance": _score_label(nw_kw[kw]["score"], "support", "oppose") if kw in nw_kw else None})
 
    #breakdown table: newest labeled comments / article stances
    items = []
    if yt:
        items += [(r["item_date"], {"commentNews": _clip(r["text"]), "stance": r["stance"], "avgSentiment": r["sentiment"]})
                  for r in rows(f"""select text, stance, sentiment, item_date from public.v_yt_rows
                                    where {WHERE_YT} and stance is not null and sentiment is not null
                                    order by item_date desc, label_id limit 40""")]
    if nw:
        items += [(r["item_date"], {"commentNews": _clip(f"{r['title']} ({r['actor_name']})"),
                                    "stance": r["stance"], "avgSentiment": None})
                  for r in rows(f"""select title, actor_name, stance, item_date from public.v_news_rows
                                    where {WHERE_NEWS} and stance is not null
                                    order by item_date desc, stance_id limit 40""")]
    items.sort(key=lambda it: it[0] or date.min, reverse=True)
    data = [it[1] for it in items[:80]]
 
    return {
        "title": f"{plant.upper()} Public Analysis",
        "description": SECTION_TEXT[plant],
        "sentimentDistribution": _dist(yt_sent, ("positive", "negative", "neutral")),
        "stanceDistribution": stance_dist,
        "topDiscussionTopics": topics_by_sentiment,
        "topDiscussionTopicsByStance": topics_by_stance,
        "topActorSummary": actors_by_sentiment,
        "topActorSummaryByStance": actors_by_stance,
        "stanceSources": sources,
        "topActorDetail": actor_detail,
        "mostDiscussedTopics": most,
        "sentimentStanceBreakdown": {"data": data, "totalPages": max(1, math.ceil(len(data) / 4)), "perPage": 4},
    }
 
 
FromQ = Query(None, alias="from", description="First day YYYY-MM-DD (frontend name)")
ToQ = Query(None, alias="to", description="Last day YYYY-MM-DD (frontend name)")
RangeQ = Query(None, alias="range", pattern="^(3m|6m|all)$", description="3m, 6m or all")
TypesQ = Query(None, description="Comma list: pltu,pltn (empty = both)")
PlatformsQ = Query(None, description="Comma list: youtube,news (empty = both)")
 
 
@app.get("/api/dashboard")
def dashboard(types: Optional[str] = TypesQ, platforms: Optional[str] = PlatformsQ,
              range_: Optional[str] = RangeQ, date_from: Optional[date] = FromQ,
              date_to: Optional[date] = ToQ, labelers: dict = Labeler):
    """Everything the dashboard page shows, in the exact shape the React components expect."""
    d_from, d_to = _resolve_dates(range_, date_from, date_to, labelers)
    plats = _pick(platforms, PLATFORMS)
    out = {t: _section(t, labelers, d_from, d_to, plats) for t in _pick(types, PLANT_TYPES)}
    out["labeler"] = labelers["youtube"]
    out["labelers"] = labelers
    out["lastUpdated"] = date.today().isoformat()
    return out
 
 
@app.get("/api/dataset")
def dataset(types: Optional[str] = TypesQ, platforms: Optional[str] = PlatformsQ,
            range_: Optional[str] = RangeQ, date_from: Optional[date] = FromQ,
            date_to: Optional[date] = ToQ, labelers: dict = Labeler,
            limit: int = Query(1000, ge=1, le=5000, description="Max rows per type and platform (newest first)")):
    """Rows for the Data View page: {pltu: {youtube: [...], news: [...]}, pltn: {...}}."""
    d_from, d_to = _resolve_dates(range_, date_from, date_to, labelers)
    out = {}
    for plant in _pick(types, PLANT_TYPES):
        p = {"labeler_yt": labelers["youtube"], "labeler_news": labelers["news"],
             "target": plant.upper(), "date_from": d_from, "date_to": d_to, "limit": limit}
        out[plant] = {}
        for platform in _pick(platforms, PLATFORMS):
            if platform == "youtube":
                out[plant][platform] = [
                    {"id": f"yt-{r['label_id']}", "text": r["text"], "videoTitle": r["video_title"],
                     "videoUrl": r["video_url"], "stance": r["stance"], "sentiment": r["sentiment"]}
                    for r in query(f"""select label_id, text, video_title, video_url, stance, sentiment
                                       from public.v_yt_rows where {WHERE_YT}
                                       order by item_date desc, label_id limit %(limit)s""", p)]
            else:
                out[plant][platform] = [
                    {"id": f"news-{r['stance_id']}", "title": r["title"], "source": r["source_name"],
                     "actors": [r["actor_name"]], "stance": r["stance"], "evidence": r["evidence"] or ""}
                    for r in query(f"""select stance_id, title, source_name, actor_name, stance, evidence
                                       from public.v_news_rows where {WHERE_NEWS}
                                       order by item_date desc, stance_id limit %(limit)s""", p)]
    return out
 
 
StanceQ = Query(None, pattern="^(support|neutral|oppose)$")
SearchQ = Query(None, max_length=100, description="Text to search for (case-insensitive)")
 
 
@app.get("/api/yt/comments")
def yt_comments(f: dict = Depends(filters), stance: Optional[str] = StanceQ,
                sentiment: Optional[str] = Query(None, pattern="^(positive|neutral|negative)$"),
                keyword: Optional[str] = None, q: Optional[str] = SearchQ,
                page: int = Query(1, ge=1), per_page: int = Query(20, ge=1, le=100)):
    """Labeled YouTube comments, newest first, one page at a time."""
    p = {**f, "stance": stance, "sentiment": sentiment, "keyword": keyword, "q": q,
         "limit": per_page, "offset": (page - 1) * per_page}
    where = f"""{WHERE_YT}
        and (%(stance)s::text    is null or stance = %(stance)s)
        and (%(sentiment)s::text is null or sentiment = %(sentiment)s)
        and (%(keyword)s::text   is null or keyword = %(keyword)s)
        and (%(q)s::text is null or position(lower(%(q)s) in lower(coalesce(text, '') || ' ' || coalesce(video_title, ''))) > 0)"""
    total = query(f"select count(*)::int as n from public.v_yt_rows where {where}", p)[0]["n"]
    rows = query(f"""select cid, text, video_title, video_url, keyword, target_code, item_date, stance, sentiment
                     from public.v_yt_rows where {where}
                     order by item_date desc, label_id limit %(limit)s offset %(offset)s""", p)
    return {"total": total, "page": page, "per_page": per_page, "rows": rows}
 
 
@app.get("/api/news/stances")
def news_stances(f: dict = Depends(filters), stance: Optional[str] = StanceQ,
                 actor: Optional[str] = None, keyword: Optional[str] = None, q: Optional[str] = SearchQ,
                 page: int = Query(1, ge=1), per_page: int = Query(20, ge=1, le=100)):
    """Article/actor stances with the evidence quote, newest first, one page at a time."""
    p = {**f, "stance": stance, "actor": actor, "keyword": keyword, "q": q,
         "limit": per_page, "offset": (page - 1) * per_page}
    where = f"""{WHERE_NEWS}
        and (%(stance)s::text  is null or stance = %(stance)s)
        and (%(actor)s::text   is null or actor_name = %(actor)s)
        and (%(keyword)s::text is null or keyword = %(keyword)s)
        and (%(q)s::text is null or position(lower(%(q)s) in lower(
              coalesce(title, '') || ' ' || coalesce(actor_name, '') || ' ' || coalesce(evidence, ''))) > 0)"""
    total = query(f"select count(*)::int as n from public.v_news_rows where {where}", p)[0]["n"]
    rows = query(f"""select title, url, source_name as source, actor_name, actor_role, keyword, target_code,
                            item_date, stance, evidence
                     from public.v_news_rows where {where}
                     order by item_date desc, stance_id limit %(limit)s offset %(offset)s""", p)
    return {"total": total, "page": page, "per_page": per_page, "rows": rows}


#Settings page: which model to call (ref.model_config) and dashboard defaults (ref.app_setting)
PROVIDERS = Literal["google-genai", "openai-compatible"]
MODEL_FIELDS = ("display_name", "provider", "model_id", "base_url", "api_key", "temperature")


def require_admin(x_admin_token: Optional[str] = Header(None)):
    """Every settings change must send the header X-Admin-Token with the value of ADMIN_TOKEN."""
    if not ADMIN_TOKEN:
        raise HTTPException(status_code=503, detail="ADMIN_TOKEN is not set on the server")
    if not x_admin_token or not hmac.compare_digest(x_admin_token, ADMIN_TOKEN):
        raise HTTPException(status_code=401, detail="Missing or wrong admin token")


class ModelConfigIn(BaseModel):
    display_name: str = Field(min_length=1, max_length=100)
    provider: PROVIDERS = "google-genai"
    model_id: str = Field(min_length=1, max_length=200)
    base_url: Optional[str] = Field(None, pattern=r"^(https?://\S+)?$")  #if empty = provider's default
    api_key: Optional[str] = None
    temperature: float = Field(0, ge=0, le=2)


class ModelConfigUpdate(BaseModel):
    """Only the fields that are sent get changed. An empty api_key keeps the stored key."""
    display_name: Optional[str] = Field(None, min_length=1, max_length=100)
    provider: Optional[PROVIDERS] = None
    model_id: Optional[str] = Field(None, min_length=1, max_length=200)
    base_url: Optional[str] = Field(None, pattern=r"^(https?://\S+)?$") 
    api_key: Optional[str] = None
    temperature: Optional[float] = Field(None, ge=0, le=2)


class ActiveModelIn(BaseModel):
    config_id: int


class DefaultLabelerIn(BaseModel):
    labeler: str
    source: Optional[Literal["youtube", "news"]] = None  # empty = both sources


class TestModelIn(BaseModel):
    config_id: Optional[int] = None  # empty = the active model


def _mask(key: Optional[str]) -> Optional[str]:
    if not key:
        return None
    return key[:4] + "..." + key[-4:] if len(key) > 12 else "****"


def _public(row: dict) -> dict:
    """A model config as the browser may see it: the key masked, never in full."""
    row = dict(row)
    key = row.pop("api_key", None)
    row["has_api_key"] = bool(key)
    row["api_key_masked"] = _mask(key)
    return row


def _clean(values: dict) -> dict:
    """Trim text, turn an empty base_url into null, and drop an empty api_key (keep the old one)."""
    out = {}
    for k, v in values.items():
        if isinstance(v, str):
            v = v.strip()
        if k == "api_key" and not v:
            continue
        if k == "base_url" and not v:
            v = None
        out[k] = v
    return out


def get_model_config(config_id: Optional[int] = None) -> dict:
    """Full config including the API key, for server-side use only (never return this to the browser).
    No config_id = the active model. Labeling scripts can import this to know which model to call."""
    rows = query(
        """select config_id, display_name, provider, model_id, base_url, api_key, temperature, is_active
           from ref.model_config
           where (%(id)s::int is null and is_active) or config_id = %(id)s""",
        {"id": config_id})
    if not rows:
        raise HTTPException(status_code=404, detail="Model config not found" if config_id else "No active model")
    return rows[0]


def _db_error(e: psycopg2.Error):
    if isinstance(e, psycopg2.errors.UniqueViolation):
        raise HTTPException(status_code=409, detail="A model with that display name already exists")
    if isinstance(e, psycopg2.errors.CheckViolation):
        raise HTTPException(status_code=400, detail="A value is not allowed (check provider)")
    raise e


@app.get("/api/settings")
def get_settings():
    """Everything the Settings page shows. API keys are masked."""
    models = query(
        """select config_id, display_name, provider, model_id, base_url, api_key, temperature,
                  is_active, updated_at
           from ref.model_config order by config_id""")
    settings = {r["key"]: r["value"] for r in query("select key, value from ref.app_setting")}
    settings.setdefault("default_labeler", DEFAULT_LABELER)
    settings["default_labeler_youtube"] = default_labeler("youtube")  # what the dashboard uses now
    settings["default_labeler_news"] = default_labeler("news")
    return {
        "models": [_public(m) for m in models],
        "active_config_id": next((m["config_id"] for m in models if m["is_active"]), None),
        "settings": settings,
        "labelers": query("select name, labeler_type, task from ref.labeler order by name"),
    }


@app.post("/api/settings/models", dependencies=[Depends(require_admin)], status_code=201)
def add_model(body: ModelConfigIn):
    """Add a model config (not active until you activate it)."""
    values = _clean(body.model_dump())
    values.setdefault("api_key", None)
    try:
        with transaction() as cur:
            cur.execute(
                """insert into ref.model_config (display_name, provider, model_id, base_url, api_key, temperature)
                   values (%(display_name)s, %(provider)s, %(model_id)s, %(base_url)s, %(api_key)s, %(temperature)s)
                   returning config_id, display_name, provider, model_id, base_url, api_key, temperature,
                             is_active, updated_at""", values)
            return _public(cur.fetchone())
    except psycopg2.Error as e:
        _db_error(e)


@app.put("/api/settings/models/{config_id}", dependencies=[Depends(require_admin)])
def update_model(config_id: int, body: ModelConfigUpdate):
    """Change some fields of a model config. Send base_url as "" to go back to the provider's default."""
    values = _clean(body.model_dump(exclude_unset=True))
    if "display_name" in values and values["display_name"] is None:
        raise HTTPException(status_code=400, detail="display_name cannot be empty")
    for k in ("provider", "model_id", "temperature"):
        if k in values and values[k] is None:
            raise HTTPException(status_code=400, detail=f"{k} cannot be empty")
    if not values:
        raise HTTPException(status_code=400, detail="Nothing to change")
    sets = ", ".join(f"{k} = %({k})s" for k in values if k in MODEL_FIELDS)  # column names come from a fixed list
    try:
        with transaction() as cur:
            cur.execute(
                f"""update ref.model_config set {sets}, updated_at = now()
                    where config_id = %(config_id)s
                    returning config_id, display_name, provider, model_id, base_url, api_key, temperature,
                              is_active, updated_at""", {**values, "config_id": config_id})
            row = cur.fetchone()
    except psycopg2.Error as e:
        _db_error(e)
    if not row:
        raise HTTPException(status_code=404, detail="Model config not found")
    return _public(row)


@app.delete("/api/settings/models/{config_id}", dependencies=[Depends(require_admin)])
def delete_model(config_id: int):
    """Remove a model config. The active one can't be removed; activate another first."""
    with transaction() as cur:
        cur.execute("select is_active from ref.model_config where config_id = %(id)s", {"id": config_id})
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Model config not found")
        if row["is_active"]:
            raise HTTPException(status_code=400, detail="Can't delete the active model; activate another one first")
        cur.execute("delete from ref.model_config where config_id = %(id)s", {"id": config_id})
    return {"deleted": config_id}


@app.put("/api/settings/active", dependencies=[Depends(require_admin)])
def set_active_model(body: ActiveModelIn):
    """Choose which model new labeling runs will call."""
    with transaction() as cur:
        cur.execute("update ref.model_config set is_active = false, updated_at = now() where is_active")
        cur.execute(
            """update ref.model_config set is_active = true, updated_at = now()
               where config_id = %(id)s
               returning config_id, display_name, provider, model_id, base_url, api_key, temperature,
                         is_active, updated_at""", {"id": body.config_id})
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Model config not found")  # rolls back, old one stays active
    return _public(row)


@app.put("/api/settings/default-labeler", dependencies=[Depends(require_admin)])
def set_default_labeler(body: DefaultLabelerIn):
    """Choose whose labels the dashboard shows by default (a name from ref.labeler).
    source 'youtube' or 'news' sets that source only; no source sets both."""
    if not query("select 1 from ref.labeler where name = %(n)s", {"n": body.labeler}):
        raise HTTPException(status_code=400, detail=f"Unknown labeler: {body.labeler}")
    keys = [f"default_labeler_{body.source}"] if body.source else \
        ["default_labeler", "default_labeler_youtube", "default_labeler_news"]
    with transaction() as cur:
        for key in keys:
            cur.execute(
                """insert into ref.app_setting (key, value) values (%(k)s, %(v)s)
                   on conflict (key) do update set value = excluded.value, updated_at = now()""",
                {"k": key, "v": body.labeler})
    return {"default_labeler": {"youtube": default_labeler("youtube"), "news": default_labeler("news")}}


TEST_PROMPT = "Reply with the single word OK."


def _call_google(cfg: dict) -> str:
    from google import genai
    from google.genai import types
    http_options = types.HttpOptions(timeout=30_000, base_url=cfg["base_url"]) if cfg["base_url"] \
        else types.HttpOptions(timeout=30_000)
    client = genai.Client(api_key=cfg["api_key"], http_options=http_options)
    resp = client.models.generate_content(
        model=cfg["model_id"], contents=TEST_PROMPT,
        config=types.GenerateContentConfig(temperature=float(cfg["temperature"])))
    return resp.text or ""


def _call_openai_compatible(cfg: dict) -> str:
    if not cfg["base_url"]:
        raise ValueError("base_url is required for openai-compatible models (e.g. https://host/v1)")
    req = urllib.request.Request(
        cfg["base_url"].rstrip("/") + "/chat/completions",
        data=json.dumps({"model": cfg["model_id"], "temperature": float(cfg["temperature"]),
                         "messages": [{"role": "user", "content": TEST_PROMPT}]}).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {cfg['api_key']}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)["choices"][0]["message"]["content"] or ""
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode(errors='replace')[:200]}")


@app.post("/api/settings/test", dependencies=[Depends(require_admin)])
def test_model(body: TestModelIn):
    """Send one tiny prompt to check that the endpoint, key and model work."""
    cfg = get_model_config(body.config_id)
    if not cfg["api_key"]:
        return {"ok": False, "config_id": cfg["config_id"], "error": "No API key saved for this model"}
    started = time.monotonic()
    try:
        reply = _call_google(cfg) if cfg["provider"] == "google-genai" else _call_openai_compatible(cfg)
    except Exception as e:  # report any failure to the page instead of a 500
        msg = str(e).replace(cfg["api_key"], "****")[:300]
        return {"ok": False, "config_id": cfg["config_id"], "error": msg}
    return {"ok": True, "config_id": cfg["config_id"], "model_id": cfg["model_id"],
            "reply": reply.strip()[:100], "latency_ms": round(1000 * (time.monotonic() - started))}

from pipelines import router as pipelines_router  # noqa: E402  (imported last: it uses the helpers above)
app.include_router(pipelines_router)

from credentials import router as credentials_router  # noqa: E402
app.include_router(credentials_router)