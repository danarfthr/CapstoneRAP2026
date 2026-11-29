/**
 * ModelInfo — Kotak kecil di atas section PLTU/PLTN yang menunjukkan model LLM
 * yang dipakai, sesuai pilihan di pop-up (default Gemma, atau provider lain
 * seperti Anthropic/OpenAI/Mistral/Google dengan API key sendiri).
 *
 * Pilihan dibaca dari sessionStorage lewat loadModelConfig() di
 * components/popup/modelConfig.js. Hanya nama provider yang dibaca —
 * API key tidak pernah ditampilkan.
 */
"use client";

import { useSyncExternalStore } from "react";
import {
  DEFAULT_PROVIDER,
  defaultModelLabel,
  findProvider,
  loadModelConfig,
} from "@/components/popup/modelConfig";
import styles from "./dashboard.module.css";

// sessionStorage tidak ada di server → server merender default dulu,
// lalu client menyesuaikan setelah hydration (tanpa mismatch).
const subscribe = () => () => {};
const getProvider = () => loadModelConfig().provider;
const getServerProvider = () => DEFAULT_PROVIDER;

export default function ModelInfo() {
  const providerValue = useSyncExternalStore(subscribe, getProvider, getServerProvider);
  const isDefault = providerValue === DEFAULT_PROVIDER;
  const modelName = isDefault ? defaultModelLabel() : findProvider(providerValue).name;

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
      <span className={styles.modelInfoName}>{modelName}</span>
      {/* Gaya badge sama untuk semua model; hanya teksnya yang berbeda */}
      <span className={styles.modelInfoBadge}>{isDefault ? "Default" : "Own API key"}</span>
    </div>
  );
}
