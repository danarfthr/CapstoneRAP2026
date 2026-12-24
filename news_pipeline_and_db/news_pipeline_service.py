"""
Web-Ready & Colab-Ready NLP News Pipeline Service
=================================================
Revises the FINALIZED news relevancy, actor extraction, verbatim grounding, and
stance detection pipeline for:
1. Full-dataset execution (`news_dataset.csv`, 20,205+ articles) via Two-Stage Cascade.
2. Unlimited rate-limit / transient retries with an incrementing pause system.
3. Live `tqdm.auto` progress bars and true per-batch incremental checkpointing.
4. Model-keyed + prompt-fingerprinted `labeler_id` isolation so changing models or
   adding custom prompts triggers a clean full run without reusing stale checkpoints.
5. Runtime configurability (model selection, user API key, layered custom prompt)
   and normalized outputs aligned with `CapstoneRAP2026/integration/all`.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from difflib import SequenceMatcher
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
import threading
from typing import Any, Callable, Dict, List, Literal, Optional, Sequence, Tuple

import pandas as pd
from pydantic import BaseModel, Field
from tqdm.auto import tqdm

logger = logging.getLogger(__name__)

# =============================================================================
# 1. Base Prompts, Domain Pre-Filter & KWIC Context Compression (from prompts_v2)
# =============================================================================

RELEVANCY_SYSTEM_INSTRUCTION = """Anda adalah analis kebijakan energi dan infrastruktur kelistrikan Indonesia tingkat pakar.
Tujuan utama proyek ini adalah mengukur sentimen/opini masyarakat dan tokoh penting terhadap:
- PLTU (Pembangkit Listrik Tenaga Uap / batubara) di Indonesia, ATAU
- PLTN (Pembangkit Listrik Tenaga Nuklir) di Indonesia.

Tugas Anda adalah mengklasifikasikan setiap artikel berita:
1. `relevancy` (`true` atau `false`)
2. `discussion_topic` (label topik diskusi fleksibel, 2-4 kata Title Case Bahasa Indonesia, sesuai isi artikel yang masuk; kosong `""` jika `relevancy = false`)
3. `has_actor_statement` (`true` jika artikel memuat kutipan/pendapat tokoh, pejabat, pakar, aktivis, warga, atau kolom opini; `false` jika murni deskriptif/data tanpa narasumber). Jika artikel merupakan kolom opini / esai / tajuk rencana (memuat argumen penulis atau profil/byline penulis di awal/akhir teks), WAJIB isi `has_actor_statement = true`.

PANDUAN KLASIFIKASI RELEVANSI:
1. RELEVAN (`relevancy = true`): Artikel secara substantif membahas kebijakan, operasional, kapasitas, emisi, polusi udara, dampak kesehatan, co-firing biomassa, pasokan batubara untuk PLTU, pensiun dini PLTU, pendanaan/investasi, penolakan/dukungan warga/tokoh, riset/pengembangan, atau rencana pembangunan PLTN/reaktor SMR/thorium di Indonesia.
2. TIDAK RELEVAN (`relevancy = false`):
   - Pemanfaatan limbah/abu PLTU (FABA) untuk *material bangunan, paving block, batako, beton, jalan, fasilitas umum, kawasan industri*, atau kegiatan *CSR / bedah rumah / pemberdayaan UMKM / pengelolaan sampah* tanpa pembahasan isu, kebijakan, emisi, atau sikap terhadap PLTU.
   - Kebijakan *green banking / ESG perbankan umum* yang tidak membahas proyek, pendanaan, atau kebijakan PLTU/PLTN secara spesifik.
   - Berita efisiensi/pemotongan anggaran lembaga atau berita kriminal/hukum/penyelundupan umum di mana PLTU, PLTN, nuklir, atau mineral radioaktif hanya disebut pasif sebagai konteks/barang bukti.
   - Berita murni luar negeri (mis. penemuan thorium di China, PLTN asing, kecelakaan tambang asing) tanpa kaitan langsung dengan kebijakan atau opini Indonesia.
   - Artikel edukasi/ensiklopedia umum ("Apa itu...", "Sumber energi terbesar...") tanpa konteks kebijakan atau sikap terhadap PLTU/PLTN Indonesia.
   - Berita energi lain (PLTS, PLTA, PLTP, PLTSa, PLTMH, kendaraan listrik) di mana PLTU/PLTN bukan fokus pembahasan.

PANDUAN `discussion_topic` (FLEKSIBEL):
- Tentukan topik diskusi utama secara ringkas (2-4 kata, Title Case) berdasarkan isi artikel aktual, bukan dari keyword pencarian crawler.
- Contoh referensi (boleh dipakai jika cocok, atau buat label baru yang lebih akurat sesuai artikel yang masuk):
  "Pembangunan & Infrastruktur", "Riset & Teknologi", "Kebijakan & Regulasi", "Lingkungan & Kesehatan",
  "Ekonomi & Pendanaan", "Penolakan & Dampak Sosial", "Operasional & Pasokan", "Pensiun Dini & Transisi".
- Jika `relevancy = false`, isi `discussion_topic` dengan string kosong `""`.
"""

ACTOR_SYSTEM_INSTRUCTION = """Anda adalah sistem Information Extraction (IE) dan Argument Mining tingkat pakar untuk analisis kebijakan publik dan transisi energi di Indonesia (fokus PLTU Batubara vs PLTN Nuklir).
Tugas Anda adalah mengekstrak tokoh/aktor kunci beserta bukti kutipan verbatim, target isu aktual (`PLTU`, `PLTN`, atau `UMUM`) yang benar-benar dibahas di dalam pernyataannya, serta sikap (stance) terhadap target tersebut.

### PANDUAN OPERASIONAL & ATURAN EKSTRAKSI:
1. **Definisi Aktor**:
   - Tokoh perorangan, pejabat pemerintah, pimpinan BUMN/swasta, pakar/akademisi, aktivis LSM, atau saksi warga yang membuat pernyataan eksplisit terkait energi.
   - **KOLOM OPINI / TAJUK RENCANA**: Jika artikel merupakan opini/analisis (kolom opini), maka **penulis artikel tersebut** (yang namanya dan profilnya tercantum di byline atau akhir teks) adalah **Aktor Utama** dengan `speech_act_type: AUTHOR_OPINION`.
   - **Bukan Aktor**: Nama tokoh yang hanya disebut secara pasif sebagai objek pembicaraan orang lain.
   - **Konsolidasi Per Pasangan (Tokoh, `target_topic`)**: Jangan memaksa seluruh artikel mengikuti satu keyword crawler. Jika seorang tokoh menyampaikan sikap berbeda terhadap `PLTU` dan `PLTN` dalam artikel yang sama (mis. `OPPOSE` PLTU sekaligus `SUPPORT` PLTN), hasilkan 2 entri terpisah dengan `target_topic` masing-masing. Untuk pasangan `(actor_name, target_topic)` yang sama, pilih tepat 1 kutipan paling representatif.

2. **Atribusi Tuturan (Speech Act & Verbatim Evidence)**:
   - `verbatim_evidence` WAJIB merupakan cuplikan teks ASLI yang ada di dalam artikel (substring persis). DILARANG memparafrase.
   - Pisahkan antara orang yang berbicara (Aktor) dan target isu yang dibicarakan (`PLTU`, `PLTN`, atau `UMUM`).

3. **Klasifikasi Sikap (Target-Dependent Stance Classification — Multi-Target)**:
   - Tentukan `target_topic` secara mandiri dari isi kutipan tokoh (`PLTU` untuk pembangkit uap/batubara, `PLTN` untuk pembangkit/reaktor nuklir/thorium/SMR, atau `UMUM` jika membahas transisi energi/kelistrikan lintas keduanya tanpa menyebut spesifik satu teknologi).
   - Evaluasi sikap tokoh SECARA KHUSUS terhadap `target_topic` yang benar-benar dibahas dalam kutipannya:
     * `SUPPORT`: Mendukung eksistensi, investasi, kelanjutan operasi, atau teknologi pada `target_topic` tersebut.
     * `OPPOSE`: Mengkritik, memprotes dampak polusi/lingkungan, menolak proyek, atau mendesak penghentian/pensiun dini pada `target_topic` tersebut.
     * `NEUTRAL`: Bersifat prosedural, netral, regulatori, informatif, atau data faktual tanpa keberpihakan normatif yang jelas.

4. Jika artikel tidak memuat pernyataan sikap dari tokoh perorangan, kembalikan `actors: []`.
"""

STRONG_DOMAIN_KEYWORDS = [
    r"\bpltu\b",
    r"\bpltn\b",
    r"tenaga\s+uap",
    r"co-?firing",
    r"pembangkit\s+(?:listrik\s+)?(?:tenaga\s+)?(?:uap|batu\s*bara|nuklir)",
    r"reaktor\s+(?:nuklir|daya|modular|smr|kartini|serpong)",
    r"\bsmr\b",
    r"\bjetp\b",
    r"\betm\b",
]
WEAK_DOMAIN_KEYWORDS = [
    r"\bnuklir\b",
    r"thorium",
    r"batu\s*bara",
    r"pensiun\s+dini",
    r"transisi\s+energi",
    r"bauran\s+energi",
    r"\bbatan\b",
    r"\bbapeten\b",
]
STRONG_DOMAIN_REGEX = re.compile("|".join(STRONG_DOMAIN_KEYWORDS), re.IGNORECASE)
WEAK_DOMAIN_REGEX = re.compile("|".join(WEAK_DOMAIN_KEYWORDS), re.IGNORECASE)
ENERGY_PREFILTER_REGEX = re.compile("|".join(STRONG_DOMAIN_KEYWORDS + WEAK_DOMAIN_KEYWORDS), re.IGNORECASE)

CONTEXT_ANCHOR_REGEX = re.compile(
    r"\b(?:indonesia|ri|pln|esdm|brin|ruptl|nusantara|jawa|sumatera|kalimantan|"
    r"sulawesi|bangka|muria|suralaya|paiton|cirebon|batang|celukan|banten|jakarta)\b",
    re.IGNORECASE,
)
POWER_ANCHOR_REGEX = re.compile(
    r"\b(?:listrik|kelistrikan|pembangkit|energi|reaktor|nuklir|pltu|pltn|"
    r"emisi|polusi|dekarbonisasi|nze|net\s+zero)\b",
    re.IGNORECASE,
)
FABA_DERIVATIVE_NOISE_REGEX = re.compile(
    r"(?:paving\s*block|batako|bedah\s+rumah|material\s+bangunan|bahan\s+bangunan|"
    r"(?:faba|abu\s+pltu).{0,80}(?:beton|semen|jalan|fasilitas\s+umum|infrastruktur|umkm|csr|pemberdayaan)|"
    r"(?:beton|semen|jalan|fasilitas\s+umum|infrastruktur|umkm|csr|pemberdayaan).{0,80}(?:faba|abu\s+pltu))",
    re.IGNORECASE,
)
SUBSTANTIVE_POLICY_CUE_REGEX = re.compile(
    r"(?:pensiun\s+dini|emisi|polusi|pencemaran|transisi\s+energi|bauran\s+energi|"
    r"pembangunan\s+(?:plt|nuklir)|investasi\s+plt|keselamatan\s+nuklir|reaktor|"
    r"smr|ruptl|jetp|tolak\s+plt|penolakan\s+plt|moratorium|\bpltn\b|"
    r"biaya\s+operasional\s+pltu|tarif\s+listrik|pasokan\s+batu\s*bara|"
    r"harga\s+batu\s*bara|kapasitas\s+pltu|pembangkit\s+listrik\s+tenaga\s+uap)",
    re.IGNORECASE,
)
BOILERPLATE_LINE_REGEX = re.compile(
    r"^\s*(?:"
    r"baca\s+juga\s*:.*|"
    r"lihat\s+juga\s*:.*|"
    r"simak\s+(?:juga\s+)?(?:video|berita)\b.*|"
    r"tonton\s+juga\s+video\b.*|"
    r"\[gambas:.*\]|"
    r"baca\s+artikel\s+.*|"
    r"advertisement|"
    r"scroll\s+to\s+continue\s+with\s+content|"
    r"halaman\s+selanjutnya|"
    r"dapatkan\s+informasi\s+.*|"
    r"artikel\s+ini\s+telah\s+tayang\s+.*"
    r")\s*$",
    re.IGNORECASE,
)
SPEECH_OR_ENERGY_REGEX = re.compile(
    r'["“”]|'
    r"\b(?:kata|ujar|ungkap|jelas|tegas|nilai|menilai|sebut|menyebut|tandas|imbuh|tambah|"
    r"papar|sampaikan|menyampaikan|mengatakan|menjelaskan|menegaskan|menuturkan|"
    r"mengungkapkan|menurut|dikutip|berpendapat|menyatakan|kritik|protes|tolak|dukung|"
    r"dorong|minta|desak|harap|pltu|pltn|nuklir|batu\s*bara|reaktor|smr|thorium|pln|"
    r"esdm|brin|bapeten|batan|walhi|iesr|transisi\s+energi|pensiun\s+dini|emisi|polusi)\b",
    re.IGNORECASE,
)


def clean_article_boilerplate(text: str) -> str:
    """Remove standalone portal boilerplate lines while preserving article paragraphs verbatim."""
    raw = re.sub(r"\r\n|\r", "\n", str(text or ""))
    kept_lines: List[str] = []
    for line in raw.split("\n"):
        if BOILERPLATE_LINE_REGEX.match(line.strip()):
            continue
        kept_lines.append(line.rstrip())
    cleaned = "\n".join(kept_lines)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def passes_local_domain_filter(title: str, content: str) -> bool:
    """Zero-token Stage 1A Two-Tier Co-occurrence domain gate."""
    cleaned_content = clean_article_boilerplate(content)
    combined_text = f"{title or ''} {cleaned_content}"
    if FABA_DERIVATIVE_NOISE_REGEX.search(combined_text) and not SUBSTANTIVE_POLICY_CUE_REGEX.search(combined_text):
        return False
    if STRONG_DOMAIN_REGEX.search(combined_text):
        return True
    if (
        WEAK_DOMAIN_REGEX.search(combined_text)
        and CONTEXT_ANCHOR_REGEX.search(combined_text)
        and POWER_ANCHOR_REGEX.search(combined_text)
    ):
        return True
    return False


QUOTE_OR_SPEECH_VERB_REGEX = re.compile(
    r'["“”]|'
    r"\b(?:kata|ujar|ungkap|jelas|tegas|nilai|menilai|sebut|menyebut|tandas|imbuh|tambah|"
    r"papar|sampaikan|menyampaikan|mengatakan|menjelaskan|menegaskan|menuturkan|"
    r"mengungkapkan|menurut|dikutip|berpendapat|menyatakan|kritik|protes|tolak|dukung|"
    r"dorong|minta|desak|harap)\b",
    re.IGNORECASE,
)


def prune_long_article_paragraphs(content: str, max_chars: int = 6000) -> str:
    """Boilerplate-clean and prune very long articles at sentence/paragraph boundaries without paraphrasing."""
    cleaned = clean_article_boilerplate(content)
    if len(cleaned) <= max_chars:
        return cleaned
    paras = [p.strip() for p in re.split(r"\n+", cleaned) if p.strip()]
    if len(paras) <= 4:
        sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", cleaned) if s.strip()]
        if len(sents) <= 4:
            if max_chars <= 3:
                return cleaned[:max_chars]
            half = max_chars // 2
            return f"{cleaned[:half]} {cleaned[-(max_chars - half - 1):]}"
        n_s = len(sents)
        anchor_order = list(dict.fromkeys([0, 1, 2, n_s - 2, n_s - 1]))
        chosen: List[int] = []
        chosen_set = set()
        total = 0
        for idx in anchor_order:
            s = sents[idx]
            cost = len(s) + (1 if chosen else 0)
            if total + cost <= max_chars:
                chosen.append(idx)
                chosen_set.add(idx)
                total += cost
        quote_mid = [i for i in range(n_s) if i not in chosen_set and QUOTE_OR_SPEECH_VERB_REGEX.search(sents[i])]
        energy_mid = [
            i for i in range(n_s)
            if i not in chosen_set and i not in quote_mid and SPEECH_OR_ENERGY_REGEX.search(sents[i])
        ]
        for idx in quote_mid + energy_mid:
            s = sents[idx]
            cost = len(s) + (1 if chosen else 0)
            if total + cost <= max_chars:
                chosen.append(idx)
                chosen_set.add(idx)
                total += cost
        if not chosen:
            return cleaned[:max_chars]
        return " ".join(sents[i] for i in sorted(chosen))

    n_p = len(paras)
    anchor_order = list(dict.fromkeys([0, 1, n_p - 2, n_p - 1]))
    chosen_p: List[int] = []
    chosen_p_set = set()
    total = 0
    for idx in anchor_order:
        p = paras[idx]
        cost = len(p) + (1 if chosen_p else 0)
        if total + cost <= max_chars:
            chosen_p.append(idx)
            chosen_p_set.add(idx)
            total += cost
    for i in range(n_p):
        if i in chosen_p_set or not SPEECH_OR_ENERGY_REGEX.search(paras[i]):
            continue
        p = paras[i]
        cost = len(p) + (1 if chosen_p else 0)
        if total + cost <= max_chars:
            chosen_p.append(i)
            chosen_p_set.add(i)
            total += cost
    if not chosen_p:
        return cleaned[:max_chars]
    return "\n".join(paras[i] for i in sorted(chosen_p))


def split_into_sentences(text: str) -> List[str]:
    """Split article body into clean sentences."""
    clean = re.sub(r"\r\n|\r", "\n", str(text or ""))
    paragraphs = [p.strip() for p in clean.split("\n") if p.strip()]
    sentences: List[str] = []
    for p in paragraphs:
        for s in re.split(r"(?<=[.!?])\s+", p):
            s_clean = s.strip()
            if len(s_clean) > 10:
                sentences.append(s_clean)
    return sentences


def extract_condensed_context(title: str, content: str, max_words: int = 300) -> str:
    """Extract headline + lead sentences + KWIC windows + tail anchor (opinion bylines/bios)."""
    title_str = str(title or "").strip()
    cleaned_content = clean_article_boilerplate(content)
    # Strip inline Gambas video trailers so trailing author bios stay visible.
    cleaned_content = re.sub(r"\s*Tonton\s+juga\s+video\b.*?\[Gambas:[^\]]+\]", "", cleaned_content, flags=re.IGNORECASE).strip()
    sentences = split_into_sentences(cleaned_content)
    if not sentences:
        fallback = cleaned_content[: max_words * 6]
        return f"{title_str}\n{fallback}" if title_str else fallback

    n_s = len(sentences)
    title_words = len(title_str.split())
    avail_words = max(0, max_words - title_words)

    # Reserve up to ~55 words for the last 2-3 sentences (opinion bylines / author profiles).
    tail_budget = min(55, max(0, avail_words // 3))
    tail_indices: List[int] = []
    tail_words = 0
    for idx in range(n_s - 1, max(-1, n_s - 4), -1):
        w_len = len(sentences[idx].split())
        if tail_words + w_len <= tail_budget:
            tail_indices.append(idx)
            tail_words += w_len
        elif not tail_indices and avail_words > 0:
            # Always keep a truncated snippet of the very last sentence if it's long.
            tail_indices.append(idx)
            tail_words = min(w_len, tail_budget)
            break
        else:
            break
    tail_set = set(tail_indices)

    selected = set(range(min(3, n_s))) - tail_set
    for i, s in enumerate(sentences):
        if ENERGY_PREFILTER_REGEX.search(s):
            selected.add(max(0, i - 1))
            selected.add(i)
            selected.add(min(n_s - 1, i + 1))
    selected -= tail_set

    body_budget = max(0, avail_words - tail_words)
    kept_indices: List[int] = []
    body_words = 0
    for idx in sorted(selected):
        s = sentences[idx]
        w_len = len(s.split())
        if body_words + w_len > body_budget:
            remaining = body_budget - body_words
            if remaining > 10:
                kept_indices.append(idx)
                body_words += remaining
            break
        kept_indices.append(idx)
        body_words += w_len

    final_order = sorted(set(kept_indices) | tail_set)
    extracted: List[str] = []
    word_count = title_words
    for idx in final_order:
        s = sentences[idx]
        s_words = s.split()
        w_len = len(s_words)
        if idx in tail_set:
            remaining = max_words - word_count
            if remaining <= 0:
                continue
            if w_len > remaining:
                extracted.append(" ".join(s_words[-remaining:]))
                word_count += remaining
            else:
                extracted.append(s)
                word_count += w_len
        else:
            if word_count + w_len > max_words:
                remaining = max_words - word_count
                if remaining > 10:
                    extracted.append(" ".join(s_words[:remaining]) + "...")
                    word_count += remaining
                continue
            extracted.append(s)
            word_count += w_len

    body = "\n".join(extracted)
    return f"{title_str}\n{body}" if title_str else body


def compose_system_instruction(base_instruction: str, custom_prompt: str = "") -> str:
    """Layer user custom prompt on top of base rubric while preserving output schema."""
    extra = (custom_prompt or "").strip()
    if not extra:
        return base_instruction
    return (
        f"{base_instruction.rstrip()}\n\n"
        "=== INSTRUKSI TAMBAHAN PENGGUNA (ON TOP OF BASE RUBRIC) ===\n"
        f"{extra}\n"
        "Catatan: Tetap patuhi struktur JSON schema dan ID dokumen input yang diminta.\n"
    )


# =============================================================================
# 2. Pydantic Schemas & Tolerant Parsers
# =============================================================================

class RelevancyItem(BaseModel):
    id: int = Field(description="ID baris dokumen artikel berita.")
    relevancy: bool = Field(description="True jika relevan terhadap opini/kebijakan PLTU/PLTN di Indonesia; False jika tidak.")
    confidence: float = Field(description="Tingkat keyakinan model antara 0.0 hingga 1.0.", ge=0.0, le=1.0)
    discussion_topic: str = Field(
        default="",
        description="Topik diskusi ringkas 2-4 kata Title Case sesuai isi artikel (fleksibel); kosong '' jika tidak relevan.",
    )
    has_actor_statement: bool = Field(
        default=True,
        description="True jika artikel memuat kutipan/pendapat tokoh, pejabat, pakar, aktivis, warga, atau opini; False jika murni deskriptif tanpa narasumber.",
    )
    reasoning: str = Field(description="Penjelasan ringkas 1 kalimat mengapa artikel relevan atau tidak relevan.")


class RelevancyBatchResponse(BaseModel):
    results: List[RelevancyItem]


class DetectedActor(BaseModel):
    actor_name: str = Field(description="Nama lengkap tokoh atau individu yang dikutip atau menyatakan pandangan.")
    role_or_affiliation: str = Field(description="Jabatan, institusi, atau peran tokoh.")
    target_topic: Literal["PLTU", "PLTN", "UMUM"] = Field(description="Target fokus: 'PLTU', 'PLTN', atau 'UMUM'.")
    speech_act_type: Literal["DIRECT_QUOTE", "INDIRECT_SPEECH", "AUTHOR_OPINION"] = Field(description="Bentuk tuturan.")
    verbatim_evidence: str = Field(description="Kutipan langsung persis (verbatim quote) dari teks artikel asli.")
    stance: Literal["SUPPORT", "OPPOSE", "NEUTRAL"] = Field(description="Sikap tokoh: 'SUPPORT', 'OPPOSE', atau 'NEUTRAL'.")
    rationale: str = Field(description="Penjelasan ringkas 1 kalimat mengapa bukti mencerminkan sikap.")


class ArticleActorDetection(BaseModel):
    id: int = Field(description="ID baris dokumen artikel.")
    actors: List[DetectedActor] = Field(default_factory=list)


class BatchActorDetectionResponse(BaseModel):
    results: List[ArticleActorDetection]


class TopicConsolidationMapping(BaseModel):
    raw_topic: str = Field(description="Label topik asli sebelum konsolidasi.")
    canonical_topic: str = Field(description="Label topik kanonik ringkas 2-4 kata Title Case.")


class TopicConsolidationResponse(BaseModel):
    mappings: List[TopicConsolidationMapping] = Field(default_factory=list)


FENCE_RE = re.compile(r"```(?:json)?", re.IGNORECASE)


def _extract_json_candidates(text: str) -> List[Any]:
    """Extract JSON objects/arrays from raw text, tolerating markdown fences and trailing prose."""
    if not text:
        return []
    cleaned = FENCE_RE.sub("", text).strip()
    decoder = json.JSONDecoder()
    candidates: List[Any] = []
    for m in re.finditer(r"[\[{]", cleaned):
        try:
            obj, _ = decoder.raw_decode(cleaned[m.start():])
            candidates.append(obj)
        except json.JSONDecodeError:
            continue
    return candidates


def _coerce_bool(val: Any) -> Optional[bool]:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        s = val.strip().lower()
        if s in {"true", "1", "yes", "ya", "relevan", "relevant"}:
            return True
        if s in {"false", "0", "no", "tidak", "tidak relevan", "irrelevant"}:
            return False
    return None


_TOPIC_ACRONYMS = {
    "pltu", "pltn", "smr", "pln", "brin", "esdm", "jetp", "faba",
    "nze", "ri", "ruptl", "bumn", "batan", "bapeten", "iaea", "csr", "etm",
}
_TOPIC_SYNONYM_MAP = {
    "penghentian dini pltu": "Pensiun Dini & Transisi",
    "pensiun dini pltu": "Pensiun Dini & Transisi",
    "transisi energi & pensiun dini": "Pensiun Dini & Transisi",
    "kebijakan dan regulasi": "Kebijakan & Regulasi",
    "riset dan teknologi": "Riset & Teknologi",
    "lingkungan dan kesehatan": "Lingkungan & Kesehatan",
    "ekonomi dan pendanaan": "Ekonomi & Pendanaan",
    "pembangunan dan infrastruktur": "Pembangunan & Infrastruktur",
    "penolakan dan dampak sosial": "Penolakan & Dampak Sosial",
    "operasional dan pasokan": "Operasional & Pasokan",
    "pensiun dini dan transisi": "Pensiun Dini & Transisi",
}
_TOPIC_EDGE_PUNCT_RE = re.compile(r"^[\s.,;:\-–—\"'“”‘’]+|[\s.,;:\-–—\"'“”‘’]+$")


def normalize_discussion_topic(topic: Any) -> str:
    """Lightly canonicalize discussion_topic without restricting novel user topics."""
    if topic is None:
        return ""
    s = re.sub(r"\s+", " ", str(topic)).strip()
    s = _TOPIC_EDGE_PUNCT_RE.sub("", s)
    if not s:
        return ""
    low = s.lower()
    if low in _TOPIC_SYNONYM_MAP:
        return _TOPIC_SYNONYM_MAP[low]
    words: List[str] = []
    for w in s.split(" "):
        clean_w = w.strip("()[]!?.,;:")
        if clean_w.lower() in _TOPIC_ACRONYMS:
            words.append(w.replace(clean_w, clean_w.upper()))
        elif w == "&":
            words.append("&")
        else:
            words.append(w[:1].upper() + w[1:] if w.islower() or w.isupper() else w)
    return " ".join(words)


# =============================================================================
# 2b. V4 Phase 1: Topic Consolidation (TopicGPT-style, API-only) & Actor Canonicalization
# =============================================================================

TOPIC_CONSOLIDATION_SYSTEM_INSTRUCTION = """Anda adalah pakar taksonomi kebijakan energi Indonesia.
Tugas Anda adalah menggabungkan label `discussion_topic` yang bermakna sama / duplikat semantik ke satu label kanonik ringkas (2-4 kata Title Case Bahasa Indonesia).

ATURAN:
1. Gabungkan sinonim jelas ke label kanonik utama (contoh: "Pencemaran Udara Batubara" -> "Lingkungan & Kesehatan", "Penghentian Dini PLTU" -> "Pensiun Dini & Transisi").
2. PERTAHANKAN topik yang memang berbeda atau topik baru dari artikel pengguna (contoh: "Pajak Karbon Industri" jangan dipaksa masuk ke topik yang tidak sesuai).
3. Jangan pernah menggabungkan topik khusus `PLTU` dengan topik khusus `PLTN` jika konteksnya berbeda.
4. Kembalikan JSON sesuai skema `TopicConsolidationResponse` (`{"mappings": [{"raw_topic": "...", "canonical_topic": "..."}]}`).
"""

_CANONICAL_SEED_TOPICS = {
    "Pembangunan & Infrastruktur",
    "Riset & Teknologi",
    "Kebijakan & Regulasi",
    "Lingkungan & Kesehatan",
    "Ekonomi & Pendanaan",
    "Penolakan & Dampak Sosial",
    "Operasional & Pasokan",
    "Pensiun Dini & Transisi",
}
_TOPIC_STOPWORDS = {
    "dan", "&", "di", "ke", "dari", "pada", "untuk", "terhadap",
    "yang", "dalam", "atas", "oleh", "terkait", "soal",
}


def _topic_content_tokens(topic: str) -> set:
    toks = re.findall(r"[a-z0-9]+", topic.lower())
    return {t for t in toks if t not in _TOPIC_STOPWORDS}


def _topic_tech_tags(tokens: set) -> set:
    return {t for t in tokens if t in {"pltu", "pltn"}}


def _parse_topic_consolidation_response(text: str) -> Dict[str, str]:
    """Tolerantly parse LLM TopicConsolidationResponse into {raw_lower: canonical_topic}."""
    mapping: Dict[str, str] = {}
    try:
        parsed = TopicConsolidationResponse.model_validate_json(text)
        for item in parsed.mappings:
            raw = normalize_discussion_topic(item.raw_topic)
            canon = normalize_discussion_topic(item.canonical_topic)
            if raw and canon:
                mapping[raw.lower()] = canon
        if mapping:
            return mapping
    except Exception:
        pass
    for cand in _extract_json_candidates(text):
        items = cand.get("mappings", cand.get("results", [])) if isinstance(cand, dict) else cand
        if not isinstance(items, list):
            continue
        for it in items:
            if not isinstance(it, dict):
                continue
            raw = normalize_discussion_topic(it.get("raw_topic", ""))
            canon = normalize_discussion_topic(it.get("canonical_topic", ""))
            if raw and canon:
                mapping[raw.lower()] = canon
        if mapping:
            return mapping
    return {}


def consolidate_discussion_topics(
    topics: Sequence[str],
    client: Optional[Any] = None,
    use_llm: bool = False,
    similarity_threshold: float = 0.78,
    max_llm_retries: int = 3,
) -> Dict[str, str]:
    """Consolidate near-duplicate discussion_topic labels (TopicGPT-style, pure Python + optional LLM API pass)."""
    raw_to_norm: Dict[str, str] = {}
    norm_counts: Counter = Counter()
    for t in topics:
        raw_str = "" if t is None else str(t)
        norm = normalize_discussion_topic(raw_str)
        raw_to_norm[raw_str] = norm
        if norm:
            norm_counts[norm] += 1

    if not norm_counts:
        return {raw_str: "" for raw_str in raw_to_norm}

    ordered_norms = sorted(
        norm_counts.keys(),
        key=lambda x: (x not in _CANONICAL_SEED_TOPICS, -norm_counts[x], len(x), x.lower()),
    )
    clusters: List[Tuple[str, set, str]] = []  # (head, content_tokens, head_low)
    norm_to_canon: Dict[str, str] = {}

    for cand in ordered_norms:
        cand_toks = _topic_content_tokens(cand)
        cand_low = cand.lower()
        cand_tech = _topic_tech_tags(cand_toks)
        matched_head: Optional[str] = None
        for head, head_toks, head_low in clusters:
            head_tech = _topic_tech_tags(head_toks)
            if cand_tech and head_tech and cand_tech != head_tech:
                continue
            if cand_toks and head_toks:
                inter = len(cand_toks & head_toks)
                union = len(cand_toks | head_toks)
                jaccard = inter / union if union else 0.0
                if cand_toks == head_toks or (inter >= 2 and jaccard >= 0.67):
                    matched_head = head
                    break
            if SequenceMatcher(None, head_low, cand_low).ratio() >= similarity_threshold:
                matched_head = head
                break
        if matched_head is None:
            clusters.append((cand, cand_toks, cand_low))
            norm_to_canon[cand] = cand
        else:
            norm_to_canon[cand] = matched_head

    # Optional API-only LLM consolidation pass (TopicGPT-style semantic merge)
    head_counts: Counter = Counter()
    for norm, cnt in norm_counts.items():
        head_counts[norm_to_canon[norm]] += cnt
    unique_heads = [h for h, _ in head_counts.most_common()]

    if use_llm and client is not None and len(unique_heads) > 1:
        lines = [f'- "{h}" (count={head_counts[h]})' for h in unique_heads]
        user_prompt = (
            "Konsolidasikan daftar topik diskusi berikut dengan menggabungkan hanya sinonim semantik yang jelas "
            "dan tetap pertahankan topik yang unik/baru:\n" + "\n".join(lines)
        )
        last_err: Optional[Exception] = None
        llm_map: Dict[str, str] = {}
        attempts = max(1, int(max_llm_retries))
        for attempt in range(1, attempts + 1):
            try:
                raw_resp = client.generate(
                    TOPIC_CONSOLIDATION_SYSTEM_INSTRUCTION,
                    user_prompt,
                    TopicConsolidationResponse,
                )
                llm_map = _parse_topic_consolidation_response(raw_resp)
                if llm_map:
                    last_err = None
                    break
                last_err = ValueError(f"Output JSON konsolidasi topik kosong/tidak valid: {str(raw_resp)[:120]!r}")
            except FatalPipelineError:
                raise
            except Exception as exc:
                last_err = exc
                logger.warning(
                    "LLM topic consolidation gagal pada percobaan %d/%d (%s: %s).",
                    attempt,
                    attempts,
                    type(exc).__name__,
                    str(exc)[:200],
                )
        if llm_map:
            for norm, head in list(norm_to_canon.items()):
                mapped = llm_map.get(head.lower())
                if mapped:
                    norm_to_canon[norm] = mapped
        elif last_err is not None:
            logger.warning(
                "LLM topic consolidation gagal setelah %d percobaan (%s); fallback ke konsolidasi deterministik.",
                attempts,
                type(last_err).__name__,
            )

    return {
        raw_str: (norm_to_canon.get(norm, norm) if norm else "")
        for raw_str, norm in raw_to_norm.items()
    }


def apply_topic_consolidation(
    df_rel: pd.DataFrame,
    client: Optional[Any] = None,
    use_llm: bool = False,
    similarity_threshold: float = 0.78,
) -> Tuple[pd.DataFrame, Dict[str, str]]:
    """Apply discussion_topic consolidation strictly on relevant articles."""
    df_out = df_rel.copy()
    if "discussion_topic" not in df_out.columns:
        return df_out, {}
    rel_mask = df_out["pred_relevancy"] == True  # noqa: E712
    rel_topics = df_out.loc[rel_mask, "discussion_topic"].fillna("").astype(str).tolist()
    topic_map = consolidate_discussion_topics(
        rel_topics, client=client, use_llm=use_llm, similarity_threshold=similarity_threshold
    )
    df_out.loc[rel_mask, "discussion_topic"] = (
        df_out.loc[rel_mask, "discussion_topic"]
        .fillna("")
        .astype(str)
        .map(lambda x: topic_map.get(x, normalize_discussion_topic(x)))
    )
    df_out.loc[~rel_mask, "discussion_topic"] = ""
    return df_out, topic_map


DEFAULT_ACTOR_ALIASES: Dict[str, str] = {
    "bahlil": "Bahlil Lahadalia",
    "bahlil lahadalia": "Bahlil Lahadalia",
    "luhut": "Luhut Binsar Pandjaitan",
    "luhut pandjaitan": "Luhut Binsar Pandjaitan",
    "luhut binsar pandjaitan": "Luhut Binsar Pandjaitan",
    "jokowi": "Joko Widodo",
    "joko widodo": "Joko Widodo",
    "prabowo": "Prabowo Subianto",
    "prabowo subianto": "Prabowo Subianto",
    "sri mulyani": "Sri Mulyani Indrawati",
    "sri mulyani indrawati": "Sri Mulyani Indrawati",
    "erick thohir": "Erick Thohir",
    "arifin tasrif": "Arifin Tasrif",
    "darmawan prasodjo": "Darmawan Prasodjo",
    "laksana tri handoko": "Laksana Tri Handoko",
    "fabby tumiwa": "Fabby Tumiwa",
}

# Longer multi-word prefixes first so partial role words are not stranded.
_ACTOR_PREFIX_PATTERNS = [
    r"menteri\s+esdm",
    r"menteri\s+keuangan",
    r"menteri\s+bumn",
    r"menteri\s+koordinator",
    r"menko\s+marves",
    r"menko\s+perekonomian",
    r"wakil\s+presiden",
    r"direktur\s+utama",
    r"kepala\s+brin",
    r"kepala\s+bapeten",
    r"kepala\s+batan",
    r"ketua\s+umum",
    r"wali\s+kota",
    r"prof\.?",
    r"drs\.?",
    r"dra\.?",
    r"dr\.?",
    r"ir\.?",
    r"ing\.?",
    r"k\.?h\.?",
    r"hj\.?",
    r"h\.",
    r"plt\.?",
    r"pj\.?",
    r"bapak",
    r"ibu",
    r"pak",
    r"bu",
    r"menko",
    r"menteri",
    r"presiden",
    r"wapres",
    r"dirut",
    r"direktur",
    r"kepala",
    r"ketua",
    r"gubernur",
    r"bupati",
    r"walikota",
    r"jenderal",
    r"letjen",
    r"mayjen",
    r"brigjen",
    r"komjen",
    r"irjen",
]
_ACTOR_PREFIX_RE = re.compile(
    r"^(?:" + "|".join(_ACTOR_PREFIX_PATTERNS) + r")\s+",
    re.IGNORECASE,
)

_ACTOR_SUFFIX_PATTERNS = [
    r"asean\s+eng\.?",
    r"m\.b\.a\.?",
    r"m\.eng\.?",
    r"m\.hum\.?",
    r"m\.kes\.?",
    r"ph\.d\.?",
    r"phd",
    r"m\.sc\.?",
    r"b\.sc\.?",
    r"m\.si\.?",
    r"s\.sos\.?",
    r"s\.si\.?",
    r"s\.h\.?",
    r"m\.h\.?",
    r"s\.t\.?",
    r"m\.t\.?",
    r"m\.m\.?",
    r"s\.e\.?",
    r"m\.a\.?",
    r"mba",
    r"ipu",
]
_ACTOR_SUFFIX_RE = re.compile(
    r"(?:,\s*|\s+)(?:" + "|".join(_ACTOR_SUFFIX_PATTERNS) + r")\.?\s*$",
    re.IGNORECASE,
)


_ACTOR_CONJUNCTION_RE = re.compile(r"(?:\bdan\b|&|/)", re.IGNORECASE)
_ACTOR_ACRONYMS = {
    "walhi", "iesr", "brin", "pln", "esdm", "batan", "bapeten", "bumn",
    "dpr", "mpr", "ri", "wwf", "celios", "lbh", "ylbhi", "kpbb", "icel",
    "kpk", "bpk", "ojk", "ui", "itb", "ugm", "its", "ipb", "apbi", "icma",
    "meti", "mki", "kadin", "apindo",
}


def _has_actor_conjunction(name: str) -> bool:
    """Return True if actor string appears to join multiple entities ('dan', '&', '/')."""
    return bool(_ACTOR_CONJUNCTION_RE.search(name or ""))


def canonicalize_actor_name(name: str, extra_aliases: Optional[Dict[str, str]] = None) -> str:
    """Strip Indonesian titles/roles/degrees and map known aliases to canonical actor names."""
    if not name:
        return ""
    s = re.sub(r"\s+", " ", str(name)).strip(" \t\r\n.,;:-–—\"'“”‘’")
    if not s:
        return ""
    for _ in range(10):
        prev = s
        s = _ACTOR_PREFIX_RE.sub("", s).strip(" \t\r\n,.;:")
        s = _ACTOR_SUFFIX_RE.sub("", s).strip(" \t\r\n,.;:")
        if s == prev:
            break
    s = re.sub(r"\s+", " ", s).strip(" \t\r\n.,;:-–—\"'“”‘’")
    if not s:
        return ""

    aliases = dict(DEFAULT_ACTOR_ALIASES)
    if extra_aliases:
        for k, v in extra_aliases.items():
            if k and v:
                aliases[re.sub(r"\s+", " ", str(k)).strip().lower()] = re.sub(r"\s+", " ", str(v)).strip()

    low = s.lower()
    if low in aliases:
        return aliases[low]

    is_all_upper = s == s.upper()
    parts: List[str] = []
    for p in s.split(" "):
        clean_p = p.strip(".,;:()[]\"'“”‘’")
        if clean_p.lower() == "dan":
            parts.append("dan")
        elif clean_p.lower() in _ACTOR_ACRONYMS:
            parts.append(p.upper())
        elif p.isupper():
            if not is_all_upper:
                parts.append(p)
            elif clean_p.isalpha() and len(clean_p) <= 2:
                parts.append(p)
            else:
                parts.append(p[:1].upper() + p[1:].lower())
        elif p.islower():
            parts.append(p[:1].upper() + p[1:].lower())
        else:
            parts.append(p)
    return " ".join(parts)


def _is_ordered_subseq(short_toks: Sequence[str], long_toks: Sequence[str]) -> bool:
    it = iter(long_toks)
    return all(tok in it for tok in short_toks)


def _damerau_le1(a: str, b: str) -> bool:
    """Return True iff Damerau-Levenshtein distance between a and b is <= 1."""
    if a == b:
        return True
    la, lb = len(a), len(b)
    if abs(la - lb) > 1:
        return False
    if la == lb:
        diffs = [i for i in range(la) if a[i] != b[i]]
        if len(diffs) == 1:
            return True
        if (
            len(diffs) == 2
            and diffs[1] == diffs[0] + 1
            and a[diffs[0]] == b[diffs[1]]
            and a[diffs[1]] == b[diffs[0]]
        ):
            return True
        return False
    short, long = (a, b) if la < lb else (b, a)
    i = j = skips = 0
    while i < len(short) and j < len(long):
        if short[i] == long[j]:
            i += 1
            j += 1
        else:
            skips += 1
            if skips > 1:
                return False
            j += 1
    return True


def canonicalize_actors(
    actor_preds: Dict[int, List[Dict[str, Any]]],
    extra_aliases: Optional[Dict[str, str]] = None,
    fuzzy_threshold: float = 0.86,
) -> Tuple[Dict[int, List[Dict[str, Any]]], Dict[str, str]]:
    """Unify duplicate actor mentions across articles and deduplicate per (actor, target_topic) within each article."""
    raw_to_clean: Dict[str, str] = {}
    clean_counts: Counter = Counter()

    for actors in actor_preds.values():
        for act in actors:
            raw = str(act.get("actor_name", "") or "").strip()
            if not raw:
                continue
            cleaned = canonicalize_actor_name(raw, extra_aliases=extra_aliases)
            raw_to_clean[raw] = cleaned
            if cleaned:
                clean_counts[cleaned] += 1

    unique_cleaned = sorted(
        clean_counts.keys(),
        key=lambda x: (-clean_counts[x], -len(x.split()), -len(x), x.lower()),
    )
    clean_to_canon: Dict[str, str] = {name: name for name in unique_cleaned}

    # Pass A: Unambiguous ordered token-subset match (2+ tokens, no conjunctions, same first token)
    multi_tok_names = [
        n for n in unique_cleaned
        if len(n.split()) >= 2 and not _has_actor_conjunction(n)
    ]
    for name in unique_cleaned:
        if _has_actor_conjunction(name):
            continue
        toks = name.lower().split()
        if len(toks) < 2:
            continue
        candidates = []
        for cand in multi_tok_names:
            cand_low = cand.lower()
            if cand_low == name.lower():
                continue
            cand_toks = cand_low.split()
            if len(cand_toks) > len(toks) and toks[0] == cand_toks[0] and _is_ordered_subseq(toks, cand_toks):
                candidates.append(cand)
        if len(candidates) == 1:
            clean_to_canon[name] = candidates[0]

    # Pass B: Strict fuzzy typo match (no conjunctions, no 1-token fuzzy, exact first/last or Damerau-Levenshtein <= 1)
    ordered_heads = sorted(
        set(clean_to_canon.values()),
        key=lambda x: (-clean_counts[x], -len(x.split()), -len(x), x.lower()),
    )
    head_canon: Dict[str, str] = {}
    accepted_heads: List[str] = []
    for h in ordered_heads:
        h_low = h.lower()
        h_toks = h_low.split()
        matched: Optional[str] = None
        h_conj = _has_actor_conjunction(h)
        for ah in accepted_heads:
            ah_low = ah.lower()
            if h_low == ah_low:
                matched = ah
                break
            if h_conj or _has_actor_conjunction(ah):
                continue
            ah_toks = ah_low.split()
            if len(h_toks) < 2 or len(ah_toks) < 2:
                continue
            overall_sim = SequenceMatcher(None, h_low, ah_low).ratio()
            if overall_sim < fuzzy_threshold:
                continue
            # Rule B1: exact same substantive last token, exact or 1-edit first token (same initial)
            rule_b1 = (
                h_toks[-1] == ah_toks[-1]
                and len(h_toks[-1]) >= 4
                and h_toks[0][0] == ah_toks[0][0]
                and (
                    h_toks[0] == ah_toks[0]
                    or (min(len(h_toks[0]), len(ah_toks[0])) >= 4 and _damerau_le1(h_toks[0], ah_toks[0]))
                )
            )
            # Rule B2: exact same first token, same token count, 1-edit typo on substantive last token
            rule_b2 = (
                h_toks[0] == ah_toks[0]
                and len(h_toks) == len(ah_toks)
                and min(len(h_toks[-1]), len(ah_toks[-1])) >= 5
                and h_toks[-1][0] == ah_toks[-1][0]
                and _damerau_le1(h_toks[-1], ah_toks[-1])
                and overall_sim >= 0.90
            )
            if rule_b1 or rule_b2:
                matched = ah
                break
        if matched is None:
            accepted_heads.append(h)
            head_canon[h] = h
        else:
            head_canon[h] = matched

    for name in list(clean_to_canon.keys()):
        clean_to_canon[name] = head_canon.get(clean_to_canon[name], clean_to_canon[name])

    resolution_map: Dict[str, str] = {
        raw: clean_to_canon.get(cleaned, cleaned)
        for raw, cleaned in raw_to_clean.items()
    }

    updated: Dict[int, List[Dict[str, Any]]] = {}
    for rid, actors in actor_preds.items():
        if not actors:
            updated[rid] = []
            continue
        best_by_pair: Dict[Tuple[str, str], Dict[str, Any]] = {}
        order_keys: List[Tuple[str, str]] = []
        for act in actors:
            raw = str(act.get("actor_name", "") or "").strip()
            if not raw:
                continue
            canon_name = resolution_map.get(raw, canonicalize_actor_name(raw, extra_aliases=extra_aliases))
            target_key = str(act.get("target_topic", "UMUM") or "UMUM").strip().upper()
            pair_key = (canon_name.lower(), target_key)
            rec = {**act, "actor_name": canon_name, "target_topic": target_key}
            if pair_key not in best_by_pair:
                best_by_pair[pair_key] = rec
                order_keys.append(pair_key)
            else:
                cur = best_by_pair[pair_key]
                cur_score = (1 if int(cur.get("start_char", -1)) >= 0 else 0, len(str(cur.get("verbatim_evidence", ""))))
                new_score = (1 if int(rec.get("start_char", -1)) >= 0 else 0, len(str(rec.get("verbatim_evidence", ""))))
                if new_score > cur_score:
                    best_by_pair[pair_key] = rec
        updated[rid] = [best_by_pair[k] for k in order_keys]

    return updated, resolution_map


def parse_relevancy_response(text: str, expected_ids: Sequence[int]) -> Dict[int, RelevancyItem]:
    """Parse structured or raw JSON relevancy response into {row_id: RelevancyItem}."""
    expected_set = set(expected_ids)
    try:
        parsed = RelevancyBatchResponse.model_validate_json(text)
        out: Dict[int, RelevancyItem] = {}
        for item in parsed.results:
            if item.id not in expected_set:
                continue
            topic = "" if not item.relevancy else normalize_discussion_topic(item.discussion_topic)
            has_actor = False if not item.relevancy else bool(item.has_actor_statement)
            out[item.id] = item.model_copy(update={"discussion_topic": topic, "has_actor_statement": has_actor})
        if out:
            return out
    except Exception:
        pass

    for cand in _extract_json_candidates(text):
        items = cand.get("results", cand.get("hasil", [])) if isinstance(cand, dict) else cand
        if isinstance(cand, dict) and "id" in cand and not items:
            items = [cand]
        if not isinstance(items, list):
            continue
        out = {}
        for it in items:
            if not isinstance(it, dict):
                continue
            try:
                rid = int(it.get("id"))
            except (TypeError, ValueError):
                continue
            if rid not in expected_set:
                continue
            rel = _coerce_bool(it.get("relevancy", it.get("relevant", it.get("relevan"))))
            if rel is None:
                continue
            try:
                conf = float(it.get("confidence", 0.8))
            except (TypeError, ValueError):
                conf = 0.8
            conf = max(0.0, min(1.0, conf))
            topic = "" if not rel else normalize_discussion_topic(it.get("discussion_topic", it.get("topic", "")))
            raw_has_actor = it.get("has_actor_statement", it.get("has_actor", None))
            coerced_actor = _coerce_bool(raw_has_actor) if raw_has_actor is not None else True
            has_actor = False if not rel else (True if coerced_actor is None else coerced_actor)
            rsn = str(it.get("reasoning", it.get("alasan", ""))).strip()
            out[rid] = RelevancyItem(
                id=rid,
                relevancy=rel,
                confidence=conf,
                discussion_topic=topic,
                has_actor_statement=has_actor,
                reasoning=rsn,
            )
        if out:
            return out
    return {}


def _norm_choice(val: Any, mapping: Dict[str, str], default: str) -> str:
    s = str(val or "").strip().upper()
    return mapping.get(s, s if s in set(mapping.values()) else default)


def parse_actors_response(text: str, expected_ids: Sequence[int]) -> Dict[int, ArticleActorDetection]:
    """Parse structured or raw JSON actor detection response into {row_id: ArticleActorDetection}."""
    expected_set = set(expected_ids)
    try:
        parsed = BatchActorDetectionResponse.model_validate_json(text)
        out = {item.id: item for item in parsed.results if item.id in expected_set}
        if out:
            return out
    except Exception:
        pass

    target_map = {"PLTU": "PLTU", "PLTN": "PLTN", "UMUM": "UMUM", "GENERAL": "UMUM"}
    speech_map = {
        "DIRECT_QUOTE": "DIRECT_QUOTE",
        "INDIRECT_SPEECH": "INDIRECT_SPEECH",
        "AUTHOR_OPINION": "AUTHOR_OPINION",
    }
    stance_map = {
        "SUPPORT": "SUPPORT", "PRO": "SUPPORT", "MENDUKUNG": "SUPPORT",
        "OPPOSE": "OPPOSE", "AGAINST": "OPPOSE", "MENOLAK": "OPPOSE",
        "NEUTRAL": "NEUTRAL", "NETRAL": "NEUTRAL",
    }

    for cand in _extract_json_candidates(text):
        items = cand.get("results", cand.get("hasil", [])) if isinstance(cand, dict) else cand
        if isinstance(cand, dict) and "id" in cand and not items:
            items = [cand]
        if not isinstance(items, list):
            continue
        out: Dict[int, ArticleActorDetection] = {}
        for it in items:
            if not isinstance(it, dict):
                continue
            try:
                rid = int(it.get("id"))
            except (TypeError, ValueError):
                continue
            if rid not in expected_set:
                continue
            raw_actors = it.get("actors", [])
            if not isinstance(raw_actors, list):
                continue
            actors: List[DetectedActor] = []
            for act in raw_actors:
                if not isinstance(act, dict):
                    continue
                name = str(act.get("actor_name", "")).strip()
                if not name:
                    continue
                actors.append(DetectedActor(
                    actor_name=name,
                    role_or_affiliation=str(act.get("role_or_affiliation", "")).strip(),
                    target_topic=_norm_choice(act.get("target_topic"), target_map, "UMUM"),  # type: ignore[arg-type]
                    speech_act_type=_norm_choice(act.get("speech_act_type"), speech_map, "INDIRECT_SPEECH"),  # type: ignore[arg-type]
                    verbatim_evidence=str(act.get("verbatim_evidence", "")).strip(),
                    stance=_norm_choice(act.get("stance"), stance_map, "NEUTRAL"),  # type: ignore[arg-type]
                    rationale=str(act.get("rationale", "")).strip(),
                ))
            out[rid] = ArticleActorDetection(id=rid, actors=actors)
        if out:
            return out
    return {}


def resolve_evidence_span(content: str, evidence: str) -> Dict[str, Any]:
    """Deterministic [start_char, end_char] grounding against article text."""
    if not evidence or not content:
        return {"start_char": -1, "end_char": -1, "is_grounded": False, "match_type": "EMPTY"}
    clean_ev = evidence.strip(' "“\'”«»').strip()
    if not clean_ev:
        return {"start_char": -1, "end_char": -1, "is_grounded": False, "match_type": "EMPTY"}
    idx = content.find(clean_ev)
    if idx != -1:
        return {"start_char": idx, "end_char": idx + len(clean_ev), "is_grounded": True, "match_type": "EXACT"}
    lower_idx = content.lower().find(clean_ev.lower())
    if lower_idx != -1:
        return {"start_char": lower_idx, "end_char": lower_idx + len(clean_ev), "is_grounded": True, "match_type": "CASE_INSENSITIVE"}
    normalized_pattern = re.escape(re.sub(r"\s+", " ", clean_ev))
    pattern = re.sub(r"\\ ", r"\\s+", normalized_pattern)
    match = re.search(pattern, content, re.IGNORECASE)
    if match:
        return {"start_char": match.start(), "end_char": match.end(), "is_grounded": True, "match_type": "NORMALIZED_WHITESPACE"}
    compact_ev = re.sub(r"\s+", "", clean_ev).lower()
    if len(compact_ev) >= 15:
        compact_chars: List[str] = []
        idx_map: List[int] = []
        for i, ch in enumerate(content):
            if not ch.isspace():
                compact_chars.append(ch.lower())
                idx_map.append(i)
        compact_content = "".join(compact_chars)
        c_idx = compact_content.find(compact_ev)
        if c_idx != -1:
            start_orig = idx_map[c_idx]
            end_orig = idx_map[c_idx + len(compact_ev) - 1] + 1
            return {"start_char": start_orig, "end_char": end_orig, "is_grounded": True, "match_type": "COLLAPSED_WHITESPACE"}
    leading_anchor = clean_ev[:35].strip()
    if len(leading_anchor) >= 15:
        l_idx = content.lower().find(leading_anchor.lower())
        if l_idx != -1:
            return {"start_char": l_idx, "end_char": min(len(content), l_idx + len(clean_ev)), "is_grounded": True, "match_type": "LEADING_ANCHOR"}
    return {"start_char": -1, "end_char": -1, "is_grounded": False, "match_type": "HALLUCINATED_OR_PARAPHRASED"}


# =============================================================================
# 3. Configuration, Fatal Guard & Unlimited Incrementing-Pause Retry Engine
# =============================================================================

@dataclass
class PipelineConfig:
    model_name: str = "gemini-3.1-flash-lite"
    api_key: Optional[str] = None
    api_keys: Optional[Sequence[str]] = None
    custom_relevancy_prompt: str = ""
    custom_actor_prompt: str = ""
    use_local_prefilter: bool = True
    use_condensed_context: bool = True
    max_condensed_words: int = 300
    relevancy_batch_size: int = 10
    actor_batch_size: int = 4
    skip_no_actor_articles: bool = True
    max_actor_content_chars: int = 6000
    max_workers: int = 1
    temperature: float = 0.0
    initial_pause_sec: float = 15.0
    pause_step_sec: float = 15.0
    max_pause_sec: float = 300.0
    inter_batch_delay_sec: float = 1.0
    request_timeout_ms: int = 120_000
    checkpoint_dir: str = "checkpoints"
    output_dir: str = "outputs"
    seed_relevancy_checkpoint: Optional[str] = None
    labeler_override: Optional[str] = None
    persist_checkpoints: bool = True
    consolidate_topics: bool = True
    use_llm_topic_consolidation: bool = False
    canonicalize_actor_names: bool = True
    actor_alias_overrides: Dict[str, str] = field(default_factory=dict)
    use_context_caching: bool = False
    context_cache_ttl: str = "3600s"

    @property
    def has_custom_prompt(self) -> bool:
        return bool((self.custom_relevancy_prompt or "").strip() or (self.custom_actor_prompt or "").strip())

    @property
    def prompt_hash(self) -> str:
        if not self.has_custom_prompt:
            return "default"
        payload = f"{(self.custom_relevancy_prompt or '').strip()}\n---\n{(self.custom_actor_prompt or '').strip()}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:8]

    @property
    def labeler_id(self) -> str:
        if self.labeler_override:
            return re.sub(r"[^A-Za-z0-9._-]", "_", self.labeler_override.strip())
        base = re.sub(r"[^A-Za-z0-9._-]", "_", self.model_name.strip())
        return f"{base}__custom_{self.prompt_hash}" if self.has_custom_prompt else base


class FatalPipelineError(RuntimeError):
    """Unrecoverable error such as invalid API key or unknown model ID."""


_MODEL_NOT_FOUND_RE = re.compile(
    r"\b404\b|NOT_FOUND|models/[^\s]+ is not found",
    re.IGNORECASE,
)
_KEY_AUTH_FATAL_RE = re.compile(
    r"API_KEY_INVALID|API key not valid|UNAUTHENTICATED|PERMISSION_DENIED|\b401\b|\b403\b",
    re.IGNORECASE,
)
_FATAL_RE = re.compile(
    r"API_KEY_INVALID|API key not valid|UNAUTHENTICATED|PERMISSION_DENIED|\b401\b|\b403\b|"
    r"\b404\b|NOT_FOUND|models/[^\s]+ is not found",
    re.IGNORECASE,
)
_RATE_LIMIT_RE = re.compile(
    r"429|RESOURCE_EXHAUSTED|quota|rate.?limit|too many requests",
    re.IGNORECASE,
)
_RETRY_DELAY_RE = re.compile(r"retry(?:\s+in|\s+after|Delay[\"':\s]+)\s*(\d+(?:\.\d+)?)\s*s", re.IGNORECASE)
_SCHEMA_UNSUPPORTED_RE = re.compile(r"response_schema|response_mime_type|json mode|mime", re.IGNORECASE)


def parse_api_keys_text(raw: str) -> List[str]:
    """Split comma/newline/semicolon-separated keys into a deduplicated list."""
    seen = set()
    keys: List[str] = []
    for tok in re.split(r"[\s,;]+", raw or ""):
        k = tok.strip().strip('"\'')
        if k and k not in seen:
            seen.add(k)
            keys.append(k)
    return keys


def resolve_api_keys(
    explicit_key: Optional[str] = None,
    explicit_keys: Optional[Sequence[str]] = None,
) -> List[str]:
    """Resolve one or more unique API keys from explicit args, Colab Secrets, or env vars."""
    collected: List[str] = []
    if explicit_keys:
        for item in explicit_keys:
            collected.extend(parse_api_keys_text(str(item)))
    if explicit_key:
        collected.extend(parse_api_keys_text(explicit_key))

    if not collected:
        try:
            from google.colab import userdata  # type: ignore
            for secret_name in ("GEMINI_API_KEYS", "GEMINI_API_KEY", "GEMMA", "GOOGLE_API_KEY"):
                try:
                    val = userdata.get(secret_name)
                    if val:
                        collected.extend(parse_api_keys_text(val))
                except Exception:
                    continue
            for idx in range(1, 21):
                for prefix in ("GEMINI_API_KEY_", "GEMMA_"):
                    try:
                        val = userdata.get(f"{prefix}{idx}")
                        if val:
                            collected.extend(parse_api_keys_text(val))
                    except Exception:
                        continue
        except Exception:
            pass

    if not collected:
        try:
            from dotenv import load_dotenv
            load_dotenv()
        except Exception:
            pass
        for env_name in ("GEMINI_API_KEYS", "GEMINI_API_KEY", "GEMMA", "GOOGLE_API_KEY"):
            val = os.environ.get(env_name)
            if val:
                collected.extend(parse_api_keys_text(val))
        for idx in range(1, 21):
            for prefix in ("GEMINI_API_KEY_", "GEMMA_"):
                val = os.environ.get(f"{prefix}{idx}")
                if val:
                    collected.extend(parse_api_keys_text(val))

    deduped = list(dict.fromkeys(collected))
    if not deduped:
        raise FatalPipelineError(
            "API key tidak ditemukan. Isi `api_key` / `api_keys` pada PipelineConfig, Colab Secrets "
            "(`GEMINI_API_KEYS` / `GEMINI_API_KEY` / `GEMMA`), atau environment variable."
        )
    return deduped


def resolve_api_key(explicit_key: Optional[str] = None) -> str:
    """Backward-compatible single-key resolver."""
    return resolve_api_keys(explicit_key=explicit_key)[0]


def compute_incrementing_pause(
    err: Exception,
    consecutive_hits: int,
    initial_pause_sec: float,
    pause_step_sec: float,
    max_pause_sec: float,
) -> float:
    """Compute incrementing pause duration, honoring server retryDelay if larger."""
    base_pause = min(initial_pause_sec + consecutive_hits * pause_step_sec, max_pause_sec)
    match = _RETRY_DELAY_RE.search(str(err))
    if match:
        server_sec = float(match.group(1))
        return max(base_pause, min(server_sec + 2.0, max_pause_sec))
    return base_pause


def sleep_with_progress(
    seconds: float,
    pbar: Optional[Any] = None,
    reason: str = "Rate limit",
    attempt: int = 1,
    sleep_fn: Callable[[float], None] = time.sleep,
    pbar_lock: Optional[threading.Lock] = None,
) -> None:
    """Sleep while updating tqdm postfix countdown so Colab output stays alive and clear."""
    if seconds <= 0:
        return
    if pbar is None:
        sleep_fn(seconds)
        return
    remaining = float(seconds)
    while remaining > 0:
        step = min(5.0, remaining)
        if pbar_lock is not None:
            with pbar_lock:
                pbar.set_postfix_str(f"{reason} | retry #{attempt} | wait {int(round(remaining))}s")
        else:
            pbar.set_postfix_str(f"{reason} | retry #{attempt} | wait {int(round(remaining))}s")
        sleep_fn(step)
        remaining -= step
    if pbar_lock is not None:
        with pbar_lock:
            pbar.set_postfix_str(f"retrying #{attempt}...")
    else:
        pbar.set_postfix_str(f"retrying #{attempt}...")


class KeyScopedError(RuntimeError):
    """Carries the key slot index and underlying exception for MultiKeyGenAIClient."""

    def __init__(self, key_index: int, original: Exception):
        super().__init__(str(original))
        self.key_index = key_index
        self.original = original


class _SingleKeyClient:
    """Wrapper around a single google-genai Client with structured->raw JSON fallback."""

    def __init__(self, api_key: str, config: PipelineConfig):
        from google import genai
        from google.genai import types

        self.config = config
        self.types = types
        self.client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(timeout=config.request_timeout_ms),
        )
        self.supports_structured = True
        self._cache_names: Dict[str, Optional[str]] = {}

    def _get_or_create_cache(self, system_instruction: str) -> Optional[str]:
        if not self.config.use_context_caching or not system_instruction:
            return None
        key = hashlib.sha256(system_instruction.encode("utf-8")).hexdigest()[:16]
        if key in self._cache_names:
            return self._cache_names[key]
        try:
            cache = self.client.caches.create(
                model=self.config.model_name,
                config=self.types.CreateCachedContentConfig(
                    system_instruction=system_instruction,
                    ttl=self.config.context_cache_ttl,
                ),
            )
            name = getattr(cache, "name", None)
            self._cache_names[key] = name
            return name
        except Exception:
            self._cache_names[key] = None
            return None

    def generate(self, system_instruction: str, user_prompt: str, response_schema: Any) -> str:
        prompt = user_prompt
        cache_name = self._get_or_create_cache(system_instruction)
        cfg_kwargs: Dict[str, Any] = {
            "temperature": self.config.temperature,
        }
        if cache_name:
            cfg_kwargs["cached_content"] = cache_name
        else:
            cfg_kwargs["system_instruction"] = system_instruction
        if self.supports_structured and response_schema is not None:
            cfg_kwargs["response_mime_type"] = "application/json"
            cfg_kwargs["response_schema"] = response_schema
        else:
            schema_json = json.dumps(response_schema.model_json_schema(), ensure_ascii=False)
            prompt = (
                f"{user_prompt}\n\n"
                "KEMBALIKAN HANYA JSON VALID tanpa teks pembuka/penutup sesuai skema berikut:\n"
                f"{schema_json}"
            )

        try:
            resp = self.client.models.generate_content(
                model=self.config.model_name,
                contents=prompt,
                config=self.types.GenerateContentConfig(**cfg_kwargs),
            )
            return resp.text or ""
        except Exception as e:
            msg = str(e)
            if self.supports_structured and _SCHEMA_UNSUPPORTED_RE.search(msg) and not _RATE_LIMIT_RE.search(msg):
                self.supports_structured = False
                return self.generate(system_instruction, user_prompt, response_schema)
            raise


class MultiKeyGenAIClient:
    """Thread-safe pool of Google GenAI clients with round-robin + per-key incrementing cooldown."""

    def __init__(
        self,
        config: PipelineConfig,
        clients: Optional[List[Any]] = None,
        clock_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
    ):
        self.config = config
        self.clock_fn = clock_fn
        self.sleep_fn = sleep_fn
        self._lock = threading.Lock()
        if clients is not None:
            self._clients = list(clients)
        else:
            keys = resolve_api_keys(config.api_key, config.api_keys)
            self._clients = [_SingleKeyClient(k, config) for k in keys]
        if not self._clients:
            raise FatalPipelineError("Minimal 1 API key valid diperlukan.")
        n = len(self._clients)
        self._cursor = 0
        self._next_ready = [0.0] * n
        self._hits = [0] * n
        self._dead = [False] * n

    @property
    def pool_size(self) -> int:
        return len(self._clients)

    @property
    def active_count(self) -> int:
        with self._lock:
            return sum(1 for d in self._dead if not d)

    def _acquire_slot(self, pbar: Optional[Any] = None, pbar_lock: Optional[threading.Lock] = None) -> Tuple[int, Any]:
        while True:
            with self._lock:
                alive = [i for i, d in enumerate(self._dead) if not d]
                if not alive:
                    raise FatalPipelineError("Seluruh API key di pool tidak valid / ditolak (401/403).")
                now = self.clock_fn()
                n = len(self._clients)
                for offset in range(n):
                    idx = (self._cursor + offset) % n
                    if not self._dead[idx] and self._next_ready[idx] <= now:
                        self._cursor = (idx + 1) % n
                        return idx, self._clients[idx]
                soonest_idx = min(alive, key=lambda i: self._next_ready[i])
                wait_sec = max(0.0, self._next_ready[soonest_idx] - now)
                max_hits = max(self._hits[i] for i in alive)

            sleep_with_progress(
                wait_sec,
                pbar=pbar,
                reason=f"All {len(alive)} keys cooling",
                attempt=max_hits,
                sleep_fn=self.sleep_fn,
                pbar_lock=pbar_lock,
            )

    def report_success(self, key_index: int) -> None:
        with self._lock:
            self._hits[key_index] = 0
            self._next_ready[key_index] = 0.0

    def report_error(self, key_index: int, err: Exception) -> None:
        msg = str(err)
        if _MODEL_NOT_FOUND_RE.search(msg):
            raise FatalPipelineError(msg[:400]) from err
        with self._lock:
            if _KEY_AUTH_FATAL_RE.search(msg):
                self._dead[key_index] = True
                remaining = sum(1 for d in self._dead if not d)
                if remaining == 0:
                    raise FatalPipelineError(f"Key #{key_index + 1} invalid dan tidak ada key tersisa: {msg[:300]}") from err
                return
            pause_sec = compute_incrementing_pause(
                err,
                self._hits[key_index],
                self.config.initial_pause_sec,
                self.config.pause_step_sec,
                self.config.max_pause_sec,
            )
            self._hits[key_index] += 1
            self._next_ready[key_index] = self.clock_fn() + pause_sec

    def generate(
        self,
        system_instruction: str,
        user_prompt: str,
        response_schema: Any,
        pbar: Optional[Any] = None,
        pbar_lock: Optional[threading.Lock] = None,
    ) -> str:
        idx, client = self._acquire_slot(pbar=pbar, pbar_lock=pbar_lock)
        try:
            text = client.generate(system_instruction, user_prompt, response_schema)
            self.report_success(idx)
            return text
        except FatalPipelineError:
            raise
        except Exception as e:
            self.report_error(idx, e)
            raise KeyScopedError(idx, e) from e


class GenAIRateLimitClient(MultiKeyGenAIClient):
    """Alias for single- or multi-key GenAI client."""


# =============================================================================
# 4. Dataset Standardization & Stage Execution
# =============================================================================

def find_column(df: pd.DataFrame, candidates: Sequence[str]) -> Optional[str]:
    lower_map = {str(c).strip().lower(): c for c in df.columns}
    for cand in candidates:
        if cand.lower() in lower_map:
            return lower_map[cand.lower()]
    return None


def standardize_news_dataframe(df_raw: pd.DataFrame) -> Tuple[pd.DataFrame, bool]:
    """Normalize both `news_dataset.csv` and `news baru - News fixx.csv` into a unified schema."""
    df = df_raw.copy()
    df.columns = df.columns.astype(str).str.strip()

    title_col = find_column(df, ["title", "judul", "news_title"])
    content_col = find_column(df, ["content", "isi", "berita", "article", "text"])
    if not title_col or not content_col:
        raise ValueError(f"Kolom title/content tidak ditemukan. Kolom tersedia: {list(df.columns)}")

    if title_col != "title":
        df["title"] = df[title_col]
    if content_col != "content":
        df["content"] = df[content_col]

    df = df.dropna(subset=["title", "content"]).copy()
    df = df[df["title"].astype(str).str.strip().ne("") & df["content"].astype(str).str.strip().ne("")].reset_index(drop=True)

    if "row_id" in df.columns and df["row_id"].notna().all():
        df["row_id"] = df["row_id"].astype(int)
    else:
        df["row_id"] = df.index.astype(int)
    if "no" not in df.columns:
        df["no"] = df["row_id"] + 1
    for col, default in [("source", "unknown"), ("url", ""), ("keyword", ""), ("target", "UMUM"), ("author", "")]:
        if col not in df.columns:
            df[col] = default
        else:
            df[col] = df[col].fillna(default).astype(str)

    if "date" in df.columns:
        parsed_dt = pd.to_datetime(df["date"], format="mixed", errors="coerce")
    else:
        parsed_dt = pd.Series([pd.NaT] * len(df))

    df["item_date"] = parsed_dt.dt.strftime("%Y-%m-%d").fillna("")
    df["publish_date"] = parsed_dt.dt.strftime("%Y-%m-%d %H:%M:%S").fillna("")
    df["publish_year"] = parsed_dt.dt.year.astype("Int64")
    df["publish_month"] = parsed_dt.dt.month.astype("Int64")

    has_gold = "Stance1" in df.columns
    if has_gold:
        df["gold_relevancy"] = (df["Stance1"] != "Irrelevant") & (df["Stance1"].notna())
    else:
        df["gold_relevancy"] = pd.NA

    return df, has_gold


RELEVANCY_CHECKPOINT_COLUMNS = [
    "row_id",
    "relevancy",
    "confidence",
    "discussion_topic",
    "has_actor_statement",
    "reasoning",
    "filtered_by",
]


def _write_relevancy_checkpoint_atomic(path: Path, rel_map: Dict[int, Dict[str, Any]]) -> None:
    """Atomically rewrite relevancy checkpoint CSV using canonical V3 column order."""
    rows = [
        {"row_id": rid, **{col: rec.get(col, "") for col in RELEVANCY_CHECKPOINT_COLUMNS if col != "row_id"}}
        for rid, rec in sorted(rel_map.items())
    ]
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    pd.DataFrame(rows, columns=RELEVANCY_CHECKPOINT_COLUMNS).to_csv(tmp_path, index=False, encoding="utf-8")
    os.replace(tmp_path, path)


class NewsPipelineRunner:
    """Two-stage news relevancy + actor/stance pipeline with unlimited incrementing-pause retries."""

    def __init__(
        self,
        config: PipelineConfig,
        client: Optional[Any] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ):
        self.config = config
        self.sleep_fn = sleep_fn
        self._io_lock = threading.Lock()
        self.client = client or MultiKeyGenAIClient(config, sleep_fn=sleep_fn)
        self.rel_system_instruction = compose_system_instruction(
            RELEVANCY_SYSTEM_INSTRUCTION, config.custom_relevancy_prompt
        )
        self.act_system_instruction = compose_system_instruction(
            ACTOR_SYSTEM_INSTRUCTION, config.custom_actor_prompt
        )

    def _checkpoint_paths(self) -> Tuple[Path, Path]:
        base = Path(self.config.checkpoint_dir) / self.config.labeler_id
        if self.config.persist_checkpoints:
            base.mkdir(parents=True, exist_ok=True)
        return base / "relevancy_checkpoint.csv", base / "actors_checkpoint.csv"

    def _call_with_unlimited_retry(
        self,
        system_instruction: str,
        user_prompt: str,
        schema: Any,
        parser_fn: Callable[[str, Sequence[int]], Dict[int, Any]],
        expected_ids: Sequence[int],
        pbar: Optional[Any] = None,
    ) -> Dict[int, Any]:
        """Call model pool with unlimited retries; MultiKeyGenAIClient handles per-key cooldowns."""
        consecutive_hits = 0
        is_multi = isinstance(self.client, MultiKeyGenAIClient)
        while True:
            try:
                if is_multi:
                    raw_text = self.client.generate(
                        system_instruction, user_prompt, schema, pbar=pbar, pbar_lock=self._io_lock
                    )
                else:
                    raw_text = self.client.generate(system_instruction, user_prompt, schema)
                parsed = parser_fn(raw_text, expected_ids)
                if parsed:
                    return parsed
                raise ValueError(f"Output JSON tidak memuat ID yang diharapkan {list(expected_ids)}: {raw_text[:120]!r}")
            except FatalPipelineError:
                raise
            except KeyScopedError as e:
                # Key slot already put into incrementing cooldown inside MultiKeyGenAIClient;
                # immediately loop to pick the next ready key (sleeping only if all keys are cooling).
                consecutive_hits += 1
                if pbar is not None:
                    reason = "Rate limit" if _RATE_LIMIT_RE.search(str(e.original)) else type(e.original).__name__
                    with self._io_lock:
                        pbar.set_postfix_str(f"Key #{e.key_index + 1} {reason} -> switching key")
            except Exception as e:
                if _FATAL_RE.search(str(e)):
                    raise FatalPipelineError(str(e)[:400]) from e
                pause_sec = compute_incrementing_pause(
                    e,
                    consecutive_hits,
                    self.config.initial_pause_sec,
                    self.config.pause_step_sec,
                    self.config.max_pause_sec,
                )
                consecutive_hits += 1
                reason = "Rate limit/quota" if _RATE_LIMIT_RE.search(str(e)) else type(e).__name__
                sleep_with_progress(
                    pause_sec, pbar=pbar, reason=reason, attempt=consecutive_hits,
                    sleep_fn=self.sleep_fn, pbar_lock=self._io_lock,
                )

    def _process_relevancy_batch(self, batch_df: pd.DataFrame, pbar: Optional[Any]) -> Dict[int, RelevancyItem]:
        """Process a relevancy batch; split to singletons if any ID is missing."""
        prompt_parts = ["Analisis relevansi artikel-artikel berita berikut terhadap isu PLTU/PLTN di Indonesia:\n"]
        for _, row in batch_df.iterrows():
            rid = int(row["row_id"])
            title = str(row["title"])
            author = str(row.get("author", "")).strip()
            author_line = f"Penulis/Byline: {author}\n" if author else ""
            raw_content = str(row["content"])
            body = (
                extract_condensed_context(title, raw_content, max_words=self.config.max_condensed_words)
                if self.config.use_condensed_context
                else raw_content[:4500]
            )
            prompt_parts.append(f"--- DOKUMEN ID: {rid} ---\n{author_line}Judul: {title}\nIsi Ringkas:\n{body}\n")
        full_prompt = "\n".join(prompt_parts)
        expected_ids = [int(x) for x in batch_df["row_id"].tolist()]

        parsed = self._call_with_unlimited_retry(
            self.rel_system_instruction,
            full_prompt,
            RelevancyBatchResponse,
            parse_relevancy_response,
            expected_ids,
            pbar=pbar,
        )
        missing = [rid for rid in expected_ids if rid not in parsed]
        if missing and len(batch_df) > 1:
            for rid in missing:
                sub_df = batch_df[batch_df["row_id"] == rid]
                parsed.update(self._process_relevancy_batch(sub_df, pbar))
        return parsed

    def _process_actors_batch(self, batch_df: pd.DataFrame, pbar: Optional[Any]) -> Dict[int, ArticleActorDetection]:
        """Process an actor-extraction batch; split to singletons if any ID is missing."""
        prompt_parts = [
            "Berikut adalah teks artikel berita. Ekstrak tokoh kunci beserta bukti kutipan verbatim, "
            "tentukan `target_topic` (`PLTU`, `PLTN`, atau `UMUM`) langsung dari isi pernyataan tiap tokoh, "
            "dan klasifikasikan sikap (`stance`) terhadap `target_topic` tersebut:\n"
        ]
        for _, row in batch_df.iterrows():
            rid = int(row["row_id"])
            target_fokus = str(row.get("target", "UMUM")).strip() or "UMUM"
            title = str(row["title"])
            author = str(row.get("author", "")).strip()
            author_line = f"Penulis/Byline: {author}\n" if author else ""
            content = prune_long_article_paragraphs(
                str(row["content"]), max_chars=self.config.max_actor_content_chars
            )
            prompt_parts.append(
                f"--- DOKUMEN ID: {rid} ---\n"
                f"Konteks Keyword Crawler (referensi awal saja; tentukan target_topic aktual dari isi kutipan): {target_fokus}\n"
                f"{author_line}"
                f"Judul: {title}\n"
                f"Isi Teks:\n{content}\n"
            )
        full_prompt = "\n".join(prompt_parts)
        expected_ids = [int(x) for x in batch_df["row_id"].tolist()]

        parsed = self._call_with_unlimited_retry(
            self.act_system_instruction,
            full_prompt,
            BatchActorDetectionResponse,
            parse_actors_response,
            expected_ids,
            pbar=pbar,
        )
        missing = [rid for rid in expected_ids if rid not in parsed]
        if missing and len(batch_df) > 1:
            for rid in missing:
                sub_df = batch_df[batch_df["row_id"] == rid]
                parsed.update(self._process_actors_batch(sub_df, pbar))
        return parsed

    def run_relevancy_stage(self, df: pd.DataFrame) -> pd.DataFrame:
        """Execute Stage 1 (local pre-filter + LLM pool) with tqdm progress bar & per-batch checkpointing."""
        rel_cp_path, _ = self._checkpoint_paths()
        rel_map: Dict[int, Dict[str, Any]] = {}

        if self.config.seed_relevancy_checkpoint and Path(self.config.seed_relevancy_checkpoint).exists():
            df_seed = pd.read_csv(self.config.seed_relevancy_checkpoint)
            for _, r in df_seed.iterrows():
                rel_flag = bool(r["relevancy"])
                raw_topic = r.get("discussion_topic", "")
                raw_actor = r.get("has_actor_statement", rel_flag)
                coerced_actor = _coerce_bool(raw_actor) if pd.notna(raw_actor) else rel_flag
                rel_map[int(r["row_id"])] = {
                    "relevancy": rel_flag,
                    "confidence": float(r["confidence"]),
                    "discussion_topic": "" if (not rel_flag or pd.isna(raw_topic)) else str(raw_topic).strip(),
                    "has_actor_statement": False if not rel_flag else (True if coerced_actor is None else coerced_actor),
                    "reasoning": str(r.get("reasoning", "")),
                    "filtered_by": str(r.get("filtered_by", "STAGE_2_GEMINI")),
                }

        if self.config.persist_checkpoints and rel_cp_path.exists():
            df_cp = pd.read_csv(rel_cp_path)
            needs_migration = not set(RELEVANCY_CHECKPOINT_COLUMNS).issubset(df_cp.columns) or (
                list(df_cp.columns[: len(RELEVANCY_CHECKPOINT_COLUMNS)]) != RELEVANCY_CHECKPOINT_COLUMNS
            )
            for _, r in df_cp.iterrows():
                rel_flag = bool(r["relevancy"])
                raw_topic = r.get("discussion_topic", "")
                raw_actor = r.get("has_actor_statement", rel_flag)
                coerced_actor = _coerce_bool(raw_actor) if pd.notna(raw_actor) else rel_flag
                rel_map[int(r["row_id"])] = {
                    "relevancy": rel_flag,
                    "confidence": float(r["confidence"]),
                    "discussion_topic": "" if (not rel_flag or pd.isna(raw_topic)) else normalize_discussion_topic(raw_topic),
                    "has_actor_statement": False if not rel_flag else (True if coerced_actor is None else coerced_actor),
                    "reasoning": str(r.get("reasoning", "")),
                    "filtered_by": str(r.get("filtered_by", "STAGE_2_GEMINI")),
                }
            if needs_migration:
                with self._io_lock:
                    _write_relevancy_checkpoint_atomic(rel_cp_path, rel_map)

        df_out = df.copy()
        unprocessed = df_out[~df_out["row_id"].isin(rel_map.keys())].copy()
        total_n = len(df_out)
        initial_done = sum(1 for rid in df_out["row_id"] if rid in rel_map)

        with tqdm(total=total_n, initial=initial_done, desc=f"[Stage 1 Relevancy | {self.config.labeler_id}]", unit="art") as pbar:
            if len(unprocessed) > 0:
                local_rows: List[Dict[str, Any]] = []
                llm_indices: List[int] = []

                for idx, row in unprocessed.iterrows():
                    rid = int(row["row_id"])
                    if self.config.use_local_prefilter and not passes_local_domain_filter(str(row["title"]), str(row["content"])):
                        rec = {
                            "relevancy": False,
                            "confidence": 1.0,
                            "discussion_topic": "",
                            "has_actor_statement": False,
                            "reasoning": "Local Domain Pre-filter: Tidak memuat fokus substantif PLTU/PLTN di Indonesia.",
                            "filtered_by": "STAGE_1_LOCAL",
                        }
                        rel_map[rid] = rec
                        local_rows.append({"row_id": rid, **rec})
                    else:
                        llm_indices.append(idx)

                if local_rows:
                    if self.config.persist_checkpoints:
                        with self._io_lock:
                            pd.DataFrame(local_rows)[RELEVANCY_CHECKPOINT_COLUMNS].to_csv(
                                rel_cp_path, mode="a", index=False, header=not rel_cp_path.exists(), encoding="utf-8"
                            )
                    pbar.update(len(local_rows))

                if llm_indices:
                    cand_df = unprocessed.loc[llm_indices]
                    bsize = max(1, self.config.relevancy_batch_size)
                    batches = [cand_df.iloc[i : i + bsize] for i in range(0, len(cand_df), bsize)]
                    workers = max(1, int(self.config.max_workers))

                    def _run_batch(batch_df: pd.DataFrame) -> None:
                        parsed = self._process_relevancy_batch(batch_df, pbar)
                        batch_rows: List[Dict[str, Any]] = []
                        for rid, item in parsed.items():
                            rel_flag = bool(item.relevancy)
                            rec = {
                                "relevancy": rel_flag,
                                "confidence": float(item.confidence),
                                "discussion_topic": "" if not rel_flag else str(item.discussion_topic or "").strip(),
                                "has_actor_statement": False if not rel_flag else bool(item.has_actor_statement),
                                "reasoning": str(item.reasoning),
                                "filtered_by": "STAGE_2_GEMINI",
                            }
                            batch_rows.append({"row_id": rid, **rec})
                        with self._io_lock:
                            for br in batch_rows:
                                rel_map[br["row_id"]] = {k: v for k, v in br.items() if k != "row_id"}
                            if batch_rows and self.config.persist_checkpoints:
                                pd.DataFrame(batch_rows)[RELEVANCY_CHECKPOINT_COLUMNS].to_csv(
                                    rel_cp_path, mode="a", index=False, header=not rel_cp_path.exists(), encoding="utf-8"
                                )
                            pbar.set_postfix_str("OK")
                            pbar.update(len(batch_df))
                        if self.config.inter_batch_delay_sec > 0:
                            self.sleep_fn(self.config.inter_batch_delay_sec)

                    if workers == 1:
                        for b_df in batches:
                            _run_batch(b_df)
                    else:
                        with ThreadPoolExecutor(max_workers=workers) as ex:
                            futures = [ex.submit(_run_batch, b_df) for b_df in batches]
                            for fut in as_completed(futures):
                                fut.result()

        df_out["pred_relevancy"] = df_out["row_id"].map(lambda x: rel_map.get(x, {}).get("relevancy", False))
        df_out["relevancy_confidence"] = df_out["row_id"].map(lambda x: rel_map.get(x, {}).get("confidence", 0.0))
        df_out["discussion_topic"] = df_out["row_id"].map(lambda x: rel_map.get(x, {}).get("discussion_topic", ""))
        df_out["has_actor_statement"] = df_out["row_id"].map(lambda x: rel_map.get(x, {}).get("has_actor_statement", False))
        df_out["relevancy_reasoning"] = df_out["row_id"].map(lambda x: rel_map.get(x, {}).get("reasoning", ""))
        df_out["relevancy_filter_tier"] = df_out["row_id"].map(lambda x: rel_map.get(x, {}).get("filtered_by", "UNKNOWN"))
        return df_out

    def run_actor_stage(self, df_with_rel: pd.DataFrame) -> Dict[int, List[Dict[str, Any]]]:
        """Execute Stage 2 strictly on `pred_relevancy == True` with tqdm & per-batch checkpointing."""
        _, act_cp_path = self._checkpoint_paths()
        actor_preds: Dict[int, List[Dict[str, Any]]] = {}

        if self.config.persist_checkpoints and act_cp_path.exists():
            df_cp = pd.read_csv(act_cp_path)
            for rid_val, grp in df_cp.groupby("row_id"):
                rid = int(rid_val)
                actor_preds[rid] = []
                for _, r in grp.iterrows():
                    name = str(r.get("actor_name", "")).strip() if pd.notna(r.get("actor_name")) else ""
                    if name:
                        actor_preds[rid].append({
                            "actor_name": name,
                            "role_or_affiliation": str(r.get("role_or_affiliation", "")).strip() if pd.notna(r.get("role_or_affiliation")) else "",
                            "target_topic": str(r.get("target_topic", "")).strip() if pd.notna(r.get("target_topic")) else "",
                            "speech_act_type": str(r.get("speech_act_type", "")).strip() if pd.notna(r.get("speech_act_type")) else "",
                            "verbatim_evidence": str(r.get("verbatim_evidence", "")).strip() if pd.notna(r.get("verbatim_evidence")) else "",
                            "start_char": int(r["start_char"]) if pd.notna(r.get("start_char")) else -1,
                            "end_char": int(r["end_char"]) if pd.notna(r.get("end_char")) else -1,
                            "stance": str(r.get("stance", "")).strip().lower() if pd.notna(r.get("stance")) else "",
                            "rationale": str(r.get("rationale", "")).strip() if pd.notna(r.get("rationale")) else "",
                        })

        rel_df = df_with_rel[df_with_rel["pred_relevancy"] == True].copy()  # noqa: E712
        unprocessed = rel_df[~rel_df["row_id"].isin(actor_preds.keys())].copy()
        already_done = len(rel_df) - len(unprocessed)

        with tqdm(total=len(rel_df), initial=already_done, desc=f"[Stage 2 Actors | {self.config.labeler_id}]", unit="art") as pbar:
            if len(unprocessed) > 0:
                if self.config.skip_no_actor_articles and "has_actor_statement" in unprocessed.columns:
                    no_actor_df = unprocessed[unprocessed["has_actor_statement"] == False]  # noqa: E712
                    if len(no_actor_df) > 0:
                        skip_rows: List[Dict[str, Any]] = []
                        for _, row in no_actor_df.iterrows():
                            rid = int(row["row_id"])
                            actor_preds[rid] = []
                            skip_rows.append({
                                "row_id": rid, "actor_name": "", "role_or_affiliation": "",
                                "target_topic": "", "speech_act_type": "", "verbatim_evidence": "",
                                "start_char": -1, "end_char": -1, "stance": "", "rationale": "",
                            })
                        if self.config.persist_checkpoints:
                            with self._io_lock:
                                pd.DataFrame(skip_rows).to_csv(
                                    act_cp_path, mode="a", index=False, header=not act_cp_path.exists(), encoding="utf-8"
                                )
                        pbar.update(len(no_actor_df))
                    unprocessed = unprocessed[unprocessed["has_actor_statement"] != False].copy()  # noqa: E712

            if len(unprocessed) > 0:
                bsize = max(1, self.config.actor_batch_size)
                batches = [unprocessed.iloc[i : i + bsize] for i in range(0, len(unprocessed), bsize)]
                workers = max(1, int(self.config.max_workers))

                def _run_act_batch(batch_df: pd.DataFrame) -> None:
                    parsed = self._process_actors_batch(batch_df, pbar)
                    cp_rows: List[Dict[str, Any]] = []
                    local_map: Dict[int, List[Dict[str, Any]]] = {}
                    for _, row in batch_df.iterrows():
                        rid = int(row["row_id"])
                        content = str(row["content"])
                        det = parsed.get(rid, ArticleActorDetection(id=rid, actors=[]))
                        local_map[rid] = []
                        if not det.actors:
                            cp_rows.append({
                                "row_id": rid, "actor_name": "", "role_or_affiliation": "",
                                "target_topic": "", "speech_act_type": "", "verbatim_evidence": "",
                                "start_char": -1, "end_char": -1, "stance": "", "rationale": "",
                            })
                        else:
                            for act in det.actors:
                                span = resolve_evidence_span(content, act.verbatim_evidence)
                                rec = {
                                    "actor_name": act.actor_name,
                                    "role_or_affiliation": act.role_or_affiliation,
                                    "target_topic": act.target_topic,
                                    "speech_act_type": act.speech_act_type,
                                    "verbatim_evidence": act.verbatim_evidence,
                                    "start_char": span["start_char"],
                                    "end_char": span["end_char"],
                                    "stance": act.stance.lower(),
                                    "rationale": act.rationale,
                                }
                                local_map[rid].append(rec)
                                cp_rows.append({"row_id": rid, **rec})
                    with self._io_lock:
                        actor_preds.update(local_map)
                        if cp_rows and self.config.persist_checkpoints:
                            pd.DataFrame(cp_rows).to_csv(
                                act_cp_path, mode="a", index=False, header=not act_cp_path.exists(), encoding="utf-8"
                            )
                        pbar.set_postfix_str("OK")
                        pbar.update(len(batch_df))
                    if self.config.inter_batch_delay_sec > 0:
                        self.sleep_fn(self.config.inter_batch_delay_sec)

                if workers == 1:
                    for b_df in batches:
                        _run_act_batch(b_df)
                else:
                    with ThreadPoolExecutor(max_workers=workers) as ex:
                        futures = [ex.submit(_run_act_batch, b_df) for b_df in batches]
                        for fut in as_completed(futures):
                            fut.result()

        return actor_preds

    def build_master_dataframe(
        self, df_with_rel: pd.DataFrame, actor_preds: Dict[int, List[Dict[str, Any]]]
    ) -> pd.DataFrame:
        """Consolidate article relevancy + actor stances into web-ready master DataFrame."""
        rows: List[Dict[str, Any]] = []
        stmt_id = 1
        for _, row in df_with_rel.iterrows():
            rid = int(row["row_id"])
            is_rel = bool(row["pred_relevancy"])
            preds = actor_preds.get(rid, []) if is_rel else []
            base = {
                "article_id": rid + 1,
                "row_id": rid,
                "doc_no": int(row["no"]),
                "labeler": self.config.labeler_id,
                "model_name": self.config.model_name,
                "platform": "News",
                "source": str(row["source"]),
                "target_energy": str(row["target"]).upper(),
                "target_code": str(row["target"]).upper(),
                "item_date": str(row["item_date"]),
                "publish_date": str(row["publish_date"]),
                "publish_year": None if pd.isna(row["publish_year"]) else int(row["publish_year"]),
                "publish_month": None if pd.isna(row["publish_month"]) else int(row["publish_month"]),
                "url": str(row["url"]),
                "title": str(row["title"]),
                "keyword": str(row["keyword"]),
                "is_relevant_pred": is_rel,
                "relevancy_confidence": float(row["relevancy_confidence"]),
                "discussion_topic": str(row.get("discussion_topic", "") or "").strip() if is_rel else "",
                "has_actor_statement": bool(row.get("has_actor_statement", is_rel)) if is_rel else False,
                "relevancy_reasoning": str(row["relevancy_reasoning"]),
                "relevancy_filter_tier": str(row["relevancy_filter_tier"]),
                "is_relevant_gold": None if pd.isna(row["gold_relevancy"]) else bool(row["gold_relevancy"]),
            }
            if not preds:
                rows.append({
                    "statement_id": stmt_id,
                    **base,
                    "actor_name": "",
                    "role_or_affiliation": "",
                    "target_topic": "",
                    "speech_act_type": "",
                    "verbatim_evidence": "",
                    "start_char": None,
                    "end_char": None,
                    "stance": "",
                    "stance_rationale": "",
                })
                stmt_id += 1
            else:
                for act in preds:
                    rows.append({
                        "statement_id": stmt_id,
                        **base,
                        "actor_name": act["actor_name"],
                        "role_or_affiliation": act["role_or_affiliation"],
                        "target_topic": act["target_topic"],
                        "speech_act_type": act["speech_act_type"],
                        "verbatim_evidence": act["verbatim_evidence"],
                        "start_char": None if act["start_char"] < 0 else int(act["start_char"]),
                        "end_char": None if act["end_char"] < 0 else int(act["end_char"]),
                        "stance": act["stance"].lower(),
                        "stance_rationale": act["rationale"],
                    })
                    stmt_id += 1
        return pd.DataFrame(rows)

    def export_web_outputs(
        self, df_master: pd.DataFrame, output_dir: Optional[str] = None
    ) -> Dict[str, str]:
        """Export model-scoped Master CSV, SQLite DB, and Postgres staging CSVs."""
        out_root = Path(output_dir or self.config.output_dir) / self.config.labeler_id
        out_root.mkdir(parents=True, exist_ok=True)

        master_csv = out_root / f"news_pipeline_master_output__{self.config.labeler_id}.csv"
        df_master.to_csv(master_csv, index=False, encoding="utf-8")

        # Articles dimension table
        article_rows = []
        for aid, grp in df_master.groupby("article_id", sort=False):
            first = grp.iloc[0]
            total_actors = int(grp["actor_name"].fillna("").str.strip().ne("").sum())
            article_rows.append({
                "article_id": int(aid),
                "doc_no": int(first["doc_no"]),
                "labeler": self.config.labeler_id,
                "platform": "News",
                "source": first["source"],
                "target_energy": first["target_energy"],
                "target_code": first["target_code"],
                "item_date": first["item_date"],
                "publish_date": first["publish_date"],
                "publish_year": first["publish_year"],
                "publish_month": first["publish_month"],
                "title": first["title"],
                "url": first["url"],
                "keyword": first["keyword"],
                "is_relevant": bool(first["is_relevant_pred"]),
                "relevancy_confidence": float(first["relevancy_confidence"]),
                "discussion_topic": first.get("discussion_topic", ""),
                "has_actor_statement": bool(first.get("has_actor_statement", False)),
                "relevancy_reasoning": first["relevancy_reasoning"],
                "relevancy_filter_tier": first["relevancy_filter_tier"],
                "total_actors_detected": total_actors,
            })
        df_articles = pd.DataFrame(article_rows)

        df_stances = df_master[[
            "statement_id", "article_id", "doc_no", "labeler", "platform", "target_energy",
            "item_date", "is_relevant_pred", "actor_name", "role_or_affiliation",
            "target_topic", "speech_act_type", "verbatim_evidence", "start_char",
            "end_char", "stance", "stance_rationale",
        ]].rename(columns={"is_relevant_pred": "is_relevant"})

        df_labelers = pd.DataFrame([{
            "labeler": self.config.labeler_id,
            "labeler_type": "model",
            "provider": "Google AI Studio (google-genai SDK)",
            "task": "multi",
            "model_name": self.config.model_name,
            "has_custom_prompt": self.config.has_custom_prompt,
            "prompt_hash": self.config.prompt_hash,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }])

        db_path = out_root / f"news_stance_database__{self.config.labeler_id}.db"
        if db_path.exists():
            db_path.unlink()
        conn = sqlite3.connect(db_path)
        try:
            df_labelers.to_sql("labelers", conn, if_exists="replace", index=False)
            df_articles.to_sql("articles", conn, if_exists="replace", index=False)
            df_stances.to_sql("actor_stances", conn, if_exists="replace", index=False)
            df_master.to_sql("master_news_stance", conn, if_exists="replace", index=False)
            conn.execute("CREATE INDEX idx_master_filters ON master_news_stance(labeler, target_energy, platform, item_date);")
            conn.execute("CREATE INDEX idx_articles_filters ON articles(labeler, target_energy, platform, item_date);")
            conn.execute("CREATE INDEX idx_stances_filters ON actor_stances(labeler, target_energy, platform, item_date);")
            conn.execute("""
                CREATE VIEW v_analysis_detail AS
                SELECT statement_id, article_id, doc_no, labeler, model_name, platform, source,
                       target_energy, target_code, item_date, publish_date, publish_year,
                       publish_month, title, url, keyword, is_relevant_pred AS is_relevant,
                       discussion_topic, has_actor_statement,
                       actor_name, role_or_affiliation, target_topic, stance, verbatim_evidence
                FROM master_news_stance;
            """)
            conn.commit()
        finally:
            conn.close()

        # Postgres / Supabase staging CSVs aligned with backend/main.py
        ref_csv = out_root / "ref_labeler.csv"
        bronze_csv = out_root / "bronze_news_articles.csv"
        gold_csv = out_root / "gold_news_actor_stances.csv"
        df_labelers.to_csv(ref_csv, index=False, encoding="utf-8")
        df_articles.to_csv(bronze_csv, index=False, encoding="utf-8")
        df_stances[df_stances["actor_name"].fillna("").str.strip().ne("")].to_csv(gold_csv, index=False, encoding="utf-8")

        return {
            "master_csv": str(master_csv),
            "sqlite_db": str(db_path),
            "ref_labeler_csv": str(ref_csv),
            "bronze_articles_csv": str(bronze_csv),
            "gold_stances_csv": str(gold_csv),
        }

    def run(self, df_raw: pd.DataFrame, export: bool = True) -> Tuple[pd.DataFrame, Dict[str, str]]:
        """Run full Stage 1 -> Topic Consolidation -> Stage 2 -> Actor Canonicalization -> Export."""
        df_std, _ = standardize_news_dataframe(df_raw)
        df_rel = self.run_relevancy_stage(df_std)
        if self.config.consolidate_topics:
            df_rel, _ = apply_topic_consolidation(
                df_rel,
                client=self.client if self.config.use_llm_topic_consolidation else None,
                use_llm=self.config.use_llm_topic_consolidation,
            )
        actor_preds = self.run_actor_stage(df_rel)
        if self.config.canonicalize_actor_names:
            actor_preds, _ = canonicalize_actors(
                actor_preds,
                extra_aliases=self.config.actor_alias_overrides or None,
            )
        df_master = self.build_master_dataframe(df_rel, actor_preds)
        paths = self.export_web_outputs(df_master) if export else {}
        return df_master, paths


def export_gemini_batch_jsonl(
    df: pd.DataFrame,
    stage: Literal["relevancy", "actors"],
    output_path: str | Path,
    config: PipelineConfig,
) -> Dict[str, Any]:
    """Export Gemini Batch API JSONL file for offline 20K+ runs (zero API calls, pure Python)."""
    if stage not in {"relevancy", "actors"}:
        raise ValueError(f"stage harus 'relevancy' atau 'actors', bukan {stage!r}")

    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    work_df = df.copy()
    if "row_id" not in work_df.columns:
        work_df["row_id"] = work_df.index.astype(int)

    skipped_local = 0
    if stage == "relevancy":
        sys_inst = compose_system_instruction(RELEVANCY_SYSTEM_INSTRUCTION, config.custom_relevancy_prompt)
        schema_json = json.dumps(RelevancyBatchResponse.model_json_schema(), ensure_ascii=False)
        if config.use_local_prefilter:
            keep_mask = [
                passes_local_domain_filter(str(r.get("title", "")), str(r.get("content", "")))
                for _, r in work_df.iterrows()
            ]
            skipped_local = int(sum(not k for k in keep_mask))
            work_df = work_df[keep_mask].copy()
        bsize = max(1, int(config.relevancy_batch_size))
    else:
        sys_inst = compose_system_instruction(ACTOR_SYSTEM_INSTRUCTION, config.custom_actor_prompt)
        schema_json = json.dumps(BatchActorDetectionResponse.model_json_schema(), ensure_ascii=False)
        if "pred_relevancy" in work_df.columns:
            work_df = work_df[work_df["pred_relevancy"] == True].copy()  # noqa: E712
        if config.skip_no_actor_articles and "has_actor_statement" in work_df.columns:
            before = len(work_df)
            work_df = work_df[work_df["has_actor_statement"] != False].copy()  # noqa: E712
            skipped_local = before - len(work_df)
        bsize = max(1, int(config.actor_batch_size))

    batches = [work_df.iloc[i : i + bsize] for i in range(0, len(work_df), bsize)]
    with out_path.open("w", encoding="utf-8") as f:
        for idx, batch_df in enumerate(batches):
            if stage == "relevancy":
                parts = ["Analisis relevansi artikel-artikel berita berikut terhadap isu PLTU/PLTN di Indonesia:\n"]
                for _, row in batch_df.iterrows():
                    rid = int(row["row_id"])
                    title = str(row.get("title", ""))
                    author = str(row.get("author", "")).strip()
                    author_line = f"Penulis/Byline: {author}\n" if author else ""
                    raw_content = str(row.get("content", ""))
                    body = (
                        extract_condensed_context(title, raw_content, max_words=config.max_condensed_words)
                        if config.use_condensed_context
                        else raw_content[:4500]
                    )
                    parts.append(f"--- DOKUMEN ID: {rid} ---\n{author_line}Judul: {title}\nIsi Ringkas:\n{body}\n")
            else:
                parts = [
                    "Berikut adalah teks artikel berita. Ekstrak tokoh kunci beserta bukti kutipan verbatim, "
                    "tentukan `target_topic` (`PLTU`, `PLTN`, atau `UMUM`) langsung dari isi pernyataan tiap tokoh, "
                    "dan klasifikasikan sikap (`stance`) terhadap `target_topic` tersebut:\n"
                ]
                for _, row in batch_df.iterrows():
                    rid = int(row["row_id"])
                    target_fokus = str(row.get("target", "UMUM")).strip() or "UMUM"
                    title = str(row.get("title", ""))
                    author = str(row.get("author", "")).strip()
                    author_line = f"Penulis/Byline: {author}\n" if author else ""
                    content = prune_long_article_paragraphs(
                        str(row.get("content", "")), max_chars=config.max_actor_content_chars
                    )
                    parts.append(
                        f"--- DOKUMEN ID: {rid} ---\n"
                        f"Konteks Keyword Crawler (referensi awal saja; tentukan target_topic aktual dari isi kutipan): {target_fokus}\n"
                        f"{author_line}"
                        f"Judul: {title}\n"
                        f"Isi Teks:\n{content}\n"
                    )
            prompt_text = (
                "\n".join(parts)
                + "\nKEMBALIKAN HANYA JSON VALID sesuai skema berikut:\n"
                + schema_json
            )
            payload = {
                "key": f"{stage}_batch_{idx:05d}",
                "request": {
                    "system_instruction": {"parts": [{"text": sys_inst}]},
                    "contents": [{"role": "user", "parts": [{"text": prompt_text}]}],
                    "generationConfig": {
                        "temperature": config.temperature,
                        "responseMimeType": "application/json",
                    },
                },
            }
            f.write(json.dumps(payload, ensure_ascii=False) + "\n")

    return {
        "stage": stage,
        "output_path": str(out_path),
        "total_requests": len(batches),
        "total_articles": int(len(work_df)),
        "skipped_local": skipped_local,
    }


def analyze_articles_for_web(records: List[Dict[str, Any]], config: PipelineConfig) -> List[Dict[str, Any]]:
    """In-memory helper for FastAPI backend when a user supplies model, API key, and custom prompt."""
    if not records:
        return []
    df_raw = pd.DataFrame(records)
    runner = NewsPipelineRunner(config=config)
    df_master, _ = runner.run(df_raw, export=False)
    return df_master.to_dict(orient="records")

