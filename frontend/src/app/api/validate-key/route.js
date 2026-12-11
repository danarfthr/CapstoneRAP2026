/**
 * POST /api/validate-key
 *
 * Mengecek apakah API key LLM yang dimasukkan user di pop-up benar.
 * Dipanggil saat "Apply Selection" ditekan dengan provider non-default.
 *
 * Body   : { "provider": "mistral" | "openai" | "anthropic" | "google" | "openrouter", "apiKey": "..." }
 * Respons: { "status": "valid" | "invalid" | "error", "message"?: "..." }
 *
 * Caranya: memanggil endpoint "list models" milik provider (OpenRouter: endpoint
 * info key, karena daftar modelnya publik). Endpoint ini gratis (tidak memakai
 * token). Dicek dari server, bukan dari browser, karena beberapa provider
 * memblokir request langsung dari browser (CORS).
 *
 * API key TIDAK disimpan dan TIDAK ditulis ke log.
 */

import { NextResponse } from "next/server";

const TIMEOUT_MS = 8000;

/** Request pengecekan per provider. */
const PROVIDERS = {
  mistral: {
    name: "Mistral",
    request: (key) => ["https://api.mistral.ai/v1/models", { headers: { Authorization: `Bearer ${key}` } }],
  },
  openai: {
    name: "OpenAI",
    request: (key) => ["https://api.openai.com/v1/models", { headers: { Authorization: `Bearer ${key}` } }],
  },
  anthropic: {
    name: "Anthropic",
    request: (key) => [
      "https://api.anthropic.com/v1/models",
      { headers: { "x-api-key": key, "anthropic-version": "2023-06-01" } },
    ],
  },
  google: {
    name: "Google",
    request: (key) => [
      "https://generativelanguage.googleapis.com/v1beta/models",
      { headers: { "x-goog-api-key": key } },
    ],
  },
  openrouter: {
    name: "OpenRouter",
    request: (key) => ["https://openrouter.ai/api/v1/key", { headers: { Authorization: `Bearer ${key}` } }],
  },
};

function reply(status, message) {
  return NextResponse.json(message ? { status, message } : { status });
}

export async function POST(request) {
  let body;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ status: "error", message: "Invalid request." }, { status: 400 });
  }

  const provider = PROVIDERS[body?.provider];
  const apiKey = typeof body?.apiKey === "string" ? body.apiKey.trim() : "";

  if (!provider) {
    return NextResponse.json({ status: "error", message: "Unknown provider." }, { status: 400 });
  }
  if (!apiKey) {
    return reply("invalid", `Please enter your ${provider.name} API key.`);
  }

  let response;
  try {
    const [url, options] = provider.request(apiKey);
    response = await fetch(url, {
      ...options,
      cache: "no-store",
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
  } catch (err) {
    // Jaringan putus / timeout — jangan log key, cukup nama error
    console.error(`validate-key: ${provider.name} unreachable (${err.name})`);
    return reply("error", `Couldn't reach ${provider.name}. Check your connection and try again.`);
  }

  if (response.ok) return reply("valid");

  // Google mengembalikan 400 (API_KEY_INVALID) untuk key yang salah
  const isAuthError =
    response.status === 401 ||
    response.status === 403 ||
    (body.provider === "google" && response.status === 400);

  if (isAuthError) {
    return reply("invalid", `Invalid API key. Check your ${provider.name} key and try again.`);
  }
  if (response.status === 429) {
    return reply("error", `${provider.name} rejected the request (rate limit or quota). Try again later.`);
  }
  return reply("error", `${provider.name} returned an error (${response.status}). Try again later.`);
}
