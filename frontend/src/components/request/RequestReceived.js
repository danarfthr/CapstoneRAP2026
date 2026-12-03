/**
 * RequestReceived — halaman "/request"
 *
 * Ditampilkan setelah user memilih model yang belum pernah dipakai untuk
 * analisis. Data harus diproses dulu dengan model itu (estimasi ±24 jam),
 * jadi halaman ini mengonfirmasi permintaan + ringkasan pilihan user.
 *
 * Query string: filter dari pop-up (types, platforms, range / from–to)
 * ditambah provider & model. API key tidak pernah ada di URL.
 *
 * TODO backend: kirim permintaan ini ke pipeline (mis. POST /api/analysis-requests)
 * supaya analisis benar-benar dijalankan. Saat ini halaman hanya menampilkan konfirmasi.
 */
"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import PageShell from "@/components/layout/PageShell";
import { PLANT_TYPES, PLATFORMS, TIME_RANGES, queryToFilter } from "@/lib/analysisFilter";
import {
  NEW_MODEL_ESTIMATE_HOURS,
  findProvider,
  isKnownModel,
  modelDisplayName,
} from "@/components/popup/modelConfig";
import styles from "./request.module.css";

const labelsOf = (options, values) =>
  options.filter((option) => values.includes(option.value)).map((option) => option.label).join(", ");

function formatDate(value) {
  const date = new Date(`${value}T00:00:00`);
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
}

function periodLabel({ range, from, to }) {
  if (from || to) {
    return `${from ? formatDate(from) : "…"} – ${to ? formatDate(to) : "today"}`;
  }
  return TIME_RANGES.find((option) => option.value === range)?.label ?? "All Time";
}

export default function RequestReceived() {
  const searchParams = useSearchParams();
  const filter = queryToFilter(searchParams);
  const provider = searchParams.get("provider") || "";
  const model = searchParams.get("model") || "";

  const knownModel = isKnownModel(provider, model);
  const modelName = knownModel ? modelDisplayName({ provider, model }) : "the selected model";

  const rows = [
    {
      label: "Model",
      value: knownModel ? `${modelName} · ${findProvider(provider).name}` : "—",
    },
    { label: "Power plants", value: labelsOf(PLANT_TYPES, filter.types) },
    { label: "Platforms", value: labelsOf(PLATFORMS, filter.platforms) },
    { label: "Period", value: periodLabel(filter) },
  ];

  return (
    <PageShell>
      <div className={styles.content}>
        <div className={styles.icon} aria-hidden="true">
          <svg width="28" height="28" viewBox="0 0 24 24" fill="none">
            <path d="M20 6L9 17l-5-5" stroke="currentColor" strokeWidth="2.25" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </div>

        <h1 className={styles.title}>Request received</h1>
        <p className={styles.subtitle}>
          <strong>{modelName}</strong> hasn&apos;t analyzed this data before, so we&apos;ve
          queued a new analysis run for you.
        </p>

        <div className={styles.card}>
          <div className={styles.estimate}>
            <svg width="18" height="18" viewBox="0 0 20 20" fill="none" aria-hidden="true">
              <circle cx="10" cy="10" r="7.5" stroke="currentColor" strokeWidth="1.75" />
              <path d="M10 6v4.25l2.75 1.75" stroke="currentColor" strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
            <span>
              Estimated time: <strong>about {NEW_MODEL_ESTIMATE_HOURS} hours</strong>
            </span>
          </div>

          <dl className={styles.summary}>
            {rows.map((row) => (
              <div key={row.label} className={styles.summaryRow}>
                <dt>{row.label}</dt>
                <dd>{row.value}</dd>
              </div>
            ))}
          </dl>
        </div>

        <p className={styles.footnote}>
          You can close this page. Check back in about {NEW_MODEL_ESTIMATE_HOURS} hours and
          choose {modelName} under <em>Analyzed models</em> to see the results.
        </p>

        <Link href="/" className={styles.homeButton}>
          <span aria-hidden="true">←</span>
          Back to Homepage
        </Link>
      </div>
    </PageShell>
  );
}
