"""Run a YouTube labeling script with the model chosen on the dashboard's Settings page.

    python nlp/run_with_settings.py stance    [--config-id N] [script options...]
    python nlp/run_with_settings.py sentiment [--config-id N] [script options...]

The model, endpoint, API key and temperature come from ref.model_config (the active model, or
--config-id N). Every other option goes to the script unchanged, e.g. --limit 20, --dry-run,
--stub, --shards 3 --shard 0, --rpm 25. --model and --temperature are not allowed: change them
on the Settings page instead.

Results go to <script folder>/results/settings_runs/ unless you pass --out-dir, so they never mix
with files from runs started the old way. A run_meta_*.json is written next to them with the
model details (never the key), for whoever loads the results into ref.labeler / gold.

The original scripts (run_full_youtube.py, run_sentiment_full.py) are not modified and still
work exactly as before.
"""
import argparse
import importlib.util
import json
import re
import sys
from datetime import datetime
from pathlib import Path

NLP = Path(__file__).resolve().parent
sys.path.insert(0, str(NLP / "shared"))
from settings_client import SettingsClient, load_model_config  # noqa: E402

SCRIPTS = {
    "stance": NLP / "stance" / "youtube" / "run_full_youtube.py",
    "sentiment": NLP / "sentiment" / "youtube" / "run_sentiment_full.py",
}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("task", choices=sorted(SCRIPTS))
    ap.add_argument("--config-id", type=int, help="use this model config instead of the active one")
    args, rest = ap.parse_known_args()

    for flag in ("--model", "--temperature"):
        if any(a == flag or a.startswith(flag + "=") for a in rest):
            raise SystemExit(f"{flag} comes from the Settings page; don't pass it here")
    offline = "--stub" in rest or "--dry-run" in rest  # no API calls, so no key needed

    cfg = load_model_config(args.config_id, need_key=not offline)
    print(f"Settings: {cfg['display_name']} | {cfg['provider']} | {cfg['model_id']} | "
          f"endpoint: {cfg['base_url'] or 'provider default'} | temperature {cfg['temperature']}")

    script = SCRIPTS[args.task]
    if not any(a == "--out-dir" or a.startswith("--out-dir=") for a in rest):
        rest += ["--out-dir", str(script.parent / "results" / "settings_runs")]
    peek = argparse.ArgumentParser(add_help=False)
    peek.add_argument("--out-dir")
    out_dir = Path(peek.parse_known_args(rest)[0].out_dir)

    spec = importlib.util.spec_from_file_location(f"_labeling_{args.task}", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    # swap the client: the script still calls sv.GenAIClient(model, key, temperature, json_mode=...)
    sv = module.sv
    sv.GenAIClient = lambda model, api_key, temperature, json_mode=True: SettingsClient(
        cfg, fatal_error=sv.FatalAPIError, json_mode=json_mode)
    sv.get_api_key = lambda: cfg["api_key"] or ""

    started = datetime.now().astimezone()
    sys.argv = [str(script), "--model", cfg["model_id"], "--temperature", str(cfg["temperature"]), *rest]
    module.main()

    if offline:
        return
    prompt_config = getattr(module, "CONFIG_NAME", None)
    meta = {
        "task": args.task,
        "script": script.relative_to(NLP.parent).as_posix(),
        "prompt_config": prompt_config,
        "config_id": cfg["config_id"],
        "display_name": cfg["display_name"],
        "provider": cfg["provider"],
        "model_id": cfg["model_id"],
        "base_url": cfg["base_url"],
        "temperature": cfg["temperature"],
        "options": rest,
        "started_at": started.isoformat(timespec="seconds"),
        "finished_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        # suggested ref.labeler row for these results (name must be unique in ref.labeler)
        "labeler": {"name": f"{cfg['model_id']}__{prompt_config}", "labeler_type": "model",
                    "provider": cfg["provider"], "task": args.task, "prompt_version": prompt_config,
                    "temperature": cfg["temperature"]},
    }
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", cfg["model_id"])
    path = out_dir / f"run_meta_{args.task}__{safe}__{started:%Y%m%d_%H%M%S}.json"
    path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(f"Run details: {path}")


if __name__ == "__main__":
    main()
