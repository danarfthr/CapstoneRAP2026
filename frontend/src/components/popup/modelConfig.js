/**
 * modelConfig.js — Pilihan model LLM untuk analisis sentimen.
 *
 * Default-nya model bawaan server (YouTube: gemma-4-26b-a4b-it,
 * News: gemini-3.1-flash-lite), tanpa API key. Lewat "advanced
 * settings" di pop-up, user bisa memilih provider lain + model + API key sendiri.
 *
 * Model yang SUDAH pernah dipakai untuk analisis (daftarnya dari /api/models)
 * hasilnya langsung bisa dilihat. Model yang BELUM pernah dipakai harus diproses
 * dulu (estimasi ±24 jam) → user diarahkan ke halaman /request.
 *
 * API key TIDAK ditulis ke URL. Pilihan model yang sedang dipakai disimpan di
 * sessionStorage (hanya hidup selama tab browser terbuka).
 */

/** Model bawaan — tiap platform memakai model yang berbeda. */
export const DEFAULT_MODEL = {
  name: "Default",
  perPlatform: [
    { platform: "YouTube", model: "gemma-4-26b-a4b-it" },
    { platform: "News", model: "gemini-3.1-flash-lite" },
  ],
};

export const DEFAULT_PROVIDER = "default";
export const DEFAULT_MODEL_ID = "gemma";

/** Estimasi waktu proses model baru (jam). */
export const NEW_MODEL_ESTIMATE_HOURS = 24;

/** Nama model default dalam satu teks (untuk aria-label). Tampilan 2 baris: DefaultModelLines.js */
export function defaultModelLabel() {
  return DEFAULT_MODEL.perPlatform.map(({ platform, model }) => `${platform}: ${model}`).join(", ");
}

/**
 * Provider & model yang bisa dipilih di advanced settings.
 * `value` model = ID yang dikirim ke API provider.
 *
 * Daftar model dicek dari halaman resmi tiap provider (Des 2026). Model LLM
 * sering berganti — perbarui daftar ini kalau ada model baru / yang dihentikan.
 */
export const LLM_PROVIDERS = [
  {
    value: DEFAULT_PROVIDER,
    name: DEFAULT_MODEL.name,
    label: "Default (built-in model, no API key needed)",
    models: [{ value: DEFAULT_MODEL_ID, label: defaultModelLabel() }],
  },
  {
    value: "mistral",
    name: "Mistral",
    label: "Mistral (console.mistral.ai API token)",
    placeholder: "Paste your Mistral API key",
    models: [
      { value: "mistral-large-latest", label: "Mistral Large" },
      { value: "mistral-medium-latest", label: "Mistral Medium" },
      { value: "mistral-small-latest", label: "Mistral Small" },
      { value: "magistral-medium-latest", label: "Magistral Medium" },
    ],
  },
  {
    value: "openai",
    name: "OpenAI",
    label: "OpenAI (platform.openai.com API token)",
    placeholder: "sk-...",
    models: [
      { value: "gpt-6.2-astra", label: "GPT-6.2 Astra" },
      { value: "gpt-6.2-sol", label: "GPT-6.2 Sol" },
      { value: "gpt-6.1-terra", label: "GPT-6.1 Terra" },
      { value: "gpt-6-luna", label: "GPT-6 Luna" },
    ],
  },
  {
    value: "anthropic",
    name: "Anthropic",
    label: "Anthropic (console.anthropic.com API token)",
    placeholder: "sk-ant-...",
    models: [
      { value: "claude-opus-5-5", label: "Claude Opus 5.5" },
      { value: "claude-sonnet-5-5", label: "Claude Sonnet 5.5" },
      { value: "claude-haiku-5-5", label: "Claude Haiku 5.5" },
      { value: "claude-fable-5-2", label: "Claude Fable 5.2" },
    ],
  },
  {
    value: "google",
    name: "Google",
    label: "Google (aistudio.google.com API token)",
    placeholder: "AIza...",
    models: [
      { value: "gemini-4-carbon", label: "Gemini 4 Carbon" },
      { value: "gemini-3.8-flash", label: "Gemini 3.8 Flash" },
      { value: "gemini-3.5-flash-lite", label: "Gemini 3.5 Flash-Lite" },
      { value: "gemini-3.1-pro-preview", label: "Gemini 3.1 Pro (preview)" },
    ],
  },
  {
    value: "openrouter",
    name: "OpenRouter",
    label: "OpenRouter (openrouter.ai API key)",
    placeholder: "sk-or-...",
    models: [
      { value: "anthropic/claude-sonnet-5.5", label: "Claude Sonnet 5.5" },
      { value: "openai/gpt-6.2-sol", label: "GPT-6.2 Sol" },
      { value: "google/gemini-3.8-flash", label: "Gemini 3.8 Flash" },
      { value: "deepseek/deepseek-v4-pro", label: "DeepSeek V4 Pro" },
      { value: "qwen/qwen3.5-397b-a17b", label: "Qwen3.5 397B" },
      { value: "meta-llama/llama-4-maverick", label: "Llama 4 Maverick" },
      { value: "google/gemma-4-31b-it", label: "Gemma 4 31B" },
    ],
  },
];

export const DEFAULT_MODEL_CONFIG = {
  provider: DEFAULT_PROVIDER,
  model: DEFAULT_MODEL_ID,
  apiKey: "",
};

const STORAGE_KEY = "sentimentlens.modelConfig";

export function findProvider(value) {
  return LLM_PROVIDERS.find((provider) => provider.value === value) || LLM_PROVIDERS[0];
}

/** Model milik provider; kalau tidak dikenal → model pertama provider itu. */
export function findModel(providerValue, modelValue) {
  const { models } = findProvider(providerValue);
  return models.find((model) => model.value === modelValue) || models[0];
}

/** true kalau pasangan provider + model ada di katalog. */
export function isKnownModel(providerValue, modelValue) {
  return LLM_PROVIDERS.some(
    (provider) =>
      provider.value === providerValue &&
      provider.models.some((model) => model.value === modelValue)
  );
}

/** Nama model untuk ditampilkan, mis. "Claude Opus 5.5" atau "DeepSeek V4 Pro (OpenRouter)". */
export function modelDisplayName({ provider, model }) {
  if (provider === DEFAULT_PROVIDER) return defaultModelLabel();
  const label = findModel(provider, model).label;
  return provider === "openrouter" ? `${label} (OpenRouter)` : label;
}

/** Valid jika memakai default, atau provider lain + model dikenal + API key terisi. */
export function isModelConfigValid(config) {
  if (config.provider === DEFAULT_PROVIDER) return true;
  return isKnownModel(config.provider, config.model) && config.apiKey.trim() !== "";
}

/** Apakah provider + model ini sudah pernah dipakai untuk analisis. */
export function isAnalyzed(analyzedList, { provider, model }) {
  return analyzedList.some((entry) => entry.provider === provider && entry.model === model);
}

/** Baca pilihan terakhir di sesi ini (fallback ke default). */
export function loadModelConfig() {
  if (typeof window === "undefined") return DEFAULT_MODEL_CONFIG;
  try {
    const saved = JSON.parse(window.sessionStorage.getItem(STORAGE_KEY));
    if (saved && saved.provider !== DEFAULT_PROVIDER && isKnownModel(saved.provider, saved.model)) {
      return { provider: saved.provider, model: saved.model, apiKey: saved.apiKey || "" };
    }
  } catch {
    // sessionStorage tidak tersedia / isi rusak → pakai default
  }
  return DEFAULT_MODEL_CONFIG;
}

/** Simpan model yang sedang dipakai. Kembali ke default = hapus yang tersimpan. */
export function saveModelConfig(config) {
  const clean =
    config.provider === DEFAULT_PROVIDER
      ? DEFAULT_MODEL_CONFIG
      : { provider: config.provider, model: config.model, apiKey: config.apiKey.trim() };
  try {
    if (clean.provider === DEFAULT_PROVIDER) {
      window.sessionStorage.removeItem(STORAGE_KEY);
    } else {
      window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify(clean));
    }
  } catch {
    // Abaikan: pilihan tetap dikirim lewat onApply
  }
  return clean;
}
