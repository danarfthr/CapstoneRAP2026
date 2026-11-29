/**
 * AnalysisFilterModal — [2] POP-UP "Select Analysis Detail"
 *
 * Dibuka dari tombol "Start Analysis" di landing. User memilih:
 *   - model LLM (default Gemma; klik nama model → advanced settings untuk
 *     memilih provider lain + API key, lihat modelConfig.js)
 *   - jenis pembangkit (PLTU / PLTN)
 *   - platform (Youtube / News)
 *   - rentang tanggal (From–To) ATAU pilihan cepat (3 bulan / 6 bulan / semua)
 *
 * State filter hidup di dalam modal ini, jadi saat modal ditutup (Cancel/X/klik
 * di luar) semuanya otomatis ter-reset. "Apply Selection" memanggil
 * onApply(filter, modelConfig). Pilihan model disimpan per sesi (sessionStorage).
 *
 * Provider non-default: API key dicek dulu lewat POST /api/validate-key.
 * Kalau salah / provider tidak bisa dihubungi, muncul kotak error di panel
 * advanced settings dan pop-up tidak lanjut.
 */
"use client";

import { useEffect, useId, useRef, useState } from "react";
import {
  DEFAULT_FILTER,
  PLANT_TYPES,
  PLATFORMS,
  TIME_RANGES,
} from "@/lib/analysisFilter";
import {
  DEFAULT_PROVIDER,
  LLM_PROVIDERS,
  defaultModelLabel,
  findProvider,
  isModelConfigValid,
  loadModelConfig,
  saveModelConfig,
} from "./modelConfig";
import styles from "./popup.module.css";

export default function AnalysisFilterModal({ onApply, onClose }) {
  const [filter, setFilter] = useState(DEFAULT_FILTER);
  const [modelConfig, setModelConfig] = useState(loadModelConfig);
  const [isAdvancedOpen, setIsAdvancedOpen] = useState(false);
  const [isChecking, setIsChecking] = useState(false);
  const [keyError, setKeyError] = useState("");
  const checkRef = useRef(null);
  const hasType = filter.types.length > 0;
  const hasModel = isModelConfigValid(modelConfig);
  const canApply = hasType && hasModel && !isChecking;
  const hint = !hasType
    ? "Pilih PLTU dan/atau PLTN"
    : !hasModel
      ? `Masukkan API key ${findProvider(modelConfig.provider).name}`
      : "";

  // Ganti provider / ketik ulang key → error lama dihapus
  const changeModelConfig = (config) => {
    setModelConfig(config);
    setKeyError("");
  };

  const handleApply = async () => {
    if (modelConfig.provider === DEFAULT_PROVIDER) {
      onApply(filter, saveModelConfig(modelConfig));
      return;
    }

    const controller = new AbortController();
    checkRef.current = controller;
    setIsChecking(true);
    setKeyError("");

    let result;
    try {
      const response = await fetch("/api/validate-key", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(modelConfig),
        signal: controller.signal,
      });
      result = await response.json();
    } catch (err) {
      if (err.name === "AbortError") return; // pop-up sudah ditutup
      result = { status: "error", message: "Couldn't check the API key. Check your connection and try again." };
    }

    checkRef.current = null;
    setIsChecking(false);

    if (result.status === "valid") {
      onApply(filter, saveModelConfig(modelConfig));
    } else {
      setKeyError(result.message || "Couldn't verify the API key. Try again.");
      setIsAdvancedOpen(true);
    }
  };

  // Pop-up ditutup saat pengecekan berjalan → batalkan, jangan lanjut ke loading
  useEffect(() => () => checkRef.current?.abort(), []);

  // Tutup pop-up dengan tombol Escape
  useEffect(() => {
    const handleKeyDown = (event) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [onClose]);

  // Tambah/hapus nilai dari daftar pilihan (multi-select)
  const toggleValue = (key, value) => {
    setFilter((prev) => ({
      ...prev,
      [key]: prev[key].includes(value)
        ? prev[key].filter((item) => item !== value)
        : [...prev[key], value],
    }));
  };

  // Pilih tanggal manual → matikan quick select
  const setDate = (key, value) => {
    setFilter((prev) => ({ ...prev, [key]: value, range: "" }));
  };

  // Pilih quick select → kosongkan tanggal manual
  const setRange = (range) => {
    setFilter((prev) => ({ ...prev, range, from: "", to: "" }));
  };

  return (
    <div className={styles.overlay} onClick={onClose}>
      <div
        className={styles.container}
        role="dialog"
        aria-modal="true"
        aria-labelledby="filter-modal-title"
        onClick={(event) => event.stopPropagation()}
      >
        {/* Header */}
        <div className={styles.header}>
          <h2 id="filter-modal-title" className={styles.title}>
            Select Analysis Detail
          </h2>
          <button
            type="button"
            className={styles.closeButton}
            onClick={onClose}
            aria-label="Close modal"
          >
            <svg width="20" height="20" viewBox="0 0 20 20" fill="none" aria-hidden="true">
              <path d="M15 5L5 15M5 5l10 10" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
            </svg>
          </button>
        </div>

        {/* Model LLM — klik untuk membuka advanced settings */}
        <ModelSelector
          config={modelConfig}
          onChange={changeModelConfig}
          isOpen={isAdvancedOpen}
          onToggle={() => setIsAdvancedOpen((open) => !open)}
          error={keyError}
          disabled={isChecking}
        />

        {/* PLTU / PLTN */}
        <ChipGroup
          label="PLTU/PLTN"
          options={PLANT_TYPES}
          isActive={(value) => filter.types.includes(value)}
          onSelect={(value) => toggleValue("types", value)}
        />

        {/* Platform */}
        <ChipGroup
          label="Select Platform"
          options={PLATFORMS}
          isActive={(value) => filter.platforms.includes(value)}
          onSelect={(value) => toggleValue("platforms", value)}
        />

        {/* Rentang tanggal */}
        <div className={`${styles.section} ${styles.dateRow}`}>
          <DateField id="date-from" label="From" value={filter.from} onChange={(value) => setDate("from", value)} />
          <DateField id="date-to" label="To" value={filter.to} onChange={(value) => setDate("to", value)} />
        </div>

        {/* Quick select waktu */}
        <ChipGroup
          label="Quick Select time"
          options={TIME_RANGES}
          isActive={(value) => filter.range === value}
          onSelect={setRange}
        />

        {/* Tombol aksi — Apply aktif jika minimal PLTU/PLTN dipilih
            dan, untuk provider non-default, API key sudah diisi */}
        <div className={styles.actions}>
          {hint && <span className={styles.hint}>{hint}</span>}
          <button type="button" className={styles.cancelButton} onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className={styles.applyButton}
            onClick={handleApply}
            disabled={!canApply}
            aria-busy={isChecking}
          >
            {isChecking ? "Checking key…" : "Apply Selection"}
          </button>
        </div>
      </div>
    </div>
  );
}

/**
 * Baris "Model": menampilkan model yang dipakai. Diklik → panel advanced
 * settings terbuka untuk memilih LLM provider dan mengisi API key.
 */
function ModelSelector({ config, onChange, isOpen, onToggle, error, disabled }) {
  const [showKey, setShowKey] = useState(false);
  const panelId = useId();
  const providerId = useId();
  const keyId = useId();
  const errorId = useId();

  const isDefault = config.provider === DEFAULT_PROVIDER;
  const provider = findProvider(config.provider);
  const modelName = isDefault ? defaultModelLabel() : provider.name;

  const setProvider = (value) => {
    // Ganti provider → kosongkan key lama supaya tidak terkirim ke provider lain
    onChange({ provider: value, apiKey: "" });
    setShowKey(false);
  };

  return (
    <div className={styles.section}>
      <span className={styles.label}>Model</span>
      <button
        type="button"
        className={`${styles.modelButton} ${isOpen ? styles.modelButtonOpen : ""}`}
        aria-expanded={isOpen}
        aria-controls={panelId}
        onClick={onToggle}
      >
        <span className={styles.modelIcon} aria-hidden="true">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none">
            <path
              d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z"
              stroke="currentColor"
              strokeWidth="1.75"
              strokeLinejoin="round"
            />
          </svg>
        </span>
        <span className={styles.modelName}>{modelName}</span>
        <span className={`${styles.modelBadge} ${isDefault ? "" : styles.modelBadgeCustom}`}>
          {isDefault ? "Default" : "Own API key"}
        </span>
        <span className={styles.modelAction}>
          {isOpen ? "Hide advanced" : "Change"}
          <svg
            className={styles.modelChevron}
            width="14"
            height="14"
            viewBox="0 0 20 20"
            fill="none"
            aria-hidden="true"
          >
            <path d="M5 7.5l5 5 5-5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </span>
      </button>

      {isOpen && (
        <div id={panelId} className={styles.advancedPanel}>
          <span className={styles.advancedTitle}>Advanced settings</span>

          {error && (
            <div id={errorId} className={styles.errorBox} role="alert">
              <svg width="16" height="16" viewBox="0 0 20 20" fill="none" aria-hidden="true">
                <circle cx="10" cy="10" r="7.5" stroke="currentColor" strokeWidth="1.75" />
                <path d="M10 6.25v4.5M10 13.5v.25" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" />
              </svg>
              <span>{error}</span>
            </div>
          )}

          <label className={styles.label} htmlFor={providerId}>
            LLM Provider
          </label>
          <div className={styles.selectWrapper}>
            <select
              id={providerId}
              className={`${styles.textInput} ${styles.select}`}
              value={config.provider}
              onChange={(event) => setProvider(event.target.value)}
              disabled={disabled}
            >
              {LLM_PROVIDERS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </div>

          {!isDefault && (
            <>
              <label className={`${styles.label} ${styles.advancedFieldLabel}`} htmlFor={keyId}>
                API Key
              </label>
              <div className={styles.keyWrapper}>
                <input
                  id={keyId}
                  type={showKey ? "text" : "password"}
                  className={`${styles.textInput} ${styles.keyInput} ${error ? styles.textInputError : ""}`}
                  placeholder={provider.placeholder}
                  value={config.apiKey}
                  onChange={(event) => onChange({ ...config, apiKey: event.target.value })}
                  autoComplete="off"
                  spellCheck={false}
                  disabled={disabled}
                  aria-invalid={Boolean(error)}
                  aria-describedby={error ? errorId : undefined}
                />
                <button
                  type="button"
                  className={styles.keyToggle}
                  onClick={() => setShowKey((show) => !show)}
                  aria-label={showKey ? "Hide API key" : "Show API key"}
                >
                  {showKey ? "Hide" : "Show"}
                </button>
              </div>
            </>
          )}

          <p className={styles.advancedNote}>
            {isDefault
              ? `Uses the built-in ${defaultModelLabel()} model. Pick another provider to use your own API key.`
              : "Your key is checked once with the provider and kept only in this browser session. Please limit your token budget on the provider side — you are billed directly by the provider for any usage."}
          </p>

          {!isDefault && (
            <button
              type="button"
              className={styles.resetButton}
              onClick={() => setProvider(DEFAULT_PROVIDER)}
              disabled={disabled}
            >
              Reset to default ({defaultModelLabel()})
            </button>
          )}
        </div>
      )}
    </div>
  );
}

/** Sekelompok tombol chip dengan label di atasnya. */
function ChipGroup({ label, options, isActive, onSelect }) {
  return (
    <div className={styles.section} role="group" aria-label={label}>
      <span className={styles.label}>{label}</span>
      <div className={styles.chipGroup}>
        {options.map((option) => {
          const active = isActive(option.value);
          return (
            <button
              key={option.value}
              type="button"
              className={`${styles.chip} ${active ? styles.chipActive : ""}`}
              aria-pressed={active}
              onClick={() => onSelect(option.value)}
            >
              {option.label}
            </button>
          );
        })}
      </div>
    </div>
  );
}

/** Input tanggal dengan label. */
function DateField({ id, label, value, onChange }) {
  return (
    <div className={styles.dateField}>
      <label className={styles.label} htmlFor={id}>
        {label}
      </label>
      <input
        type="date"
        id={id}
        className={styles.dateInput}
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    </div>
  );
}
