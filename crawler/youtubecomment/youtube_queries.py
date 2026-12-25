"""Query pencarian khusus YouTube, diturunkan dari crawler/query_config.py.

Daftar bersama tidak diubah supaya crawler News tidak terpengaruh. Di YouTube, query tanpa konteks
menarik video luar negeri atau video sains umum: pada data lama, "small modular reactor" hanya
menghasilkan 13 komentar relevan dari 9.020, dan "thorium" 732 dari 16.772. Pengganti di bawah
dicek lewat judul hasil pencarian ytsearch10 (25 Desember 2026).
"""
from query_config import KEYWORDS

# query lama -> pengganti; list kosong = dibuang karena sudah tercakup query lain
REPLACEMENTS = {
    # satu kata
    "PLTN": ["proyek PLTN di Indonesia"],
    "PLTU": ["proyek PLTU di Indonesia"],
    "thorium": ["thorium PLTN", "thorium nuklir Indonesia"],
    "BAPETEN": ["BAPETEN PLTN nuklir"],
    # tanpa konteks Indonesia / PLTN
    "pembangkit listrik tenaga nuklir": ["pembangkit listrik tenaga nuklir Indonesia"],
    "listrik tenaga nuklir": [],
    "energi nuklir": ["energi nuklir Indonesia"],
    "reaktor nuklir": ["reaktor nuklir Indonesia"],
    "SMR reaktor modular": ["SMR reaktor modular Indonesia"],
    "small modular reactor": ["small modular reactor Indonesia"],
    "limbah radioaktif": ["limbah nuklir PLTN Indonesia"],
    "radiasi nuklir": ["bahaya PLTN Indonesia"],
    "keselamatan nuklir": ["keselamatan PLTN Indonesia"],
    "PLTN Muria": ["rencana PLTN Muria Jepara"],
    # video edukasi cara kerja turbin: 0 relevan dari 2.475 komentar, sudah ada "PLTU batu bara"
    "pembangkit listrik tenaga uap": [],
    "ekspor batu bara listrik": ["pasokan batu bara PLTU"],
}


def build(keywords: list) -> list:
    """[(query, target)] dengan penggantian diterapkan, tanpa query ganda."""
    result = {}
    for query, target in keywords:
        for replacement in REPLACEMENTS.get(query, [query]):
            result.setdefault(replacement, target)
    return list(result.items())


YOUTUBE_KEYWORDS = build(KEYWORDS)
YOUTUBE_TARGET_MAP = dict(YOUTUBE_KEYWORDS)
