import type { EvidenceCaption } from "@/contracts";

/** "42 passed, 0 failed", or nothing when the screenshot showed no totals. */
export function counts(caption: EvidenceCaption): string {
  const found = caption.caption;
  if (!found) return "";
  const parts = [
    found.detected_pass_count === null ? "" : `${found.detected_pass_count} passed`,
    found.detected_fail_count === null ? "" : `${found.detected_fail_count} failed`,
  ];
  return parts.filter(Boolean).join(", ");
}

/** "Confidence 90%". */
export const confidence = (caption: EvidenceCaption) =>
  caption.caption ? `Confidence ${Math.round(caption.caption.confidence * 100)}%` : "";

/** What a person reads: the model's words, or why there are none. */
export const captionText = (caption: EvidenceCaption) =>
  caption.caption?.summary ?? caption.note;

export const ADVISORY_NOTE =
  "Written by the vision model, as advice. Whether the evidence is enough is decided by fixed " +
  "rules: a screenshot is attached, QA recorded a pass, and no blocking defect is open.";
