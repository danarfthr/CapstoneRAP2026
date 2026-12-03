/**
 * GET /api/models
 *
 * Daftar model LLM yang SUDAH pernah dipakai untuk menjalankan analisis,
 * jadi hasilnya bisa langsung ditampilkan di dashboard. Model lain yang
 * dipilih user di pop-up dianggap baru dan harus diproses dulu (±24 jam).
 *
 * Respons: { "analyzed": [{ "provider": "anthropic", "model": "claude-sonnet-5-5", "analyzedAt": "2026-11-28" }, ...] }
 *   provider & model = value di LLM_PROVIDERS (src/components/popup/modelConfig.js)
 *
 * Saat ini menggunakan data dummy. Backend developer bisa mengganti isinya
 * dengan query ke tabel hasil analisis per model.
 */

import { NextResponse } from "next/server";

// ============================================================================
// DUMMY DATA — ganti dengan daftar model yang benar-benar sudah dijalankan
// ============================================================================
const ANALYZED_MODELS = [
  { provider: "default", model: "gemma", analyzedAt: "2026-11-20" },
  { provider: "anthropic", model: "claude-sonnet-5-5", analyzedAt: "2026-11-28" },
];

export async function GET() {
  return NextResponse.json({ analyzed: ANALYZED_MODELS });
}
