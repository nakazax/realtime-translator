// Picks the conversation context sent to /api/assist.
// Rows come from collectTranscriptRows(): { ts, time, column, kind, text }.
// Only source-language lines ("original") are sent: translations repeat the
// same content, and echoes were hidden as noise. By default the whole
// conversation goes (so "what you said at the start" still counts), capped at
// the newest CONTEXT_MAX_CHARS, roughly three to four hours of talk (spoken
// English runs about 50,000 characters an hour). An optional
// time window is anchored on the newest line. Kept pure for Node tests.

export const CONTEXT_WINDOW_MS = null;
export const CONTEXT_MAX_CHARS = 200000;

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
    if (windowMs !== null && newest && row.ts && newest - row.ts > windowMs) {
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
