/**
 * Route "/request" — permintaan analisis dengan model baru diterima
 * Isi halaman ada di src/components/request/RequestReceived.js
 *
 * Dibuka dari pop-up saat user memilih model yang belum pernah dianalisis.
 * RequestReceived membaca query string (useSearchParams), jadi wajib
 * dibungkus <Suspense>.
 */
import { Suspense } from "react";
import RequestReceived from "@/components/request/RequestReceived";

export const metadata = {
  title: "Analysis Not Available Yet",
};

export default function RequestPage() {
  return (
    <Suspense>
      <RequestReceived />
    </Suspense>
  );
}
