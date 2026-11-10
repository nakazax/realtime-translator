import assert from "node:assert/strict";
import test from "node:test";

import { recentOriginals } from "../assist-context.js";

const minute = 60 * 1000;
const row = (ts, kind, text) => ({ ts, time: `t${ts / minute}`, column: "en", kind, text });

test("keeps only originals, oldest first", () => {
  const rows = [
    row(1 * minute, "original", "Hello"),
    row(1 * minute, "translated", "こんにちは"),
    row(2 * minute, "echo", "Hello"),
    row(3 * minute, "original", "Any questions?"),
  ];
  assert.deepEqual(recentOriginals(rows), [
    { time: "t1", text: "Hello" },
    { time: "t3", text: "Any questions?" },
  ]);
});

test("window is anchored on the newest line, not on now", () => {
  const rows = [row(1 * minute, "original", "too old"), row(5 * minute, "original", "kept"), row(11 * minute, "original", "newest")];
  assert.deepEqual(
    recentOriginals(rows, { windowMs: 6 * minute }).map((r) => r.text),
    ["kept", "newest"],
  );
});

test("stops at the character budget but always keeps the newest line", () => {
  const rows = [row(1, "original", "a".repeat(30)), row(2, "original", "b".repeat(30)), row(3, "original", "c".repeat(50))];
  assert.deepEqual(
    recentOriginals(rows, { maxChars: 80 }).map((r) => r.text[0]),
    ["b", "c"],
  );
  assert.equal(recentOriginals([row(1, "original", "x".repeat(90))], { maxChars: 10 }).length, 1);
});

test("empty transcript gives no context", () => {
  assert.deepEqual(recentOriginals([]), []);
  assert.deepEqual(recentOriginals([row(1, "translated", "訳")]), []);
});

test("by default the whole conversation is sent, not just the last minutes", () => {
  const rows = [row(1 * minute, "original", "opening remark"), row(90 * minute, "original", "latest")];
  assert.deepEqual(recentOriginals(rows).map((r) => r.text), ["opening remark", "latest"]);
});
