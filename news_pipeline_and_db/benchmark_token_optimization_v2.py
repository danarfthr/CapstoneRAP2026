"""
================================================================================
BENCHMARK & EVALUASI EFISIENSI TOKEN VERSION 2 (TWO-STAGE CASCADE)
================================================================================
Skrip benchmark offline untuk mengevaluasi efisiensi token dan akurasi (recall)
antara Pipeline Versi 1 (Baseline) vs Pipeline Versi 2 (Two-Stage Cascade).
Ground truth diambil dari: 'news baru - News fixx.csv' (42 artikel teranotasi pakar).
================================================================================
"""

import os
import re
import pandas as pd
import numpy as np
from news_pipeline_service import (
    passes_local_domain_filter,
    extract_condensed_context,
    prune_long_article_paragraphs,
)

def main():
    print("=" * 80)
    print("BENCHMARK OFFLINE EFISIENSI TOKEN & AKURASI: VERSION 1 VS VERSION 2")
    print("=" * 80)

    csv_path = 'news baru - News fixx.csv'
    if not os.path.exists(csv_path):
        print(f"Error: {csv_path} tidak ditemukan.")
        return

    df = pd.read_csv(csv_path)
    df['row_id'] = df.index
    # Ground truth: artikel relevan jika Stance1 bukan 'Irrelevant' dan tidak kosong
    df['gold_relevancy'] = (df['Stance1'] != 'Irrelevant') & (df['Stance1'].notna())

    total_docs = len(df)
    total_gold_rel = df['gold_relevancy'].sum()
    total_gold_irrel = total_docs - total_gold_rel

    print(f"Total Dokumen Uji:      {total_docs}")
    print(f"Dokumen Relevan (Gold): {total_gold_rel}")
    print(f"Dokumen Tidak Relevan:  {total_gold_irrel}")
    print("-" * 80)

    # -------------------------------------------------------------------------
    # 1. EVALUASI STAGE 1 (LOCAL PRE-FILTER SAFETY & RECALL)
    # -------------------------------------------------------------------------
    print("\n1. EVALUASI KEAMANAN & RECALL STAGE 1 (LOCAL PRE-FILTER):")
    stage1_passes = []
    for idx, row in df.iterrows():
        title = str(row.get('title', ''))
        content = str(row.get('content', ''))
        stage1_passes.append(passes_local_domain_filter(title, content))

    df['stage1_pass'] = stage1_passes

    # Matriks Kontinjensi Stage 1 vs Gold
    # True Positives: Gold True & Filter Pass True
    # False Negatives: Gold True & Filter Pass False (BAHAYA jika > 0)
    # True Negatives: Gold False & Filter Pass False (Berhasil disaring dengan 0 token)
    # False Positives: Gold False & Filter Pass True (Lolos ke Stage 2 LLM untuk diputuskan Gemini)
    tp1 = int(((df['gold_relevancy'] == True) & (df['stage1_pass'] == True)).sum())
    fn1 = int(((df['gold_relevancy'] == True) & (df['stage1_pass'] == False)).sum())
    tn1 = int(((df['gold_relevancy'] == False) & (df['stage1_pass'] == False)).sum())
    fp1 = int(((df['gold_relevancy'] == False) & (df['stage1_pass'] == True)).sum())

    recall1 = tp1 / (tp1 + fn1) if (tp1 + fn1) > 0 else 0.0

    print(f"  - True Positives (Relevan Lolos ke LLM):    {tp1} / {total_gold_rel}")
    print(f"  - False Negatives (Artikel Relevan Terbuang): {fn1}  <-- WAJIB 0")
    print(f"  - True Negatives (Irrelevant Disaring Lokal):  {tn1} / {total_gold_irrel} ({tn1/max(1, total_gold_irrel)*100:.1f}%)")
    print(f"  - False Positives (Irrelevant Dikirim ke LLM): {fp1}")
    print(f"  - STAGE 1 RECALL RATE:                        {recall1*100:.2f}%")

    if fn1 == 0:
        print("  [VERIFIKASI LOLOS]: Zero False-Negatives terbukti! Tidak ada dokumen kebijakan energi yang hilang di Stage 1.")
    else:
        print("  [PERINGATAN]: Ditemukan false negative! Perluasan kamus regex diperlukan.")

    # -------------------------------------------------------------------------
    # 2. EVALUASI PENGHEMATAN TOKEN & KARAKTER (VERSION 1 VS VERSION 2)
    # -------------------------------------------------------------------------
    print("\n2. PENGUKURAN PENGHEMATAN KARAKTER / TOKEN (VERSION 1 VS VERSION 2):")
    
    # Baseline V1: Semua dokumen dikirim dengan potongan s/d 4.500 karakter
    v1_input_chars = 0
    v1_api_calls = 0

    # Version 2: Dokumen ditolak di Stage 1 menghabiskan 0 karakter & 0 API call.
    # Dokumen lolos Stage 1 dikirim dalam bentuk condensed context (~300 kata).
    v2_input_chars = 0
    v2_api_calls = 0

    for idx, row in df.iterrows():
        title = str(row.get('title', ''))
        content = str(row.get('content', ''))

        # Version 1 Baseline
        v1_input_chars += len(content[:4500]) + len(title)
        v1_api_calls += 1

        # Version 2 Cascade
        if row['stage1_pass']:
            condensed = extract_condensed_context(title, content, max_words=300)
            v2_input_chars += len(condensed)
            v2_api_calls += 1
        else:
            # Stage 1 drops with zero API calls and zero tokens
            pass

    char_savings_abs = v1_input_chars - v2_input_chars
    char_savings_pct = (char_savings_abs / v1_input_chars) * 100
    api_call_savings_pct = ((v1_api_calls - v2_api_calls) / v1_api_calls) * 100

    print(f"  Version 1 Baseline (Raw Text up to 4500 chars):")
    print(f"    - Total Input Characters Sent: {v1_input_chars:,} chars (~{v1_input_chars // 4:,} tokens)")
    print(f"    - Total LLM API Calls:         {v1_api_calls} calls")
    print()
    print(f"  Version 2 Two-Stage Cascade (Pre-Filter + Condensed Context):")
    print(f"    - Total Input Characters Sent: {v2_input_chars:,} chars (~{v2_input_chars // 4:,} tokens)")
    print(f"    - Total LLM API Calls:         {v2_api_calls} calls")
    print()
    print(f"  REDUKSI / PENGHEMATAN PADA DATASET SAMPEL:")
    print(f"    - Pengurangan Karakter/Token Input: {char_savings_pct:.2f}% (Hemat {char_savings_abs:,} karakter)")
    print(f"    - Pengurangan Panggilan API:        {api_call_savings_pct:.2f}%")

    # -------------------------------------------------------------------------
    # 3. ESTIMASI PROYEKSI PADA DATASET BESAR (20.000 ARTIKEL)
    # -------------------------------------------------------------------------
    print("\n3. PROYEKSI PADA DATASET LENGKAP (news_dataset.csv ~20.000 ARTIKEL):")
    # Pada dataset berita umum 20.000 artikel, sekitar 85-90% artikel adalah berita umum
    # (kriminal umum, olahraga, selebriti, gaya hidup) yang tidak memuat kata kunci PLTU/PLTN.
    est_total_articles = 20000
    est_stage1_drop_rate = 0.85 # 85% disaring di Stage 1
    est_candidates = int(est_total_articles * (1 - est_stage1_drop_rate)) # 3,000 artikel ke LLM

    # Rata-rata token per dokumen V1 (~800 token) vs V2 (~220 token)
    avg_tokens_v1 = 800
    avg_tokens_v2 = 220

    total_tokens_v1_est = est_total_articles * avg_tokens_v1
    total_tokens_v2_est = est_candidates * avg_tokens_v2
    total_savings_pct = ((total_tokens_v1_est - total_tokens_v2_est) / total_tokens_v1_est) * 100

    print(f"  Estimasi Ukuran Dataset:               {est_total_articles:,} artikel")
    print(f"  Artikel Disaring Lokal di Stage 1:     {int(est_total_articles * est_stage1_drop_rate):,} artikel (0 Token)")
    print(f"  Artikel Dikirim ke Gemini di Stage 2:  {est_candidates:,} artikel")
    print()
    print(f"  Total Token Input Version 1 (Baseline): ~{total_tokens_v1_est:,} tokens")
    print(f"  Total Token Input Version 2 (Cascade):  ~{total_tokens_v2_est:,} tokens")
    print(f"  PROYEKSI TOTAL PENGHEMATAN TOKEN:      {total_savings_pct:.1f}%")
    print("=" * 80)

    # -------------------------------------------------------------------------
    # 4. EVALUASI V3 PADA DATASET PENUH & PRESERVASI EVIDENCE STAGE 2
    # -------------------------------------------------------------------------
    ds_path = 'news_dataset.csv'
    rc_path = 'relevancy_checkpoint_merged_full.csv'
    ac_path = 'actors_checkpoint.csv'
    if os.path.exists(ds_path) and os.path.exists(rc_path) and os.path.exists(ac_path):
        print("\n4. EVALUASI V3 PADA DATASET PENUH (20K ARTIKEL) & STAGE 2 PRUNING:")
        df_full = pd.read_csv(ds_path, usecols=['title', 'content'])
        df_full['row_id'] = df_full.index
        rc = pd.read_csv(rc_path)
        m = df_full.merge(rc, on='row_id', how='inner')

        m['pass_v3'] = [passes_local_domain_filter(r['title'], r['content']) for _, r in m.iterrows()]
        old_pass = int((m['filtered_by'] == 'STAGE_2_GEMINI').sum())
        old_llm_false = int(((m['filtered_by'] == 'STAGE_2_GEMINI') & (m['relevancy'] == False)).sum())
        new_pass = int(m['pass_v3'].sum())
        new_llm_false = int(((m['pass_v3'] == True) & (m['relevancy'] == False)).sum())
        fp_saved = old_llm_false - new_llm_false
        fp_saved_pct = (fp_saved / max(1, old_llm_false)) * 100

        print(f"  - Stage 1A V2 Pass: {old_pass:,} (LLM False: {old_llm_false:,})")
        print(f"  - Stage 1A V3 Pass: {new_pass:,} (prev LLM False: {new_llm_false:,})")
        print(f"  - Prev LLM False Dieliminasi Lokal (0 Token): {fp_saved:,} ({fp_saved_pct:.1f}%)")

        ac = pd.read_csv(ac_path)
        has_act = ac[ac['actor_name'].fillna('').str.strip().ne('') & (ac['start_char'] >= 0)].merge(
            df_full[['row_id', 'content']], on='row_id', how='inner'
        )
        orig_chars = 0
        pruned_chars = 0
        preserved = 0
        for _, r in has_act.iterrows():
            c = str(r['content'])
            ev = str(r['verbatim_evidence']).strip(' "“\'”«»').strip()
            pr = prune_long_article_paragraphs(c, max_chars=6000)
            orig_chars += min(len(c), 8500)
            pruned_chars += len(pr)
            if ev.lower() in pr.lower() or (len(ev) >= 15 and ev[:35].strip().lower() in pr.lower()):
                preserved += 1
        pres_pct = (preserved / max(1, len(has_act))) * 100
        save_pct = ((orig_chars - pruned_chars) / max(1, orig_chars)) * 100
        print(f"  - Stage 2 Verbatim Evidence Preserved (max_chars=6000): {preserved:,}/{len(has_act):,} ({pres_pct:.2f}%)")
        print(f"  - Stage 2 Input Chars: {orig_chars:,} -> {pruned_chars:,} (hemat {save_pct:.1f}%)")
        print("=" * 80)

if __name__ == '__main__':
    main()

