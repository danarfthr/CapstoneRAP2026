/**
 * ModelInfo — Kotak kecil di atas konten yang menunjukkan model LLM yang dipakai,
 * sesuai pilihan di pop-up (default gemma-4-26b-a4b-it untuk YouTube &
 * gemini-3.1-flash-lite untuk News, atau model lain seperti Claude
 * Sonnet 5.5 / GPT-6.2 Sol dengan API key sendiri).
 * Dipakai di Dashboard dan Data View.
 *
 * Pilihan dibaca dari sessionStorage lewat loadModelConfig() di
 * components/popup/modelConfig.js. Hanya provider & model yang dibaca —
 * API key tidak pernah ditampilkan.
 */
"use client";

import { useSyncExternalStore } from "react";
import {
  DEFAULT_MODEL_ID,
  DEFAULT_PROVIDER,
  loadModelConfig,
  modelDisplayName,
} from "@/components/popup/modelConfig";
import DefaultModelLines from "@/components/popup/DefaultModelLines";
import styles from "./dashboard.module.css";

// sessionStorage tidak ada di server → server merender default dulu,
// lalu client menyesuaikan setelah hydration (tanpa mismatch).
// Snapshot berupa string "provider|model" supaya nilainya stabil antar render.
const subscribe = () => () => {};
const getSnapshot = () => {
  const { provider, model } = loadModelConfig();
  return `${provider}|${model}`;
};
const getServerSnapshot = () => `${DEFAULT_PROVIDER}|${DEFAULT_MODEL_ID}`;

export default function ModelInfo() {
  const [provider, model] = useSyncExternalStore(subscribe, getSnapshot, getServerSnapshot).split("|");
  const isDefault = provider === DEFAULT_PROVIDER;
  const modelName = modelDisplayName({ provider, model });

  return (
    <div className={styles.modelInfo} role="status" aria-label={`Model in use: ${modelName}`}>
      <span className={styles.modelInfoIcon} aria-hidden="true">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none">
          <path
            d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z"
            stroke="currentColor"
            strokeWidth="1.75"
            strokeLinejoin="round"
          />
        </svg>
      </span>
      <span className={styles.modelInfoLabel}>Model in use</span>
      <span className={styles.modelInfoName}>
        {isDefault ? <DefaultModelLines /> : modelName}
      </span>
      {/* Gaya badge sama untuk semua model; hanya teksnya yang berbeda */}
      <span className={styles.modelInfoBadge}>{isDefault ? "Default" : "Own API key"}</span>
    </div>
  );
}
