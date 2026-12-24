/**
 * DefaultModelLines — Nama model default, satu baris per platform:
 *   YouTube: gemma-4-26b-a4b-it
 *   News: gemini-3.1-flash-lite
 * Dipakai di tombol model & chip pop-up, dan di ModelInfo dashboard.
 */
import { Fragment } from "react";
import { DEFAULT_MODEL } from "./modelConfig";

export default function DefaultModelLines() {
  return DEFAULT_MODEL.perPlatform.map(({ platform, model }, index) => (
    <Fragment key={platform}>
      {index > 0 && <br />}
      {platform}: {model}
    </Fragment>
  ));
}
