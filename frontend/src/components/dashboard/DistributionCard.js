/**
 * DistributionCard — Bar horizontal bertumpuk untuk distribusi persentase.
 * Dipakai untuk "Sentiment Distribution" (komentar YouTube).
 *
 * Props:
 * - segments : [{ key, label }] urutan segmen dari kiri ke kanan
 * - data     : { [key]: { count, percentage } } dari API
 * - note     : catatan kecil di bawah legend (opsional, mis. sumber data)
 */
"use client";

import { Card } from "./Card";
import styles from "./dashboard.module.css";

export default function DistributionCard({ title, segments, data, note }) {
  if (!data) return null;

  return (
    <Card title={title} note={note}>
      <div className={styles.distributionBar}>
        {segments.map(({ key, label }) => (
          <div
            key={key}
            className={`${styles.distributionSegment} ${styles[key]}`}
            style={{ flex: data[key].percentage }}
            title={`${label}: ${data[key].percentage}%`}
          />
        ))}
      </div>

      <div className={styles.legend}>
        {segments.map(({ key, label }) => (
          <div key={key} className={styles.legendItem}>
            <span className={`${styles.legendDot} ${styles[key]}`} />
            {label} ({data[key].percentage}%)
          </div>
        ))}
      </div>
    </Card>
  );
}
