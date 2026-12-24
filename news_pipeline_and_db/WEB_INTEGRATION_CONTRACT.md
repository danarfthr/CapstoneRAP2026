# Web Integration Contract (`integration/all`)

This document describes how [news_pipeline_service.py](news_pipeline_service.py) and [Relevancy_Pipeline_NLP_News_Comment_Full_WebReady.ipynb](Relevancy_Pipeline_NLP_News_Comment_Full_WebReady.ipynb) integrate with `https://github.com/danarfthr/CapstoneRAP2026/tree/integration/all` (`backend/main.py` and `frontend/`).

## 1. Model Selection & Full Re-Prediction Semantics (`labeler`)

In `backend/main.py`, all dashboard and data-view queries are scoped by `labeler` (`ref.labeler`, defaulting to `DEFAULT_LABELER`).

`PipelineConfig.labeler_id` maps each user configuration to a unique `labeler` key:
- Default prompt + model: `<sanitized_model_name>` (e.g. `gemini-3.1-flash-lite`, `gemma-4-26b-a4b-it`)
- Custom prompt on top of base prompt: `<sanitized_model_name>__custom_<8char_sha256>`

When a user selects a different model or enters a custom prompt on the website:
1. If that `labeler_id` already exists in `ref.labeler`, `GET /api/dashboard?labeler=<labeler_id>` and `GET /api/dataset?labeler=<labeler_id>` immediately serve that model's annotations.
2. If that `labeler_id` is not yet annotated, the backend runs `NewsPipelineRunner(PipelineConfig(model_name=..., api_key=..., custom_relevancy_prompt=..., custom_actor_prompt=...))` across the full dataset, upserts the new `ref.labeler` + `gold.news_actor_stance` rows, and switches the frontend's active `labeler` query parameter.

> **Security**: `api_key` must only be held in memory for the active job and never persisted to `ref.labeler`, checkpoints, logs, or database tables.

## 2. Database & Staging CSV Alignment

The pipeline exports three staging CSVs matching `backend/main.py` views (`public.v_news_rows`, `public.v_news_stance_detail`):

| Exported File / Column | Web Backend Mapping (`backend/main.py`) |
| --- | --- |
| `ref_labeler.csv` (`labeler`, `labeler_type`, `provider`, `task`) | `ref.labeler` (`name`, `labeler_type='model'`, `provider='Google AI Studio (google-genai SDK)'`, `task='multi'`) — sesuai `CHECK` constraint `backend/schema.sql` |
| `bronze_news_articles.csv` (`source`, `url`, `title`, `item_date`, `keyword`, `target_code`, `discussion_topic`, `has_actor_statement`) | `bronze.news_article` (`source_id`, `url`, `title`, `published_at`, `keyword`, `target_code`, plus optional flexible `discussion_topic` & `has_actor_statement` metadata) |
| `gold_news_actor_stances.csv` (`labeler`, `actor_name`, `role_or_affiliation`, `stance`, `verbatim_evidence`, `item_date`) | `gold.news_actor_stance` / `v_news_rows` (`labeler`, `actor_name`, `actor_role`, `stance` in `support`/`neutral`/`oppose`, `evidence`, `item_date`) |

### SQL Migration Snippet (`CapstoneRAP2026/integration/all`)

Untuk menyimpan metadata fleksibel V3 ke Postgres tanpa merusak loader yang sudah ada:

```sql
ALTER TABLE silver.news_relevance
  ADD COLUMN IF NOT EXISTS discussion_topic text,
  ADD COLUMN IF NOT EXISTS has_actor_statement boolean;
```

## 3. Relevancy Scope, Flexible Topic Classification, V4 Phase 1 & Token Optimization

- **Tightened Relevancy Rubric (PLTU/PLTN Sentiment Scope)**: Excludes FABA derivative/construction/CSR articles (*material bangunan*, paving block, batako, bedah rumah), pure foreign news without Indonesia policy links, generic school explainers, passive crime/smuggling mentions, and non-PLTU/PLTN energy/green-banking news.
- **Flexible `discussion_topic` + TopicGPT-Style Consolidation (API-Only)**: Stage 1B generates a concise 2–4 word Title Case Indonesian topic derived from each incoming article (empty `""` when `relevancy = false`). `consolidate_discussion_topics()` / `apply_topic_consolidation()` deterministically merges near-duplicate variants (with an optional API-only LLM consolidation pass via `use_llm_topic_consolidation = True`) so dashboard charts like `Top Discussion Topics & Sentiment` stay clean without locking out novel user topics or adding local ML dependencies.
- **Actor Canonicalization (`canonicalize_actors`)**: Strips Indonesian academic titles, honorifics, and role prefixes/suffixes (e.g., `Prof.`, `Dr.`, `Ir.`, `Menteri ESDM`, `Direktur Utama`, `Kepala BRIN`), applies an extensible alias table (`DEFAULT_ACTOR_ALIASES` + `actor_alias_overrides`), and runs unambiguous subset/fuzzy resolution before exporting `gold_news_actor_stances.csv` and SQLite/Postgres to prevent duplicate actors in `Top Actor in News` and `gold.actor`.
- **TSE-Style Multi-Target Stance (Decoupled from Crawler Keyword)**: Stage 2 evaluates each actor's stance against the actual `target_topic` (`PLTU`, `PLTN`, or `UMUM`) discussed in their quote rather than forcing the document-level crawler keyword, and consolidates per unique `(actor_name, target_topic)` pair within each article.
- **Token & API Efficiency (Zero Local ML Dependencies / Vercel-Friendly)**:
  - Pure Python + API/BYOK multi-provider compatible (no PyTorch, SetFit, or sentence-transformers).
  - Two-tier co-occurrence Stage 1A local pre-filter + boilerplate stripping (`clean_article_boilerplate`).
  - `has_actor_statement` boolean from Stage 1B lets Stage 2 skip purely descriptive/no-source articles (`skip_no_actor_articles = True`).
  - Sentence/paragraph-boundary verbatim pruning (`prune_long_article_paragraphs`, `max_actor_content_chars = 6000`) for long articles while grounding offsets against original `content`.
  - Larger default batching (`relevancy_batch_size = 10`, `actor_batch_size = 4`).
  - Optional Gemini Context Caching (`use_context_caching = True`, `context_cache_ttl = "3600s"`) with automatic silent fallback if unsupported, plus `export_gemini_batch_jsonl()` for offline 20K+ Gemini Batch API runs.

## 4. Proposed Backend & Frontend Extension Points

- **Backend (`backend/main.py`)**:
  - Add `POST /api/pipeline/run` accepting `{model_name, api_key, custom_relevancy_prompt, custom_actor_prompt}` -> starts background job calling `NewsPipelineRunner` and returns `{job_id, labeler_id}`.
  - Add `GET /api/pipeline/status/{job_id}` returning `{status, stage, completed, total, labeler_id}`.
  - Pass `labeler` through `frontend/src/lib/backend.js` (`FILTER_KEYS = ["types", "platforms", "range", "from", "to", "labeler"]`).
- **Frontend (`frontend/src/components/popup/AnalysisFilterModal.js`)**:
  - Add optional Model selector (populated from `GET /api/labelers` + custom model input), API key input (password field, sent only on run trigger), and optional Custom Prompt textarea layered on top of base prompts.

