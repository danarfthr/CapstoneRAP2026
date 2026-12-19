/**
 * GET /api/models
 *
 * Daftar model LLM yang hasilnya bisa langsung ditampilkan di dashboard.
 * Saat ini hanya model default yang terhubung ke labeler backend; model lain
 * belum punya pemetaan labeler sehingga belum bisa dipilih untuk dashboard.
 *
 * Respons: { "analyzed": [{ "provider": "default", "model": "gemma", ... }] }
 */

import { NextResponse } from "next/server";

const ANALYZED_MODELS = [{ provider: "default", model: "gemma" }];

export async function GET() {
  return NextResponse.json({ analyzed: ANALYZED_MODELS });
}
