import { NextResponse } from "next/server";

const BACKEND_URL = process.env.BACKEND_URL ?? "http://127.0.0.1:8000";
const FILTER_KEYS = ["types", "platforms", "range", "from", "to", "labeler", "limit"];

export async function proxyToBackend(request, path) {
  const incoming = request.nextUrl.searchParams;
  const params = new URLSearchParams();
  FILTER_KEYS.forEach((key) => {
    const value = incoming.get(key);
    if (value) params.set(key, value);
  });

  try {
    const response = await fetch(`${BACKEND_URL}${path}?${params}`, { cache: "no-store" });
    const body = await response.json().catch(() => null);
    if (!response.ok) {
      return NextResponse.json(body ?? { error: `Backend responded with status ${response.status}` }, {
        status: response.status,
      });
    }
    return NextResponse.json(body, { status: 200 });
  } catch (error) {
    console.error(`Failed to fetch ${path} from backend:`, error);
    return NextResponse.json({ error: `Failed to fetch ${path}` }, { status: 502 });
  }
}
