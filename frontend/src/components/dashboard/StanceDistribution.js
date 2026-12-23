/**
 * StanceDistribution — Bar bertumpuk oppose/neutral/support per sumber
 * (YouTube & News), gaya sama dengan Sentiment Distribution, lengkap
 * dengan persentase tiap segmen.
 *
 * Data dari stanceSources.sourceBreakdown di API:
 *   [{ source, positive, neutral, negative }]  (semua dalam %)
 * positive = support, negative = oppose.
 *
 * Props:
 * - data      : array sourceBreakdown
 * - platforms : platform yang dipilih (["youtube", "news"]); sumber lain disembunyikan
 */
"use client";

import { Card } from "./Card";
import styles from "./dashboard.module.css";

// Urutan segmen dari kiri ke kanan (sama dengan Sentiment Distribution)
const SEGMENTS = [
  { key: "negative", label: "Oppose" },
  { key: "neutral", label: "Neutral" },
  { key: "positive", label: "Support" },
];

export default function StanceDistribution({ data, platforms }) {
  const rows = (data ?? []).filter((item) => platforms.includes(item.source.toLowerCase()));
  if (rows.length === 0) return null;

  return (
    <Card title="Stance Distribution">
      <div className={styles.sourceRows}>
        {rows.map((item) => (
          <div key={item.source} className={styles.sourceRow}>
            <span className={styles.sourceRowLabel}>{item.source}</span>
            <div className={styles.distributionBar}>
              {SEGMENTS.map(({ key, label }) => (
                <div
                  key={key}
                  className={`${styles.distributionSegment} ${styles[key]}`}
                  style={{ flex: item[key] }}
                  title={`${item.source} · ${label}: ${item[key]}%`}
                />
              ))}
            </div>
            <div className={styles.legend}>
              {SEGMENTS.map(({ key, label }) => (
                <div key={key} className={styles.legendItem}>
                  <span className={`${styles.legendDot} ${styles[key]}`} />
                  {label} ({item[key]}%)
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
    </Card>
  );
}
