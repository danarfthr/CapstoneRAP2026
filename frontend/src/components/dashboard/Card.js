/**
 * Card & Badge — Elemen dasar yang dipakai semua kartu dashboard.
 *
 * Card  : kotak putih dengan judul (+ catatan kecil opsional di bawah isi)
 * Badge : label berwarna untuk sentimen/stance (negative, neutral, positive,
 *         support, oppose/against)
 */
import styles from "./dashboard.module.css";

/** Catatan sumber data untuk kartu berbasis sentimen. */
export const YOUTUBE_ONLY_NOTE = "*Data source: YouTube comments only.";

export function Card({ title, note, className = "", children }) {
  return (
    <div className={`${styles.card} ${className}`}>
      <div className={styles.cardHeading}>
        <h3 className={styles.cardTitle} title={title}>
          {title}
        </h3>
      </div>
      {children}
      {note && <p className={styles.cardNote}>{note}</p>}
    </div>
  );
}

export function Badge({ value, className = "" }) {
  return (
    <span className={`${styles.badge} ${styles[value] ?? ""} ${className}`}>{value}</span>
  );
}
