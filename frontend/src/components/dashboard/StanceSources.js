/**
 * StanceSources — Pie chart porsi tiap sumber data (YouTube/News).
 * Breakdown stance per sumber ada di StanceDistribution.
 */
"use client";

import { Card } from "./Card";
import PieChart from "./PieChart";
import styles from "./dashboard.module.css";

// Warna per sumber: YouTube merah, News biru
const SOURCE_COLORS = {
  youtube: "#e0302a",
  news: "#3b6fd4",
};

export default function StanceSources({ data }) {
  if (!data) return null;

  const segments = data.sourcePercentage.map((item) => ({
    key: item.source,
    label: item.source,
    value: item.percentage,
    color: SOURCE_COLORS[item.source.toLowerCase()] ?? "var(--color-neutral)",
  }));

  return (
    <Card title="Stance Sources" className={styles.cardFill}>
      <div className={styles.pieCenter}>
        <PieChart segments={segments} />
      </div>
    </Card>
  );
}
