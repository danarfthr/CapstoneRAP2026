/**
 * AnalysisSection — Satu blok analisis lengkap untuk satu jenis pembangkit.
 * Dipakai untuk PLTU dan PLTN (isi & urutan kartu sama, hanya datanya beda).
 *
 * Kartu yang tampil tergantung platform yang dipilih di pop-up:
 *
 *   Kartu                         | YouTube + News | YouTube saja | News saja
 *   ------------------------------|----------------|--------------|----------
 *   Sentiment Distribution (kiri) |       ✓        |      ✓       |    –
 *   Stance Distribution (kiri)    | YouTube & News | YouTube      | News
 *   Stance Sources (pie, kanan)   |       ✓        |      –       |    –
 *   Top Discussion (YouTube)      |   ✓ sentimen   | ✓ sentimen (lebar) |    –
 *   Top Discussion (News)         |    ✓ stance    |      –       | ✓ stance
 *   Top Actor in News (ringkasan) |    ✓ stance    |      –       | ✓ stance
 *   Top Actor in News (detail)    |       ✓        |      –       |    ✓
 *   Most Discussed Topics         |   + sentimen   |  + sentimen  | + stance
 *   Breakdown                     | Sentiment & Stance | Sentiment & Stance | Stance saja
 *
 * Alasannya: sentimen berasal dari komentar YouTube, aktor berasal dari
 * berita, dan Stance Sources membandingkan sumber (butuh ≥ 2 sumber).
 */
"use client";

import { YOUTUBE_ONLY_NOTE } from "./Card";
import DistributionCard from "./DistributionCard";
import RankedListCard, { SENTIMENT_OPTIONS, STANCE_OPTIONS } from "./RankedListCard";
import StanceSources from "./StanceSources";
import StanceDistribution from "./StanceDistribution";
import TopActorDetail from "./TopActorDetail";
import MostDiscussedTopics from "./MostDiscussedTopics";
import SentimentStanceBreakdown from "./SentimentStanceBreakdown";
import styles from "./dashboard.module.css";

// Urutan & label segmen di bar distribusi (key = key data dari API)
const SENTIMENT_SEGMENTS = [
  { key: "negative", label: "Negative" },
  { key: "neutral", label: "Neutral" },
  { key: "positive", label: "Positive" },
];

// Ikon kecil di samping dropdown "Top Negative/Neutral/Positive"
const TOPIC_MARKS = { negative: "⊗", neutral: "•", positive: "+" };
const TOPIC_STANCE_MARKS = { oppose: "⊗", neutral: "•", support: "+" };
const ACTOR_STANCE_MARKS = { oppose: "♟", neutral: "♟", support: "♟" };

export default function AnalysisSection({ type, data, platforms, sectionRef }) {
  if (!data) return null;

  const hasYoutube = platforms.includes("youtube");
  const hasNews = platforms.includes("news");

  // Aturan tampil per kartu (lihat tabel di atas)
  const show = {
    sentiment: hasYoutube,
    actors: hasNews,
    sources: hasYoutube && hasNews,
  };

  // Baris 2: top topik (YouTube & News terpisah) & top aktor
  const summaryCards = [
    // Topik YouTube → dropdown sentimen (dari komentar)
    hasYoutube && (
      <RankedListCard
        key="topics-youtube"
        title="Top Discussion & Sentiment (YouTube)"
        data={data.topDiscussionTopics}
        labelKey="topic"
        marks={TOPIC_MARKS}
        options={SENTIMENT_OPTIONS}
      />
    ),
    // Topik News → dropdown stance (dari artikel berita)
    hasNews && (
      <RankedListCard
        key="topics-news"
        title="Top Discussion & Stance (News)"
        data={data.topDiscussionTopicsByStance}
        labelKey="topic"
        marks={TOPIC_STANCE_MARKS}
        options={STANCE_OPTIONS}
      />
    ),
    // Aktor berasal dari berita → selalu dropdown stance
    show.actors && (
      <RankedListCard
        key="actors-stance"
        title="Top Actor in News"
        data={data.topActorSummaryByStance}
        labelKey="name"
        marks={ACTOR_STANCE_MARKS}
        options={STANCE_OPTIONS}
      />
    ),
  ].filter(Boolean);

  return (
    <section id={type.value} ref={sectionRef} className={styles.section}>
      <h2 className={styles.sectionTitle}>{type.label} Public Analysis</h2>
      <p className={styles.sectionDescription}>{data.description}</p>

      {/* Baris 1: kiri (2/3) sentimen + stance per sumber, kanan (1/3) pie sumber */}
      <div className={styles.distributionLayout} data-columns={show.sources ? 2 : 1}>
        <div className={styles.distributionStack}>
          {show.sentiment && (
            <DistributionCard
              title="Sentiment Distribution"
              segments={SENTIMENT_SEGMENTS}
              data={data.sentimentDistribution}
              note={YOUTUBE_ONLY_NOTE}
            />
          )}
          <StanceDistribution data={data.stanceSources?.sourceBreakdown} platforms={platforms} />
        </div>
        {show.sources && <StanceSources data={data.stanceSources} />}
      </div>

      {/* Baris 2: top topik & top aktor */}
      <div className={styles.cardGrid} data-columns={summaryCards.length}>
        {summaryCards}
      </div>

      {/* Baris 3–5 */}
      {show.actors && <TopActorDetail data={data.topActorDetail} />}
      <MostDiscussedTopics data={data.mostDiscussedTopics} showSentiment={show.sentiment} />
      <SentimentStanceBreakdown
        data={data.sentimentStanceBreakdown}
        showSentiment={show.sentiment}
      />
    </section>
  );
}
