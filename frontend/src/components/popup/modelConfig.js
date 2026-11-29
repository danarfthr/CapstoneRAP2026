/**
 * modelConfig.js — Pilihan model LLM untuk analisis sentimen.
 *
 * Default-nya model bawaan server (Gemma), tanpa API key. Lewat "advanced
 * settings" di pop-up, user bisa memakai provider lain dengan API key sendiri.
 *
 * API key TIDAK ditulis ke URL. Pilihan disimpan di sessionStorage, jadi hanya
 * hidup selama tab browser terbuka, dan dikirim ke onApply sebagai argumen kedua.
 */

/** Model bawaan. TODO: isi `version` setelah versi Gemma dipastikan. */
export const DEFAULT_MODEL = {
  name: "Gemma",
  version: "",
};

export const DEFAULT_PROVIDER = "default";

/** Pilihan provider di advanced settings. */
export const LLM_PROVIDERS = [
  {
    value: DEFAULT_PROVIDER,
    name: DEFAULT_MODEL.name,
    label: "Default (built-in model, no API key needed)",
  },
  {
    value: "mistral",
    name: "Mistral",
    label: "Mistral (console.mistral.ai API token)",
    placeholder: "Paste your Mistral API key",
  },
  {
    value: "openai",
    name: "OpenAI",
    label: "OpenAI (platform.openai.com API token)",
    placeholder: "sk-...",
  },
  {
    value: "anthropic",
    name: "Anthropic",
    label: "Anthropic (console.anthropic.com API token)",
    placeholder: "sk-ant-...",
  },
  {
    value: "google",
    name: "Google",
    label: "Google (aistudio.google.com API token)",
    placeholder: "AIza...",
  },
];

export const DEFAULT_MODEL_CONFIG = {
  provider: DEFAULT_PROVIDER,
  apiKey: "",
};

const STORAGE_KEY = "sentimentlens.modelConfig";

/** Nama model default untuk ditampilkan, mis. "Gemma" atau "Gemma 3". */
export function defaultModelLabel() {
  return [DEFAULT_MODEL.name, DEFAULT_MODEL.version].filter(Boolean).join(" ");
}

export function findProvider(value) {
  return LLM_PROVIDERS.find((provider) => provider.value === value) || LLM_PROVIDERS[0];
}

/** Konfigurasi valid jika memakai default, atau provider lain + API key terisi. */
export function isModelConfigValid(config) {
  return config.provider === DEFAULT_PROVIDER || config.apiKey.trim() !== "";
}

/** Baca pilihan terakhir di sesi ini (fallback ke default). */
export function loadModelConfig() {
  if (typeof window === "undefined") return DEFAULT_MODEL_CONFIG;
  try {
    const saved = JSON.parse(window.sessionStorage.getItem(STORAGE_KEY));
    if (saved && LLM_PROVIDERS.some((provider) => provider.value === saved.provider)) {
      return { provider: saved.provider, apiKey: saved.apiKey || "" };
    }
  } catch {
    // sessionStorage tidak tersedia / isi rusak → pakai default
  }
  return DEFAULT_MODEL_CONFIG;
}

/** Simpan pilihan untuk sesi ini. Kembali ke default = hapus key yang tersimpan. */
export function saveModelConfig(config) {
  const clean =
    config.provider === DEFAULT_PROVIDER
      ? DEFAULT_MODEL_CONFIG
      : { provider: config.provider, apiKey: config.apiKey.trim() };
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
