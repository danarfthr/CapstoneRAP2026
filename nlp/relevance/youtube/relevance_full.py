"""Anotasi relevansi + kategori topik (prompt v3) untuk data YouTube penuh lewat OpenRouter atau AI Studio.

Default hanya menyaring komentar yang lolos v1 (comment_relevancy == True); --all untuk semuanya.
Hasil ditulis per batch ke preds_full.csv (tanpa teks komentar). Jalankan ulang perintah yang sama untuk
melanjutkan: komentar yang sudah punya hasil dilewati. Mention @username disamarkan sebelum dikirim.

Contoh (dari folder CapstoneRAP2026):
  python nlp/relevance/youtube/relevance_full.py --dry-run     # prompt + perkiraan biaya, tanpa API
  python nlp/relevance/youtube/relevance_full.py --limit 80    # uji coba 10 panggilan
  python nlp/relevance/youtube/relevance_full.py               # semua sisa
  python nlp/relevance/youtube/relevance_full.py --provider google   # gratis (free tier AI Studio), jauh lebih lama

API key: OPENROUTER_API_KEY. Untuk --provider google boleh banyak key sekaligus (konvensi pipeline News):
GEMINI_API_KEYS="k1,k2,k3" atau GEMINI_API_KEY_1, GEMINI_API_KEY_2, ...; satu key GEMMA juga cukup.
Model pipeline News: --provider google --model gemini-3.1-flash-lite --batch-size 20 (uji dulu di set gold).
Hasil tiap provider disimpan di folder terpisah (results/full_v3 dan results/full_v3_google).
"""
import argparse
import csv
import hashlib
import json
import os
import re
import sys
import threading
import time
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

import pandas as pd

import relevance_v2 as rv

HERE = rv.HERE
DEFAULT_INPUT = HERE.parents[3] / "Dataset" / "Output Relevansi" / "relevancy_labeled.csv"
PROMPT = HERE / "prompts" / "relevance_topic_youtube_v3.txt"
MENTION_RE = re.compile(r"@@?[\w.\-]+")
FIELDS = ["cid", "video_id", "relevan", "kategori", "alasan"]
# rentang harga USD per juta token (input, output) penyedia bf16/fp8, dicek 2026-12-25
PRICE_LOW, PRICE_HIGH = (0.07, 0.34), (0.14, 0.40)


class LockedThrottle(rv.Throttle):
    """Throttle free tier yang aman dipakai beberapa thread."""

    def __init__(self, rpm: int, tpm: int, min_gap: float):
        super().__init__(rpm, tpm, min_gap)
        self.lock = threading.Lock()

    def wait(self, tokens: int) -> None:
        with self.lock:
            super().wait(tokens)


def env_keys() -> list:
    """Semua API key AI Studio dari environment, tanpa duplikat. Nilai key tidak pernah dicetak."""
    names = ["GEMINI_API_KEYS"]
    names += [f"{prefix}{i}" for i in range(1, 21) for prefix in ("GEMINI_API_KEY_", "GEMMA_")]
    names += ["GEMMA", "GOOGLE_API_KEY", "GEMINI_API_KEY"]
    keys = []
    for name in names:
        keys += [k.strip("\"'") for k in re.split(r"[,;\s]+", os.environ.get(name, "")) if k.strip("\"'")]
    return list(dict.fromkeys(keys))


class KeyPool:
    """Menggilir beberapa API key; tiap key punya throttle sendiri. Key yang ditolak dikeluarkan dari giliran."""

    def __init__(self, keys: list, model: str, temperature: float, rpm: int, tpm: int, make_client=rv.GenAIClient):
        self.slots = [(n, make_client(model, key, temperature), LockedThrottle(rpm, tpm, 2.0))
                      for n, key in enumerate(keys, 1)]
        self.turn = 0
        self.lock = threading.Lock()

    def generate(self, prompt: str) -> str:
        with self.lock:
            if not self.slots:
                raise rv.FatalAPIError("semua API key ditolak")
            slot = self.slots[self.turn % len(self.slots)]
            self.turn += 1
        n, client, throttle = slot
        throttle.wait(rv.est_tokens(prompt))
        try:
            return client.generate(prompt)
        except rv.FatalAPIError:
            with self.lock:
                if slot in self.slots:
                    self.slots.remove(slot)
                left = len(self.slots)
            if not left:
                raise
            raise RuntimeError(f"key ke-{n} ditolak dan dilewati ({left} key tersisa)")


class NoThrottle:
    """Tanpa pembatas di luar klien: OpenRouter berbayar tidak membatasi, KeyPool membatasi sendiri."""

    def wait(self, tokens: int) -> None:
        pass


def load_items(path: Path, vctx: dict, include_all: bool) -> list:
    d = pd.read_csv(path, dtype=str, keep_default_na=False)
    if not include_all:
        d = d[d["comment_relevancy"] == "True"]
    d = d.drop_duplicates("cid")
    items = []
    for r in d.itertuples(index=False):
        v = vctx.get(r.video_id, {})
        text = MENTION_RE.sub("@USER", r.text)
        items.append({
            "cid": r.cid,
            "text": re.sub(r"\s+", " ", text).strip()[:600],
            "is_reply": r.reply == "True",
            "video_id": r.video_id,
            "title": v.get("title") or r.video_title,
            "channel": v.get("channel", ""),
            "desc": v.get("desc", ""),
            "tags": v.get("tags", ""),
        })
    return sorted(items, key=lambda x: x["video_id"])  # satu video berkumpul dalam batch yang sama


def check_meta(path: Path, meta: dict, has_preds: bool) -> None:
    """Menolak melanjutkan bila pengaturan berubah, supaya satu berkas hasil tidak tercampur."""
    if has_preds and path.exists():
        old = json.loads(path.read_text(encoding="utf-8"))
        diff = {k: (old.get(k), v) for k, v in meta.items() if old.get(k) != v}
        if diff:
            raise SystemExit(f"Pengaturan berbeda dari run sebelumnya (lama, baru): {diff}\n"
                             "Pakai --out-dir lain, atau samakan pengaturannya.")
    path.write_text(json.dumps(meta, indent=2), encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", default=str(DEFAULT_INPUT))
    ap.add_argument("--video-context", default=str(rv.SHARED / "video_context.csv"))
    ap.add_argument("--out-dir", help="default: results/full_v3 (openrouter) atau results/full_v3_google")
    ap.add_argument("--provider", default="openrouter", choices=["openrouter", "google"])
    ap.add_argument("--all", action="store_true", help="termasuk komentar yang ditolak v1")
    ap.add_argument("--model", help="default: google/gemma-4-26b-a4b-it (google: gemma-4-26b-a4b-it)")
    ap.add_argument("--temperature", type=float, default=0.0)
    rv.add_openrouter_args(ap)
    ap.add_argument("--batch-size", type=int, default=8, help="8 = ukuran yang dievaluasi pada set gold")
    ap.add_argument("--workers", type=int, help="panggilan paralel (default openrouter: 8, google: 3 per key)")
    ap.add_argument("--rpm", type=int, help="google, per key (default gemma: 25, model lain: 10)")
    ap.add_argument("--tpm", type=int, help="google, per key (default gemma: 13000, model lain: 200000)")
    ap.add_argument("--max-retries", type=int, default=6)
    ap.add_argument("--max-cost", type=float, default=5.0, help="berhenti bila biaya run ini melewati sekian USD")
    ap.add_argument("--limit", type=int, help="proses N komentar yang tersisa saja")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--stub", action="store_true", help="model palsu untuk menguji alur, tanpa API")
    args = ap.parse_args()

    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    free = args.provider == "google"
    args.model = args.model or ("gemma-4-26b-a4b-it" if free else "google/gemma-4-26b-a4b-it")
    gemma = args.model.startswith("gemma")
    args.rpm = args.rpm or (25 if gemma else 10)
    args.tpm = args.tpm or (13000 if gemma else 200000)
    keys = env_keys() if free else []
    args.workers = args.workers or (min(3 * max(1, len(keys)), 24) if free else 8)
    args.out_dir = args.out_dir or str(HERE / "results" / ("full_v3_google" if free else "full_v3"))
    # free tier sering 503 beruntun; jangan cepat menyerah saat ditinggal semalaman
    max_empty = 30 if free else 10
    if args.stub:
        rv.SLEEP_SCALE = 0.0
        args.model = "stub"

    template = PROMPT.read_text(encoding="utf-8")
    items = load_items(Path(args.input), rv.load_video_context(Path(args.video_context)), args.all)
    out_dir = Path(args.out_dir)
    preds_file = out_dir / "preds_full.csv"
    done = set()
    if preds_file.exists():
        done = set(pd.read_csv(preds_file, dtype=str, keep_default_na=False)["cid"])
    todo = [it for it in items if it["cid"] not in done]
    if args.limit:
        todo = todo[:args.limit]
    size = args.batch_size
    batches = [[dict(it, i=k) for k, it in enumerate(todo[s:s + size])] for s in range(0, len(todo), size)]
    print(f"{len(items)} komentar | sudah ada {len(done)} | diproses sekarang {len(todo)} "
          f"dalam {len(batches)} panggilan | model {args.model}")
    if not batches:
        return

    if args.dry_run:
        tok_in = sum(len(rv.build_prompt(template, b, "v2", "full")) / 3.0 for b in batches)
        tok_out = 70 * len(todo)
        lo, hi = [(tok_in * p[0] + tok_out * p[1]) / 1e6 for p in (PRICE_LOW, PRICE_HIGH)]
        print(rv.build_prompt(template, batches[0], "v2", "full"))
        if free:
            n_keys = max(1, len(keys))
            hours = max(len(batches) / args.rpm, (tok_in + tok_out) / args.tpm) / 60 / n_keys
            print(f"\nPerkiraan: {len(batches)} panggilan, {n_keys} key, minimal ±{hours:.1f} jam "
                  "tanpa panggilan ulang dan tanpa batas kuota harian")
        else:
            print(f"\nPerkiraan: ±{tok_in / 1e6:.1f} juta token input, ±{tok_out / 1e6:.1f} juta output "
                  f"-> ${lo:.2f}-${hi:.2f} tanpa reasoning dan tanpa panggilan ulang")
        return

    if args.stub:
        client, throttle = rv.StubClient(), NoThrottle()
    elif free:
        keys = keys or [rv.get_api_key()]  # Colab Secrets, atau berhenti dengan petunjuk
        client = KeyPool(keys, args.model, args.temperature, args.rpm, args.tpm)
        throttle = NoThrottle()  # pembatas ada di dalam KeyPool, per key
        print(f"{len(keys)} API key | {args.workers} panggilan paralel")
    else:
        client = rv.OpenRouterClient(args.model, rv.get_openrouter_key(), args.temperature,
                                     args.reasoning, args.quantizations)
        throttle = NoThrottle()

    out_dir.mkdir(parents=True, exist_ok=True)
    check_meta(out_dir / "meta.json", {
        "provider": args.provider, "model": args.model, "prompt_sha1": hashlib.sha1(template.encode("utf-8")).hexdigest(),
        "batch_size": size, "temperature": args.temperature, "reasoning": None if free else args.reasoning,
        "quantizations": None if free else args.quantizations}, bool(done))

    lock = threading.Lock()
    new_file = not preds_file.exists()
    out = preds_file.open("a", encoding="utf-8", newline="")
    writer = csv.DictWriter(out, fieldnames=FIELDS)
    if new_file:
        writer.writeheader()

    stats, kategori = Counter(), Counter()

    def work(n: int, batch: list):
        got, _ = rv.classify_batch(client, throttle, template, "v2", "full", batch,
                                   args.max_retries, f"b{n}")
        with lock:  # simpan segera setelah batch selesai
            for it in batch:
                if it["i"] in got:
                    rel, alasan, kat = got[it["i"]]
                    writer.writerow({"cid": it["cid"], "video_id": it["video_id"], "relevan": int(rel),
                                     "kategori": kat, "alasan": alasan})
                    stats["ok"] += 1
                    stats["relevan"] += int(rel)
                    if rel:
                        kategori[kat] += 1
            out.flush()
        return len(got)

    queue = iter(enumerate(batches, 1))
    pool = ThreadPoolExecutor(max_workers=args.workers)
    running, finished, empty_streak, stop, start = set(), 0, 0, "", time.time()
    try:
        while True:
            while not stop and len(running) < args.workers:
                nxt = next(queue, None)
                if nxt is None:
                    break
                running.add(pool.submit(work, *nxt))
            if not running:
                break
            ready, running = wait(running, timeout=1, return_when=FIRST_COMPLETED)
            for f in ready:
                finished += 1
                empty_streak = 0 if f.result() else empty_streak + 1
                cost = getattr(client, "cost", 0.0)
                if finished % (5 if free else 20) == 0 or finished == len(batches):
                    eta = (time.time() - start) / finished * (len(batches) - finished) / 60
                    print(f"  {finished}/{len(batches)} batch | {stats['ok']} terbaca | ${cost:.3f} "
                          f"| sisa ±{eta:.0f} menit")
                if cost > args.max_cost:
                    stop = f"biaya melewati --max-cost ${args.max_cost}"
                if empty_streak >= max_empty:
                    stop = f"{max_empty} batch berturut-turut gagal total (server penuh atau kuota habis)"
    except KeyboardInterrupt:
        with lock:
            out.close()
        print("\nDihentikan. Hasil yang sudah selesai tersimpan; jalankan ulang untuk melanjutkan.")
        os._exit(130)  # jangan menunggu thread yang sedang backoff
    except rv.FatalAPIError as e:
        with lock:
            out.close()
        print(f"\nGagal permanen: {e}")
        os._exit(1)
    pool.shutdown()
    out.close()

    if stop:
        print(f"\nBERHENTI: {stop}.")
    missing = len(todo) - stats["ok"]
    print(f"\nRun ini: {stats['ok']} terbaca ({stats['relevan']} relevan), {missing} belum terisi"
          + (" -> jalankan ulang perintah yang sama" if missing else ""))
    if kategori:
        print("Kategori:", dict(kategori.most_common()))
    if isinstance(client, rv.OpenRouterClient):
        print(f"Biaya run ini: ${client.cost:.4f} | penyedia: {dict(client.providers)}")
    print(f"Hasil: {preds_file}")


if __name__ == "__main__":
    main()
