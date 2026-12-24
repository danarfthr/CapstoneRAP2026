"""
Full 20,205-article V4 News NLP Pipeline runner with per-batch incremental
checkpointing and timestamped progress snapshots (`progress_log.jsonl` & `progress_status.json`).

Safe to interrupt and re-run: resuming skips all already-checkpointed `row_id`s.
Never prints `.env` contents or API key values.
Never overwrites legacy `news_stance_database.db` or `*_checkpoint*.csv` in the project root.
"""
from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

import pandas as pd

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT if (ROOT / "news_dataset.csv").exists() else ROOT.parent
os.chdir(DATA_DIR)
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import news_pipeline_service as nps

LABELER_ID = "gemini-3.1-flash-lite__v4_full"
MODEL_NAME = "gemini-3.1-flash-lite"
CHECKPOINT_ROOT = DATA_DIR / "checkpoints"
OUTPUT_ROOT = DATA_DIR / "outputs"
CP_DIR = CHECKPOINT_ROOT / LABELER_ID
REL_CP = CP_DIR / "relevancy_checkpoint.csv"
ACT_CP = CP_DIR / "actors_checkpoint.csv"
PROGRESS_LOG = CP_DIR / "progress_log.jsonl"
PROGRESS_STATUS = CP_DIR / "progress_status.json"
LOG_FILE = CP_DIR / "run.log"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("run_v4_full")


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _read_checkpoint_counts() -> Dict[str, int]:
    s1_done = 0
    s1_rel = 0
    s2_done = 0
    s2_actor_rows = 0

    if REL_CP.exists():
        try:
            df_r = pd.read_csv(REL_CP, usecols=["row_id", "relevancy"])
            if not df_r.empty:
                df_r = df_r.drop_duplicates(subset=["row_id"], keep="last")
                s1_done = int(len(df_r))
                s1_rel = int((df_r["relevancy"] == True).sum())  # noqa: E712
        except Exception:
            pass

    if ACT_CP.exists():
        try:
            df_a = pd.read_csv(ACT_CP, usecols=["row_id", "actor_name"])
            if not df_a.empty:
                s2_done = int(df_a["row_id"].nunique())
                s2_actor_rows = int(df_a["actor_name"].fillna("").astype(str).str.strip().ne("").sum())
        except Exception:
            pass

    return {
        "stage1_done": s1_done,
        "stage1_relevant": s1_rel,
        "stage2_done_articles": s2_done,
        "stage2_actor_rows": s2_actor_rows,
    }


def _write_snapshot(
    stage: str,
    stage1_total: int,
    t0: float,
    extra: Optional[Dict[str, Any]] = None,
    log_stdout: bool = True,
) -> Dict[str, Any]:
    CP_DIR.mkdir(parents=True, exist_ok=True)
    counts = _read_checkpoint_counts()
    snap: Dict[str, Any] = {
        "timestamp": _now_iso(),
        "labeler_id": LABELER_ID,
        "model_name": MODEL_NAME,
        "stage": stage,
        "elapsed_sec": round(time.monotonic() - t0, 1),
        "stage1_done": counts["stage1_done"],
        "stage1_total": int(stage1_total),
        "stage1_pct": round((counts["stage1_done"] / stage1_total * 100.0), 2) if stage1_total else 0.0,
        "stage1_relevant": counts["stage1_relevant"],
        "stage2_done_articles": counts["stage2_done_articles"],
        "stage2_actor_rows": counts["stage2_actor_rows"],
    }
    if extra:
        snap.update(extra)

    tmp_status = PROGRESS_STATUS.with_suffix(".json.tmp")
    tmp_status.write_text(json.dumps(snap, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp_status, PROGRESS_STATUS)

    with PROGRESS_LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(snap, ensure_ascii=False) + "\n")

    if log_stdout:
        print(
            f"[{snap['timestamp']}] stage={stage} | elapsed={snap['elapsed_sec']:.1f}s | "
            f"S1={snap['stage1_done']}/{snap['stage1_total']} ({snap['stage1_pct']:.1f}%, rel={snap['stage1_relevant']}) | "
            f"S2={snap['stage2_done_articles']} arts ({snap['stage2_actor_rows']} actor rows)",
            flush=True,
        )
    return snap


def main() -> None:
    CP_DIR.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()

    # Suppress noisy per-request httpx logs; keep warnings/errors + our own progress lines.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    logging.getLogger("google_genai").setLevel(logging.WARNING)

    keys = nps.resolve_api_keys()
    max_workers = min(6, max(1, len(keys) // 2))
    print(f"[{_now_iso()}] Starting V4 full pipeline | labeler={LABELER_ID} | keys={len(keys)} (hidden) | max_workers={max_workers}", flush=True)

    df_raw = pd.read_csv(DATA_DIR / "news_dataset.csv")
    df_std, _ = nps.standardize_news_dataframe(df_raw)
    total_articles = len(df_std)
    print(f"[{_now_iso()}] Loaded news_dataset.csv: raw={len(df_raw)} rows, standardized={total_articles} rows", flush=True)

    cfg = nps.PipelineConfig(
        model_name=MODEL_NAME,
        labeler_override=LABELER_ID,
        consolidate_topics=True,
        use_llm_topic_consolidation=True,
        canonicalize_actor_names=True,
        skip_no_actor_articles=True,
        max_actor_content_chars=6000,
        max_workers=max_workers,
        inter_batch_delay_sec=0.5,
        checkpoint_dir="checkpoints",
        output_dir="outputs",
        persist_checkpoints=True,
    )

    stop_event = threading.Event()

    def _monitor_loop() -> None:
        while not stop_event.wait(30.0):
            counts = _read_checkpoint_counts()
            cur_stage = "STAGE_2_ACTORS" if counts["stage1_done"] >= total_articles else "STAGE_1_RELEVANCY"
            _write_snapshot(cur_stage, total_articles, t0, log_stdout=True)

    _write_snapshot("STARTING", total_articles, t0, extra={"key_pool_size": len(keys), "max_workers": max_workers})
    monitor = threading.Thread(target=_monitor_loop, daemon=True)
    monitor.start()

    try:
        runner = nps.NewsPipelineRunner(cfg)
        df_master, paths = runner.run(df_raw, export=True)
    except Exception as exc:
        stop_event.set()
        monitor.join(timeout=2.0)
        _write_snapshot(
            "FAILED",
            total_articles,
            t0,
            extra={"error_type": type(exc).__name__, "error": str(exc)[:400]},
            log_stdout=True,
        )
        raise
    else:
        stop_event.set()
        monitor.join(timeout=2.0)
        rel_arts = int(df_master.drop_duplicates(subset=["article_id"])["is_relevant_pred"].sum())
        actor_rows = int(df_master["actor_name"].fillna("").astype(str).str.strip().ne("").sum())
        unique_actors = int(df_master.loc[df_master["actor_name"].fillna("").astype(str).str.strip().ne(""), "actor_name"].nunique())
        final_extra = {
            "final_relevant_articles": rel_arts,
            "final_actor_rows": actor_rows,
            "final_unique_actors": unique_actors,
            "export_paths": paths,
        }
        snap = _write_snapshot("COMPLETED", total_articles, t0, extra=final_extra, log_stdout=True)
        print(f"[{snap['timestamp']}] COMPLETED in {snap['elapsed_sec']}s | relevant={rel_arts} | actor_rows={actor_rows} | unique_actors={unique_actors}", flush=True)
        print(json.dumps(paths, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()

