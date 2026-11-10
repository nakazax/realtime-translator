// Picks the conversation context sent to /api/compose and /api/assist.
// Rows come from collectTranscriptRows(): { ts, time, column, kind, text }.
// Only source-language lines ("original") are sent: translations repeat the
// same content, and echoes were hidden as noise. The window is anchored on the
// newest line, so a paused session still has context. Kept pure for Node tests.

export const CONTEXT_WINDOW_MS = 5 * 60 * 1000;
export const CONTEXT_MAX_CHARS = 4000;

export function recentOriginals(
  rows,
  { windowMs = CONTEXT_WINDOW_MS, maxChars = CONTEXT_MAX_CHARS } = {},
) {
  const originals = rows.filter((row) => row.kind === "original" && row.text);
  if (originals.length === 0) {
    return [];
  }
  const newest = Math.max(...originals.map((row) => row.ts || 0));
  const picked = [];
  let total = 0;
  for (let i = originals.length - 1; i >= 0; i -= 1) {
    const row = originals[i];
    if (newest && row.ts && newest - row.ts > windowMs) {
      break;
    }
    if (picked.length > 0 && total + row.text.length > maxChars) {
      break;
    }
    picked.push({ time: row.time ?? "", text: row.text.slice(0, 2000) });
    total += row.text.length;
  }
  return picked.reverse();
}
