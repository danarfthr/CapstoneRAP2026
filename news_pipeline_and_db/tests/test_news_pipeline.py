"""
Permanent offline automated test suite for the V3 News NLP Pipeline.
Runs completely with mocked LLM clients (0 API quota used).

Usage:
    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

import pandas as pd

import news_pipeline_service as nps

ROOT_DIR = Path(__file__).resolve().parents[1]


class TestLocalDomainFilter(unittest.TestCase):
    def test_faba_paving_block_csr_rejected(self):
        self.assertFalse(
            nps.passes_local_domain_filter(
                "PLN Manfaatkan Limbah FABA PLTU Suralaya untuk Paving Block dan Bedah Rumah",
                "PT PLN mengolah limbah fly ash bottom ash (FABA) dari PLTU menjadi batako dan material bangunan untuk program CSR bedah rumah warga.",
            )
        )

    def test_pltu_policy_mentioning_material_bangunan_passes(self):
        self.assertTrue(
            nps.passes_local_domain_filter(
                "Aktivis Kritik Polusi Udara dan Emisi PLTU Suralaya Meski FABA Jadi Paving Block",
                "WALHI mendesak pensiun dini PLTU Suralaya karena pencemaran udara dan emisi tinggi, meski limbahnya diolah menjadi material bangunan.",
            )
        )

    def test_pltu_operational_mentioning_material_bangunan_passes(self):
        self.assertTrue(
            nps.passes_local_domain_filter(
                "Harga Batu Bara Naik, Biaya Operasional PLTU dan Harga Material Bangunan Terdampak",
                "Kenaikan harga batu bara memengaruhi biaya operasional PLTU di Jawa serta harga material bangunan di pasar domestik.",
            )
        )

    def test_foreign_thorium_news_rejected(self):
        self.assertFalse(
            nps.passes_local_domain_filter(
                "China Temukan Cadangan Thorium Raksasa di Mongolia Dalam",
                "Para ilmuwan di Beijing menemukan deposit thorium besar yang bisa memasok energi selama ribuan tahun bagi Tiongkok.",
            )
        )

    def test_indonesia_thorium_research_passes(self):
        self.assertTrue(
            nps.passes_local_domain_filter(
                "BRIN Kembangkan Riset Thorium untuk Pembangkit Listrik Tenaga Nuklir di Indonesia",
                "Peneliti BRIN menyatakan pemanfaatan thorium sebagai bahan bakar reaktor nuklir di Bangka Belitung sangat potensial untuk kelistrikan RI.",
            )
        )

    def test_non_pltu_pltn_renewables_rejected(self):
        self.assertFalse(
            nps.passes_local_domain_filter(
                "Pemerintah Resmikan PLTS Terapung Cirata, PLTA, PLTP, dan PLTSa di Jawa Barat",
                "Kementerian ESDM meresmikan pembangkit listrik tenaga surya (PLTS), PLTA, dan PLTSa untuk memperkuat pasokan listrik bersih.",
            )
        )


class TestBoilerplateAndPruning(unittest.TestCase):
    def test_boilerplate_removal(self):
        raw = (
            "Paragraf pertama tentang PLTU.\n"
            "Baca juga: Berita lain yang tidak relevan\n"
            "Advertisement\n"
            "Scroll to continue with content\n"
            "Paragraf kedua kutipan tokoh.\n"
            "Artikel ini telah tayang di Kompas.com"
        )
        cleaned = nps.clean_article_boilerplate(raw)
        self.assertNotIn("Baca juga", cleaned)
        self.assertNotIn("Advertisement", cleaned)
        self.assertNotIn("Scroll to continue", cleaned)
        self.assertNotIn("Artikel ini telah tayang", cleaned)
        self.assertIn("Paragraf kedua kutipan tokoh.", cleaned)

    def test_long_multi_paragraph_all_energy_preserves_tail_quote_and_grounding(self):
        energy_paras = [
            f"Paragraf {i}: Pembahasan PLTU dan emisi batubara di Indonesia terus berlanjut setiap tahunnya. " * 5
            for i in range(20)
        ]
        quote = "PLTN akan mulai dibangun pada 2032 sebagai penopang beban dasar."
        tail_quote = f'Menteri ESDM menegaskan, "{quote}"'
        article = "\n".join(energy_paras + [tail_quote])

        pruned = nps.prune_long_article_paragraphs(article, max_chars=6000)
        self.assertLessEqual(len(pruned), 6000)
        self.assertIn(tail_quote, pruned)

        span = nps.resolve_evidence_span(article, quote)
        self.assertTrue(span["is_grounded"])
        self.assertEqual(span["match_type"], "EXACT")

    def test_single_giant_paragraph_preserves_tail_quote_and_grounding(self):
        quote = "Kami menolak keras perpanjangan operasi PLTU Suralaya karena polusi udara semakin parah."
        tail_quote = f'Direktur WALHI menyatakan, "{quote}"'
        article = ("Latar belakang sejarah ekonomi daerah tanpa baris baru. " * 120) + " " + tail_quote

        self.assertGreater(len(article), 6000)
        pruned = nps.prune_long_article_paragraphs(article, max_chars=6000)
        self.assertLessEqual(len(pruned), 6000)
        self.assertIn(quote, pruned)

        span = nps.resolve_evidence_span(article, quote)
        self.assertTrue(span["is_grounded"])
        self.assertEqual(span["match_type"], "EXACT")


class TestResponseParsersAndTopicNormalization(unittest.TestCase):
    def test_valid_json_response(self):
        payload = json.dumps({
            "results": [{
                "id": 1,
                "relevancy": True,
                "confidence": 0.95,
                "discussion_topic": "pensiun dini pltu",
                "has_actor_statement": True,
                "reasoning": "Relevan terhadap kebijakan pensiun dini.",
            }]
        })
        parsed = nps.parse_relevancy_response(payload, [1])
        self.assertIn(1, parsed)
        self.assertTrue(parsed[1].relevancy)
        self.assertEqual(parsed[1].discussion_topic, "Pensiun Dini & Transisi")
        self.assertTrue(parsed[1].has_actor_statement)

    def test_markdown_fenced_json_response(self):
        raw = (
            "Berikut hasil klasifikasi:\n"
            "```json\n"
            '{"results": [{"id": 2, "relevancy": true, "confidence": 0.9, '
            '"discussion_topic": "riset smr pltn.", "has_actor_statement": false, '
            '"reasoning": "Artikel deskriptif tanpa narasumber."}]}\n'
            "```"
        )
        parsed = nps.parse_relevancy_response(raw, [2])
        self.assertIn(2, parsed)
        self.assertEqual(parsed[2].discussion_topic, "Riset SMR PLTN")
        self.assertFalse(parsed[2].has_actor_statement)

    def test_backward_compat_missing_new_fields(self):
        legacy_json = json.dumps({
            "results": [{"id": 3, "relevancy": True, "confidence": 0.88, "reasoning": "Format lama."}]
        })
        parsed = nps.parse_relevancy_response(legacy_json, [3])
        self.assertEqual(parsed[3].discussion_topic, "")
        self.assertTrue(parsed[3].has_actor_statement)

    def test_force_empty_topic_and_false_actor_when_irrelevant(self):
        pyd_json = json.dumps({
            "results": [{
                "id": 4,
                "relevancy": False,
                "confidence": 0.99,
                "discussion_topic": "Seharusnya Kosong",
                "has_actor_statement": True,
                "reasoning": "Tidak relevan.",
            }]
        })
        fb_json = (
            '```json\n[{"id": 5, "relevancy": "false", "confidence": 0.99, '
            '"discussion_topic": "Seharusnya Kosong", "has_actor_statement": true, '
            '"reasoning": "Tidak relevan."}]\n```'
        )
        r4 = nps.parse_relevancy_response(pyd_json, [4])[4]
        r5 = nps.parse_relevancy_response(fb_json, [5])[5]
        self.assertEqual(r4.discussion_topic, "")
        self.assertFalse(r4.has_actor_statement)
        self.assertEqual(r5.discussion_topic, "")
        self.assertFalse(r5.has_actor_statement)

    def test_normalize_discussion_topic_preserves_novel_topics_and_acronyms(self):
        self.assertEqual(nps.normalize_discussion_topic("  emisi   pltu & brin! "), "Emisi PLTU & BRIN!")
        self.assertEqual(nps.normalize_discussion_topic("pendanaan jetp baru - "), "Pendanaan JETP Baru")
        self.assertEqual(nps.normalize_discussion_topic("  ...  "), "")


class TestEndToEndPipelineAndCheckpointing(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="test_news_pipeline_"))

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_mixed_legacy_checkpoint_migration_resume_and_exports(self):
        cfg = nps.PipelineConfig(
            model_name="mock-gemini-v3",
            api_key="dummy-key",
            checkpoint_dir=str(self.tmp_dir / "cp"),
            output_dir=str(self.tmp_dir / "out"),
            skip_no_actor_articles=True,
            inter_batch_delay_sec=0.0,
            initial_pause_sec=0.0,
            pause_step_sec=0.0,
        )
        cp_dir = self.tmp_dir / "cp" / cfg.labeler_id
        cp_dir.mkdir(parents=True, exist_ok=True)
        rel_cp_path = cp_dir / "relevancy_checkpoint.csv"

        # Seed LEGACY 5-column checkpoint for row_id=0 (no discussion_topic/has_actor_statement)
        pd.DataFrame([{
            "row_id": 0,
            "relevancy": True,
            "confidence": 0.92,
            "reasoning": "Legacy checkpoint row",
            "filtered_by": "STAGE_2_GEMINI",
        }]).to_csv(rel_cp_path, index=False)

        df_test = pd.DataFrame([
            {
                "title": "PLTU Suralaya Diperdebatkan",
                "content": 'Budi Santoso berkata, "PLTU Suralaya harus segera dipensiunkan demi udara bersih."',
                "source": "kompas",
                "url": "https://ex.com/0",
                "keyword": "PLTU",
                "target": "PLTU",
                "date": "2026-01-10",
            },
            {
                "title": "Data Kapasitas PLTU Nasional 2026",
                "content": "Total kapasitas PLTU di Indonesia mencapai 45 GW pada awal 2026 berdasarkan laporan statistik tahunan.",
                "source": "detik",
                "url": "https://ex.com/1",
                "keyword": "PLTU",
                "target": "PLTU",
                "date": "2026-01-11",
            },
            {
                "title": "PLN Olah FABA Jadi Paving Block",
                "content": "Limbah FABA PLTU dimanfaatkan menjadi paving block dan batako untuk material bangunan bedah rumah.",
                "source": "cnnindonesia",
                "url": "https://ex.com/2",
                "keyword": "PLTU",
                "target": "PLTU",
                "date": "2026-01-12",
            },
            {
                "title": "BRIN Kaji PLTN Thorium",
                "content": 'Kepala BRIN Laksana Tri Handoko menyatakan, "Riset PLTN berbasis thorium di Indonesia terus kami dorong."',
                "source": "kompas",
                "url": "https://ex.com/3",
                "keyword": "thorium",
                "target": "PLTN",
                "date": "2026-01-13",
            },
        ])

        stage2_seen_ids = []

        class MockClient:
            def generate(self, sys_inst, user_prompt, schema):
                if schema is nps.RelevancyBatchResponse:
                    ids = [int(x) for x in re.findall(r"--- DOKUMEN ID: (\d+) ---", user_prompt)]
                    res = []
                    for rid in ids:
                        if rid == 1:
                            res.append({
                                "id": 1, "relevancy": True, "confidence": 0.9,
                                "discussion_topic": "Operasional & Pasokan",
                                "has_actor_statement": False,
                                "reasoning": "Data statistik tanpa narasumber.",
                            })
                        elif rid == 3:
                            res.append({
                                "id": 3, "relevancy": True, "confidence": 0.95,
                                "discussion_topic": "Riset & Teknologi",
                                "has_actor_statement": True,
                                "reasoning": "Riset PLTN Indonesia.",
                            })
                        elif rid == 4:
                            res.append({
                                "id": 4, "relevancy": True, "confidence": 0.91,
                                "discussion_topic": "Kebijakan & Regulasi",
                                "has_actor_statement": False,
                                "reasoning": "Regulasi baru.",
                            })
                    return json.dumps({"results": res})
                ids = [int(x) for x in re.findall(r"--- DOKUMEN ID: (\d+) ---", user_prompt)]
                stage2_seen_ids.extend(ids)
                res = []
                for rid in ids:
                    if rid == 0:
                        res.append({
                            "id": 0,
                            "actors": [{
                                "actor_name": "Budi Santoso",
                                "role_or_affiliation": "Aktivis",
                                "target_topic": "PLTU",
                                "speech_act_type": "DIRECT_QUOTE",
                                "verbatim_evidence": "PLTU Suralaya harus segera dipensiunkan demi udara bersih.",
                                "stance": "OPPOSE",
                                "rationale": "Mendesak pensiun.",
                            }],
                        })
                    elif rid == 3:
                        res.append({
                            "id": 3,
                            "actors": [{
                                "actor_name": "Laksana Tri Handoko",
                                "role_or_affiliation": "Kepala BRIN",
                                "target_topic": "PLTN",
                                "speech_act_type": "DIRECT_QUOTE",
                                "verbatim_evidence": "Riset PLTN berbasis thorium di Indonesia terus kami dorong.",
                                "stance": "SUPPORT",
                                "rationale": "Mendukung riset.",
                            }],
                        })
                return json.dumps({"results": res})

        runner = nps.NewsPipelineRunner(cfg, client=MockClient(), sleep_fn=lambda _: None)
        df_master, paths = runner.run(df_test, export=True)

        # Verify migrated checkpoint CSV can be reloaded cleanly with all 7 V3 columns
        cp_reloaded = pd.read_csv(rel_cp_path)
        self.assertEqual(list(cp_reloaded.columns), nps.RELEVANCY_CHECKPOINT_COLUMNS)
        self.assertEqual(len(cp_reloaded), 4)

        # SECOND RESUME: add one new row and re-run to guarantee no ParserError or duplicates
        df_extra = pd.concat([
            df_test,
            pd.DataFrame([{
                "title": "Regulasi Baru PLTU Indonesia",
                "content": "Pemerintah menerbitkan regulasi baru terkait pembangkit listrik tenaga uap di Indonesia.",
                "source": "kompas",
                "url": "https://ex.com/4",
                "keyword": "PLTU",
                "target": "PLTU",
                "date": "2026-01-14",
            }]),
        ], ignore_index=True)
        stage2_seen_ids.clear()
        df_master2, paths2 = runner.run(df_extra, export=True)
        cp_reloaded2 = pd.read_csv(rel_cp_path)
        self.assertEqual(len(cp_reloaded2), 5)
        self.assertEqual(cp_reloaded2["row_id"].nunique(), 5)
        self.assertEqual(len(df_master2), 5)
        # On resume, row_id=0 and 3 already in actor checkpoint, row_id=4 has_actor_statement=False -> skipped
        self.assertEqual(stage2_seen_ids, [])

        # Verify skip_no_actor_articles skipped row_id=1 on initial run
        rel_map_master = df_master.set_index("row_id")
        self.assertEqual(str(rel_map_master.loc[1, "actor_name"]).strip() if pd.notna(rel_map_master.loc[1, "actor_name"]) else "", "")
        self.assertFalse(bool(rel_map_master.loc[1, "has_actor_statement"]))
        self.assertEqual(str(rel_map_master.loc[0, "actor_name"]), "Budi Santoso")
        self.assertEqual(str(rel_map_master.loc[3, "actor_name"]), "Laksana Tri Handoko")

        # Verify ref_labeler.csv aligns with backend/schema.sql CHECK constraints
        ref_df = pd.read_csv(paths2["ref_labeler_csv"])
        self.assertEqual(ref_df.loc[0, "labeler_type"], "model")
        self.assertEqual(ref_df.loc[0, "task"], "multi")
        self.assertIn("provider", ref_df.columns)

        # Verify SQLite v_analysis_detail includes new V3 columns
        conn = sqlite3.connect(paths2["sqlite_db"])
        try:
            v_df = pd.read_sql("SELECT * FROM v_analysis_detail", conn)
        finally:
            conn.close()
        self.assertIn("discussion_topic", v_df.columns)
        self.assertIn("has_actor_statement", v_df.columns)
        self.assertEqual(len(v_df), 5)

        # Verify compatibility with nlp/load_news_results.py required columns
        m_df = pd.read_csv(paths2["master_csv"], dtype=str, keep_default_na=False)
        required = {
            "article_id", "url", "is_relevant_pred", "statement_id",
            "actor_name", "role_or_affiliation", "verbatim_evidence", "stance",
        }
        self.assertEqual(required - set(m_df.columns), set())


class TestMultiKeyRetryAndFatalErrors(unittest.TestCase):
    def test_rotation_dead_key_and_fatal_errors(self):
        class FakeKeyClient:
            def __init__(self, seq):
                self.seq = list(seq)

            def generate(self, s, u, sc):
                item = self.seq.pop(0)
                if isinstance(item, Exception):
                    raise item
                return item

        fake_now = [100.0]
        cfg = nps.PipelineConfig(model_name="m", initial_pause_sec=10.0, pause_step_sec=10.0, max_pause_sec=60.0)
        mk = nps.MultiKeyGenAIClient(
            cfg,
            clients=[
                FakeKeyClient([RuntimeError("429 RESOURCE_EXHAUSTED"), RuntimeError("401 API_KEY_INVALID")]),
                FakeKeyClient(['{"ok": 1}', '{"ok": 2}', RuntimeError("403 PERMISSION_DENIED")]),
            ],
            clock_fn=lambda: fake_now[0],
            sleep_fn=lambda sec: fake_now.__setitem__(0, fake_now[0] + sec),
        )

        # Key 0 hits 429 -> KeyScopedError
        with self.assertRaises(nps.KeyScopedError):
            mk.generate("s", "u", None)

        # Rotates to Key 1 -> succeeds
        self.assertEqual(mk.generate("s", "u", None), '{"ok": 1}')

        # Advance past Key 0 cooldown -> Key 0 hits 401 -> marked dead
        fake_now[0] += 20.0
        with self.assertRaises(nps.KeyScopedError):
            mk.generate("s", "u", None)
        self.assertEqual(mk.active_count, 1)

        # Key 1 still serves requests
        self.assertEqual(mk.generate("s", "u", None), '{"ok": 2}')

        # Key 1 hits 403 -> all keys dead -> FatalPipelineError
        with self.assertRaises(nps.FatalPipelineError):
            mk.generate("s", "u", None)

        # Model 404 -> immediate FatalPipelineError
        mk404 = nps.MultiKeyGenAIClient(
            cfg,
            clients=[FakeKeyClient([RuntimeError("404 NOT_FOUND models/bad is not found")])],
            sleep_fn=lambda _: None,
        )
        with self.assertRaises(nps.FatalPipelineError):
            mk404.generate("s", "u", None)


class TestNotebookSync(unittest.TestCase):
    def test_webready_notebook_imports_service_and_v3_params(self):
        nb_path = ROOT_DIR / "Relevancy_Pipeline_NLP_News_Comment_Full_WebReady.ipynb"
        self.assertTrue(nb_path.exists())
        with nb_path.open(encoding="utf-8") as f:
            nb = json.load(f)
        self.assertIn("cells", nb)
        all_code = "\n".join(
            "".join(c.get("source", []))
            for c in nb["cells"]
            if c.get("cell_type") == "code"
        )
        self.assertIn("import news_pipeline_service", all_code)
        self.assertIn("skip_no_actor_articles", all_code)
        self.assertIn("max_actor_content_chars", all_code)
        self.assertIn("discussion_topic", all_code)


class TestTopicConsolidation(unittest.TestCase):
    def test_deterministic_merges_near_duplicates_and_preserves_novel_topics(self):
        topics = [
            "Polusi Udara PLTU",
            "Polusi Udara PLTU",
            "Dampak Polusi Udara PLTU",
            "Kebijakan dan Regulasi",
            "Kebijakan & Regulasi",
            "Pajak Karbon Industri",
            "Riset PLTU",
            "Riset PLTN",
        ]
        mapping = nps.consolidate_discussion_topics(topics, use_llm=False)
        self.assertEqual(mapping["Polusi Udara PLTU"], "Polusi Udara PLTU")
        self.assertEqual(mapping["Dampak Polusi Udara PLTU"], "Polusi Udara PLTU")
        self.assertEqual(mapping["Kebijakan dan Regulasi"], "Kebijakan & Regulasi")
        self.assertEqual(mapping["Kebijakan & Regulasi"], "Kebijakan & Regulasi")
        self.assertEqual(mapping["Pajak Karbon Industri"], "Pajak Karbon Industri")
        # Must NOT merge distinct PLTU vs PLTN topics via fuzzy string ratio
        self.assertNotEqual(mapping["Riset PLTU"], mapping["Riset PLTN"])

    def test_optional_llm_consolidation_merges_synonyms_and_falls_back(self):
        topics = ["Pencemaran Udara Batubara", "Lingkungan & Kesehatan", "Pajak Karbon Industri"]

        class MockTopicClient:
            def generate(self, sys_inst, user_prompt, schema):
                return json.dumps({
                    "mappings": [
                        {"raw_topic": "Pencemaran Udara Batubara", "canonical_topic": "Lingkungan & Kesehatan"},
                        {"raw_topic": "Pajak Karbon Industri", "canonical_topic": "Pajak Karbon Industri"},
                    ]
                })

        merged = nps.consolidate_discussion_topics(topics, client=MockTopicClient(), use_llm=True)
        self.assertEqual(merged["Pencemaran Udara Batubara"], "Lingkungan & Kesehatan")
        self.assertEqual(merged["Pajak Karbon Industri"], "Pajak Karbon Industri")

        class BadJsonClient:
            def generate(self, sys_inst, user_prompt, schema):
                return "bukan json valid sama sekali"

        fallback = nps.consolidate_discussion_topics(topics, client=BadJsonClient(), use_llm=True)
        self.assertEqual(fallback["Pencemaran Udara Batubara"], "Pencemaran Udara Batubara")
        self.assertEqual(fallback["Lingkungan & Kesehatan"], "Lingkungan & Kesehatan")


class TestActorCanonicalization(unittest.TestCase):
    def test_strips_indonesian_titles_and_roles(self):
        self.assertEqual(
            nps.canonicalize_actor_name("Prof. Dr. Ir. Bahlil Lahadalia, S.E., M.Si."),
            "Bahlil Lahadalia",
        )
        self.assertEqual(nps.canonicalize_actor_name("Menteri ESDM Bahlil"), "Bahlil Lahadalia")
        self.assertEqual(nps.canonicalize_actor_name("Menko Marves Luhut Binsar Pandjaitan"), "Luhut Binsar Pandjaitan")
        self.assertEqual(nps.canonicalize_actor_name("Kepala BRIN Laksana Tri Handoko"), "Laksana Tri Handoko")
        self.assertEqual(nps.canonicalize_actor_name("Direktur Utama Darmawan Prasodjo"), "Darmawan Prasodjo")

    def test_subset_fuzzy_resolution_avoids_ambiguous_first_name_collision(self):
        actor_preds = {
            0: [
                {
                    "actor_name": "Luhut Pandjaitan", "role_or_affiliation": "", "target_topic": "PLTU",
                    "speech_act_type": "DIRECT_QUOTE", "verbatim_evidence": "Transisi harus bertahap.",
                    "start_char": 0, "end_char": 24, "stance": "neutral", "rationale": "r",
                },
                {
                    "actor_name": "Budi Santoso", "role_or_affiliation": "", "target_topic": "PLTU",
                    "speech_act_type": "DIRECT_QUOTE", "verbatim_evidence": "Kurangi emisi PLTU.",
                    "start_char": 10, "end_char": 29, "stance": "oppose", "rationale": "r",
                },
            ],
            1: [
                {
                    "actor_name": "Menko Marves Luhut Binsar Pandjaitan", "role_or_affiliation": "", "target_topic": "PLTN",
                    "speech_act_type": "DIRECT_QUOTE", "verbatim_evidence": "Nuklir perlu dikaji.",
                    "start_char": 0, "end_char": 20, "stance": "support", "rationale": "r",
                },
                {
                    "actor_name": "Budi Gunadi", "role_or_affiliation": "", "target_topic": "PLTU",
                    "speech_act_type": "DIRECT_QUOTE", "verbatim_evidence": "Polusi berdampak pada kesehatan.",
                    "start_char": 0, "end_char": 31, "stance": "oppose", "rationale": "r",
                },
                {
                    "actor_name": "Budi", "role_or_affiliation": "", "target_topic": "PLTU",
                    "speech_act_type": "DIRECT_QUOTE", "verbatim_evidence": "Perlu koordinasi lintas sektor.",
                    "start_char": 0, "end_char": 31, "stance": "neutral", "rationale": "r",
                },
            ],
            2: [
                # Duplicate (actor, target_topic) within same article -> dedup keeping better/longer grounded quote
                {
                    "actor_name": "Prof. Dr. Andi Pratama", "role_or_affiliation": "", "target_topic": "PLTN",
                    "speech_act_type": "DIRECT_QUOTE", "verbatim_evidence": "Pendek.",
                    "start_char": -1, "end_char": -1, "stance": "support", "rationale": "r1",
                },
                {
                    "actor_name": "Andi Pratama, Ph.D.", "role_or_affiliation": "", "target_topic": "PLTN",
                    "speech_act_type": "DIRECT_QUOTE", "verbatim_evidence": "Riset PLTN sangat penting untuk Indonesia.",
                    "start_char": 5, "end_char": 46, "stance": "support", "rationale": "r2",
                },
                # Same actor, DIFFERENT target_topic -> both MUST be preserved
                {
                    "actor_name": "Andi Pratama", "role_or_affiliation": "", "target_topic": "PLTU",
                    "speech_act_type": "DIRECT_QUOTE", "verbatim_evidence": "PLTU harus dikurangi secara bertahap.",
                    "start_char": 50, "end_char": 87, "stance": "oppose", "rationale": "r3",
                },
            ],
        }
        updated, _ = nps.canonicalize_actors(actor_preds)
        self.assertEqual(updated[0][0]["actor_name"], "Luhut Binsar Pandjaitan")
        self.assertEqual(updated[1][0]["actor_name"], "Luhut Binsar Pandjaitan")
        # Ambiguous "Budi" must NOT collapse into Budi Santoso or Budi Gunadi
        self.assertEqual(updated[0][1]["actor_name"], "Budi Santoso")
        self.assertEqual(updated[1][1]["actor_name"], "Budi Gunadi")
        self.assertEqual(updated[1][2]["actor_name"], "Budi")
        # Multi-target preserved & same-(actor, target) deduped keeping grounded longer quote
        self.assertEqual(len(updated[2]), 2)
        art2_by_target = {a["target_topic"]: a for a in updated[2]}
        self.assertEqual(art2_by_target["PLTN"]["actor_name"], "Andi Pratama")
        self.assertEqual(art2_by_target["PLTN"]["start_char"], 5)
        self.assertEqual(art2_by_target["PLTU"]["stance"], "oppose")

    def test_regression_no_conjunction_pair_merge(self):
        def _rec(name):
            return {
                "actor_name": name, "role_or_affiliation": "", "target_topic": "PLTU",
                "speech_act_type": "DIRECT_QUOTE", "verbatim_evidence": "q",
                "start_char": 0, "end_char": 1, "stance": "neutral", "rationale": "r",
            }
        actor_preds = {
            0: [_rec("Prabowo Subianto")],
            1: [_rec("Gibran Rakabuming Raka")],
            2: [_rec("Prabowo Subianto dan Gibran Rakabuming Raka")],
            3: [_rec("Prabowo Subianto & Gibran Rakabuming Raka")],
            4: [_rec("Prabowo Subianto / Gibran Rakabuming Raka")],
        }
        _, res = nps.canonicalize_actors(actor_preds)
        self.assertEqual(res["Prabowo Subianto"], "Prabowo Subianto")
        self.assertEqual(res["Gibran Rakabuming Raka"], "Gibran Rakabuming Raka")
        self.assertEqual(res["Prabowo Subianto dan Gibran Rakabuming Raka"], "Prabowo Subianto dan Gibran Rakabuming Raka")
        self.assertEqual(res["Prabowo Subianto & Gibran Rakabuming Raka"], "Prabowo Subianto & Gibran Rakabuming Raka")
        self.assertEqual(res["Prabowo Subianto / Gibran Rakabuming Raka"], "Prabowo Subianto / Gibran Rakabuming Raka")

    def test_regression_no_parent_child_prefix_merge_while_keeping_middle_name(self):
        def _rec(name):
            return {
                "actor_name": name, "role_or_affiliation": "", "target_topic": "PLTN",
                "speech_act_type": "DIRECT_QUOTE", "verbatim_evidence": "q",
                "start_char": 0, "end_char": 1, "stance": "neutral", "rationale": "r",
            }
        actor_preds = {
            0: [_rec("Zulkifli Hasan"), _rec("Putri Zulkifli Hasan")],
            1: [_rec("Siti Nurbaya"), _rec("Siti Nurbaya Bakar")],
            2: [_rec("Jisman P Hutajulu"), _rec("Jisman P. Hutajulu"), _rec("Jisman Hutajulu"), _rec("Jisman Parada Hutajulu")],
        }
        # Boost frequencies to mirror real checkpoint distribution
        for i in range(10, 15):
            actor_preds[i] = [_rec("Zulkifli Hasan"), _rec("Jisman P Hutajulu"), _rec("Siti Nurbaya Bakar")]
        _, res = nps.canonicalize_actors(actor_preds)
        self.assertEqual(res["Zulkifli Hasan"], "Zulkifli Hasan")
        self.assertEqual(res["Putri Zulkifli Hasan"], "Putri Zulkifli Hasan")
        self.assertEqual(res["Siti Nurbaya"], "Siti Nurbaya Bakar")
        self.assertEqual(res["Siti Nurbaya Bakar"], "Siti Nurbaya Bakar")
        self.assertEqual(res["Jisman Hutajulu"], "Jisman P Hutajulu")
        self.assertEqual(res["Jisman P. Hutajulu"], "Jisman P Hutajulu")
        self.assertEqual(res["Jisman Parada Hutajulu"], "Jisman P Hutajulu")

    def test_regression_no_fuzzy_same_last_or_single_token_merge(self):
        def _rec(name):
            return {
                "actor_name": name, "role_or_affiliation": "", "target_topic": "PLTU",
                "speech_act_type": "DIRECT_QUOTE", "verbatim_evidence": "q",
                "start_char": 0, "end_char": 1, "stance": "neutral", "rationale": "r",
            }
        actor_preds = {
            0: [_rec("Anita Puspita Sari"), _rec("Dana Puspita Sari"), _rec("Dana")],
            1: [_rec("Suparman"), _rec("Rudy Suparman")],
            2: [_rec("Suyono"), _rec("Hadi Suyono")],
        }
        _, res = nps.canonicalize_actors(actor_preds)
        self.assertEqual(res["Anita Puspita Sari"], "Anita Puspita Sari")
        self.assertEqual(res["Dana Puspita Sari"], "Dana Puspita Sari")
        self.assertEqual(res["Dana"], "Dana")
        self.assertEqual(res["Suparman"], "Suparman")
        self.assertEqual(res["Rudy Suparman"], "Rudy Suparman")
        self.assertEqual(res["Suyono"], "Suyono")
        self.assertEqual(res["Hadi Suyono"], "Hadi Suyono")

    def test_regression_preserves_acronyms_and_initials(self):
        self.assertEqual(nps.canonicalize_actor_name("WALHI"), "WALHI")
        self.assertEqual(nps.canonicalize_actor_name("walhi"), "WALHI")
        self.assertEqual(nps.canonicalize_actor_name("Retno LP Marsudi"), "Retno LP Marsudi")
        self.assertEqual(nps.canonicalize_actor_name("Bambang PS Brodjonegoro"), "Bambang PS Brodjonegoro")
        self.assertEqual(nps.canonicalize_actor_name("RETNO LP MARSUDI"), "Retno LP Marsudi")
        self.assertEqual(nps.canonicalize_actor_name("Prabowo Subianto dan Gibran Rakabuming Raka"), "Prabowo Subianto dan Gibran Rakabuming Raka")

    def test_regression_strict_fuzzy_blocks_distinct_people_and_allows_single_typo(self):
        def _rec(name):
            return {
                "actor_name": name, "role_or_affiliation": "", "target_topic": "PLTU",
                "speech_act_type": "DIRECT_QUOTE", "verbatim_evidence": "q",
                "start_char": 0, "end_char": 1, "stance": "neutral", "rationale": "r",
            }
        actor_preds = {
            0: [_rec("Febri Diansyah"), _rec("Febrie Adriansyah")],
            1: [_rec("Supriyanto"), _rec("Suryanto")],
            2: [_rec("Agus Hermawan"), _rec("Agus Himawan")],
            3: [_rec("Darmawan Prasodjo"), _rec("Darmawan Prasojo")],
            4: [_rec("Bob S Effendi"), _rec("Bob S Efendi")],
        }
        _, res = nps.canonicalize_actors(actor_preds)
        self.assertEqual(res["Febri Diansyah"], "Febri Diansyah")
        self.assertEqual(res["Febrie Adriansyah"], "Febrie Adriansyah")
        self.assertEqual(res["Supriyanto"], "Supriyanto")
        self.assertEqual(res["Suryanto"], "Suryanto")
        self.assertEqual(res["Agus Hermawan"], "Agus Hermawan")
        self.assertEqual(res["Agus Himawan"], "Agus Himawan")
        self.assertEqual(res["Darmawan Prasojo"], "Darmawan Prasodjo")
        self.assertEqual(res["Bob S Efendi"], "Bob S Effendi")


class TestMultiTargetTSEAndEndToEndV4(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="test_v4_pipeline_"))

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_actor_prompt_decoupled_and_end_to_end_v4_multi_target(self):
        captured_prompts = []

        class MockV4Client:
            def generate(self, sys_inst, user_prompt, schema):
                if schema is nps.RelevancyBatchResponse:
                    return json.dumps({
                        "results": [
                            {
                                "id": 0, "relevancy": True, "confidence": 0.95,
                                "discussion_topic": "Polusi Udara PLTU",
                                "has_actor_statement": True, "reasoning": "Relevan.",
                            },
                            {
                                "id": 1, "relevancy": True, "confidence": 0.92,
                                "discussion_topic": "Dampak Polusi Udara PLTU",
                                "has_actor_statement": True, "reasoning": "Relevan.",
                            },
                        ]
                    })
                captured_prompts.append(user_prompt)
                return json.dumps({
                    "results": [
                        {
                            "id": 0,
                            "actors": [
                                {
                                    "actor_name": "Menteri ESDM Bahlil",
                                    "role_or_affiliation": "Menteri ESDM",
                                    "target_topic": "PLTU",
                                    "speech_act_type": "DIRECT_QUOTE",
                                    "verbatim_evidence": "PLTU tua perlu dipensiunkan bertahap.",
                                    "stance": "OPPOSE",
                                    "rationale": "Mendorong pensiun bertahap PLTU.",
                                },
                                {
                                    "actor_name": "Bahlil",
                                    "role_or_affiliation": "Menteri ESDM",
                                    "target_topic": "PLTN",
                                    "speech_act_type": "DIRECT_QUOTE",
                                    "verbatim_evidence": "PLTN bisa menjadi opsi energi bersih masa depan.",
                                    "stance": "SUPPORT",
                                    "rationale": "Mendukung kajian PLTN.",
                                },
                            ],
                        },
                        {
                            "id": 1,
                            "actors": [
                                {
                                    "actor_name": "Bahlil Lahadalia",
                                    "role_or_affiliation": "Menteri ESDM",
                                    "target_topic": "PLTN",
                                    "speech_act_type": "DIRECT_QUOTE",
                                    "verbatim_evidence": "Pemerintah membuka kajian reaktor modular kecil.",
                                    "stance": "SUPPORT",
                                    "rationale": "Mendukung kajian SMR.",
                                }
                            ],
                        },
                    ]
                })

        df_in = pd.DataFrame([
            {
                "title": "Pemerintah Bahas Pensiun PLTU dan Opsi PLTN",
                "content": 'Menteri ESDM Bahlil berkata, "PLTU tua perlu dipensiunkan bertahap. PLTN bisa menjadi opsi energi bersih masa depan."',
                "source": "kompas",
                "url": "https://ex.com/v4-0",
                "keyword": "PLTU",
                "target": "PLTU",
                "date": "2026-02-01",
            },
            {
                "title": "Kajian SMR dan Dampak Polusi PLTU",
                "content": 'Bahlil Lahadalia menyatakan, "Pemerintah membuka kajian reaktor modular kecil untuk menggantikan PLTU."',
                "source": "detik",
                "url": "https://ex.com/v4-1",
                "keyword": "PLTU",
                "target": "PLTU",
                "date": "2026-02-02",
            },
        ])
        cfg = nps.PipelineConfig(
            model_name="mock-gemini-v4",
            api_key="dummy-key",
            checkpoint_dir=str(self.tmp_dir / "cp"),
            output_dir=str(self.tmp_dir / "out"),
            consolidate_topics=True,
            canonicalize_actor_names=True,
            inter_batch_delay_sec=0.0,
        )
        runner = nps.NewsPipelineRunner(cfg, client=MockV4Client(), sleep_fn=lambda _: None)
        df_master, paths = runner.run(df_in, export=True)

        # Prompt must NOT rigidly force Target Fokus Isu:
        self.assertTrue(captured_prompts)
        self.assertNotIn("Target Fokus Isu:", captured_prompts[0])
        self.assertIn("Konteks Keyword Crawler", captured_prompts[0])

        # Topics consolidated into 1 unified label
        self.assertEqual(set(df_master["discussion_topic"].unique()), {"Polusi Udara PLTU"})

        # All actor mentions unified to canonical "Bahlil Lahadalia", multi-target PLTU+PLTN preserved
        self.assertEqual(set(df_master["actor_name"].unique()), {"Bahlil Lahadalia"})
        art0 = df_master[df_master["row_id"] == 0]
        self.assertEqual(len(art0), 2)
        self.assertEqual(set(zip(art0["target_topic"], art0["stance"])), {("PLTU", "oppose"), ("PLTN", "support")})

        # SQLite v_analysis_detail reflects unified actor & multi-target
        conn = sqlite3.connect(paths["sqlite_db"])
        try:
            v_df = pd.read_sql("SELECT * FROM v_analysis_detail", conn)
        finally:
            conn.close()
        self.assertEqual(len(v_df), 3)
        self.assertEqual(set(v_df["actor_name"].unique()), {"Bahlil Lahadalia"})

        # Compatible with nlp/load_news_results.py
        m_df = pd.read_csv(paths["master_csv"], dtype=str, keep_default_na=False)
        required = {
            "article_id", "url", "is_relevant_pred", "statement_id",
            "actor_name", "role_or_affiliation", "verbatim_evidence", "stance",
        }
        self.assertEqual(required - set(m_df.columns), set())


class TestBatchJsonlAndNotebookV4(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="test_batch_jsonl_"))

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_export_gemini_batch_jsonl_relevancy_and_actors(self):
        cfg = nps.PipelineConfig(
            model_name="gemini-3.1-flash-lite",
            relevancy_batch_size=2,
            actor_batch_size=1,
            use_local_prefilter=True,
            skip_no_actor_articles=True,
        )
        df_rel_in = pd.DataFrame([
            {"row_id": 0, "title": "Pensiun Dini PLTU", "content": "Pemerintah bahas pensiun dini PLTU Suralaya."},
            {"row_id": 1, "title": "FABA Paving Block", "content": "Limbah FABA diolah menjadi paving block material bangunan CSR."},
            {"row_id": 2, "title": "Riset PLTN BRIN", "content": "BRIN kembangkan riset PLTN thorium di Indonesia."},
        ])
        rel_out = self.tmp_dir / "rel_batch.jsonl"
        rel_summary = nps.export_gemini_batch_jsonl(df_rel_in, "relevancy", rel_out, cfg)
        self.assertEqual(rel_summary["total_articles"], 2)
        self.assertEqual(rel_summary["skipped_local"], 1)
        self.assertEqual(rel_summary["total_requests"], 1)
        rel_lines = rel_out.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(rel_lines), 1)
        rel_obj = json.loads(rel_lines[0])
        self.assertIn("request", rel_obj)
        self.assertIn("system_instruction", rel_obj["request"])
        self.assertIn("contents", rel_obj["request"])

        df_act_in = pd.DataFrame([
            {"row_id": 0, "title": "PLTU", "content": "Bahlil berkata PLTU dikurangi.", "target": "PLTU", "pred_relevancy": True, "has_actor_statement": True},
            {"row_id": 1, "title": "Data PLTU", "content": "Statistik kapasitas PLTU 45 GW.", "target": "PLTU", "pred_relevancy": True, "has_actor_statement": False},
            {"row_id": 2, "title": "Noise", "content": "Paving block.", "target": "UMUM", "pred_relevancy": False, "has_actor_statement": False},
        ])
        act_out = self.tmp_dir / "act_batch.jsonl"
        act_summary = nps.export_gemini_batch_jsonl(df_act_in, "actors", act_out, cfg)
        self.assertEqual(act_summary["total_articles"], 1)
        self.assertEqual(act_summary["skipped_local"], 1)
        self.assertEqual(act_summary["total_requests"], 1)
        act_obj = json.loads(act_out.read_text(encoding="utf-8").strip())
        self.assertIn("Konteks Keyword Crawler", act_obj["request"]["contents"][0]["parts"][0]["text"])

    def test_webready_notebook_has_v4_config_flags(self):
        nb_path = ROOT_DIR / "Relevancy_Pipeline_NLP_News_Comment_Full_WebReady.ipynb"
        nb = json.loads(nb_path.read_text(encoding="utf-8"))
        all_code = "\n".join(
            "".join(c.get("source", []))
            for c in nb["cells"]
            if c.get("cell_type") == "code"
        )
        self.assertIn("consolidate_topics", all_code)
        self.assertIn("canonicalize_actor_names", all_code)
        self.assertIn("use_context_caching", all_code)
        self.assertIn("apply_topic_consolidation", all_code)
        self.assertIn("canonicalize_actors", all_code)


class TestV4Round2Fixes(unittest.TestCase):
    def test_extract_condensed_context_preserves_opinion_tail_byline(self):
        title = "Nuklir Sebagai Energi Masa Depan"
        body = (
            "Pembahasan kebutuhan listrik nasional dan transisi menuju PLTN terus berkembang di Indonesia. " * 60
            + "Jangan biarkan phobia menggagalkan masa depan energi Indonesia. "
            + "Roy Waluyo. Kandidat Doktor Teknik Mesin Universitas Gadjah Mada. "
            + 'Tonton juga video "Monster Nuklir" di sini: [Gambas:Video 20detik]'
        )
        self.assertGreater(len(body), 5000)
        condensed = nps.extract_condensed_context(title, body, max_words=300)
        self.assertLessEqual(len(condensed.split()), 300)
        self.assertIn("Roy Waluyo", condensed)
        self.assertIn("Universitas Gadjah Mada", condensed)
        self.assertNotIn("Gambas:Video", condensed)

    def test_faba_public_facilities_beton_umkm_csr_rejected_without_policy_cue(self):
        self.assertFalse(
            nps.passes_local_domain_filter(
                "Berbagai Fasilitas Umum di Jayapura Dibangun dari Abu PLTU Batu Bara",
                "Limbah abu PLTU dimanfaatkan untuk membangun fasilitas umum dan jalan lingkungan warga.",
            )
        )
        self.assertFalse(
            nps.passes_local_domain_filter(
                "Limbah Batu Bara FABA Bisa Jadi Beton Mutu Tinggi",
                "Hasil uji menunjukkan FABA dapat diolah menjadi beton dan semen untuk infrastruktur.",
            )
        )
        self.assertFalse(
            nps.passes_local_domain_filter(
                "Program CSR FABA Dorong UMKM Pesisir",
                "Kegiatan pemberdayaan UMKM mengolah FABA dari PLTU tanpa membahas kebijakan energi.",
            )
        )
        # Substantive policy cue MUST still pass
        self.assertTrue(
            nps.passes_local_domain_filter(
                "Aktivis Tolak Emisi PLTU Meski Abu PLTU Jadi Beton",
                "WALHI mendesak pensiun dini PLTU karena polusi udara dan emisi tinggi meski abu PLTU dijadikan beton.",
            )
        )

    def test_topic_consolidation_retries_and_logs_warning_on_failure(self):
        topics = ["Pencemaran Udara Batubara", "Lingkungan & Kesehatan"]

        class FlakyClient:
            def __init__(self):
                self.calls = 0

            def generate(self, sys_inst, user_prompt, schema):
                self.calls += 1
                if self.calls == 1:
                    raise RuntimeError("transient timeout")
                return json.dumps({
                    "mappings": [
                        {"raw_topic": "Pencemaran Udara Batubara", "canonical_topic": "Lingkungan & Kesehatan"}
                    ]
                })

        flaky = FlakyClient()
        res = nps.consolidate_discussion_topics(topics, client=flaky, use_llm=True, max_llm_retries=3)
        self.assertEqual(flaky.calls, 2)
        self.assertEqual(res["Pencemaran Udara Batubara"], "Lingkungan & Kesehatan")

        class AlwaysFailClient:
            def __init__(self):
                self.calls = 0

            def generate(self, sys_inst, user_prompt, schema):
                self.calls += 1
                raise RuntimeError("still failing")

        fail_client = AlwaysFailClient()
        with self.assertLogs("news_pipeline_service", level="WARNING") as cm:
            fb = nps.consolidate_discussion_topics(topics, client=fail_client, use_llm=True, max_llm_retries=2)
        self.assertEqual(fail_client.calls, 2)
        self.assertEqual(fb["Pencemaran Udara Batubara"], "Pencemaran Udara Batubara")
        self.assertTrue(any("fallback ke konsolidasi deterministik" in msg for msg in cm.output))

    def test_resolve_evidence_span_collapsed_whitespace_scraped_text(self):
        content = "Awal berita. Kerja sama energinuklirdifokuskan pada pengembangan teknologi rendah karbon. Akhir."
        evidence = "Kerja sama energi nuklir difokuskan pada pengembangan teknologi rendah karbon."
        span = nps.resolve_evidence_span(content, evidence)
        self.assertTrue(span["is_grounded"])
        self.assertEqual(span["match_type"], "COLLAPSED_WHITESPACE")
        self.assertEqual(content[span["start_char"]:span["end_char"]], "Kerja sama energinuklirdifokuskan pada pengembangan teknologi rendah karbon.")

    def test_strips_ing_academic_prefix(self):
        self.assertEqual(nps.canonicalize_actor_name("Prof. Ing. Wardana"), "Wardana")
        self.assertEqual(nps.canonicalize_actor_name("Prof Ing Wardana"), "Wardana")


if __name__ == "__main__":
    unittest.main()

