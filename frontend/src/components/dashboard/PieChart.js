/**
 * PieChart — Pie chart SVG sederhana + legend dengan persentase.
 * Dipakai oleh Stance Sources.
 *
 * Props:
 * - segments : [{ key, label, value, color }] urutan searah jarum jam dari atas
 * - caption  : judul kecil di atas pie (opsional, mis. "YouTube")
 */
import styles from "./dashboard.module.css";

const SIZE = 100;
const CENTER = SIZE / 2;
const RADIUS = SIZE / 2 - 1;

// Titik di keliling lingkaran untuk sudut (0 = arah jam 12)
function pointAt(angle) {
  const rad = (angle - 90) * (Math.PI / 180);
  return [CENTER + RADIUS * Math.cos(rad), CENTER + RADIUS * Math.sin(rad)];
}

function slicePath(startAngle, endAngle) {
  const [x1, y1] = pointAt(startAngle);
  const [x2, y2] = pointAt(endAngle);
  const largeArc = endAngle - startAngle > 180 ? 1 : 0;
  return `M ${CENTER} ${CENTER} L ${x1} ${y1} A ${RADIUS} ${RADIUS} 0 ${largeArc} 1 ${x2} ${y2} Z`;
}

export default function PieChart({ segments, caption }) {
  const total = segments.reduce((sum, s) => sum + (s.value || 0), 0);
  const visible = segments.filter((s) => s.value > 0);

  let angle = 0;
  const slices = visible.map((s) => {
    const sweep = (s.value / total) * 360;
    const slice = { ...s, start: angle, end: angle + sweep };
    angle += sweep;
    return slice;
  });

  const summary = segments.map((s) => `${s.label} ${s.value}%`).join(", ");

  return (
    <figure className={styles.pieBlock}>
      {caption && <figcaption className={styles.pieCaption}>{caption}</figcaption>}

      <svg
        className={styles.pie}
        viewBox={`0 0 ${SIZE} ${SIZE}`}
        role="img"
        aria-label={caption ? `${caption}: ${summary}` : summary}
      >
        {total === 0 ? (
          <circle cx={CENTER} cy={CENTER} r={RADIUS} className={styles.pieEmpty} />
        ) : (
          slices.map((s) =>
            s.end - s.start >= 359.99 ? (
              <circle
                key={s.key}
                cx={CENTER}
                cy={CENTER}
                r={RADIUS}
                className={styles.pieSlice}
                style={{ fill: s.color }}
              >
                <title>{`${s.label}: ${s.value}%`}</title>
              </circle>
            ) : (
              <path
                key={s.key}
                d={slicePath(s.start, s.end)}
                className={styles.pieSlice}
                style={{ fill: s.color }}
              >
                <title>{`${s.label}: ${s.value}%`}</title>
              </path>
            )
          )
        )}
      </svg>

      <ul className={styles.pieLegend}>
        {segments.map((s) => (
          <li key={s.key}>
            <span className={styles.legendDot} style={{ background: s.color }} />
            <span>{s.label}</span>
            <strong>{s.value}%</strong>
          </li>
        ))}
      </ul>
    </figure>
  );
}
