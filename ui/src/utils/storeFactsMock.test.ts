// SPDX-License-Identifier: GPL-3.0-or-later
// Mock store facts (enrich-store-provider-metadata) through Vite, because the
// mock module imports other mock files without extensions.
import assert from "node:assert/strict";
import test, { after } from "node:test";
import { createServer } from "vite";

import { observationLabels } from "./listingObservations.ts";

const originalWindow = Object.getOwnPropertyDescriptor(globalThis, "window");
Object.defineProperty(globalThis, "window", { configurable: true, value: { addEventListener() {} } });
const server = await createServer({ server: { middlewareMode: true, watch: null, hmr: false }, appType: "custom" });
const { mockListingObservations } = await server.ssrLoadModule("/src/services/mock/sources.ts");
after(async () => {
  await server.close();
  if (originalWindow) Object.defineProperty(globalThis, "window", originalWindow);
  else Reflect.deleteProperty(globalThis, "window");
});

test("store listings an older catalog describes keep the older shape: no labels", () => {
  assert.deepEqual(mockListingObservations("steam", "9001"), {});
  assert.deepEqual(mockListingObservations("dlsite", "RJ123456"), {});
  assert.deepEqual(observationLabels(mockListingObservations("steam", "9001")), []);
});

test("mock store facts give publisher, review and edition labels", () => {
  const steam = observationLabels(mockListingObservations("steam", "1145360"));
  assert.ok(steam.includes("Publisher: Mock Publisher"));
  assert.ok(steam.includes("Very Positive (91% of 1,520 reviews)"));
  assert.ok(steam.includes("Languages: English (full audio), Japanese (subtitles only)"));
  const dlsite = observationLabels(mockListingObservations("dlsite", "RJ01795246"));
  assert.ok(dlsite.includes("Editions: PC edition, Android edition"));
  assert.ok(dlsite.includes("Listing edited 2026-11-28"));
  // Product links stay evidence: no label speaks of ownership or installs.
  assert.ok(!dlsite.concat(steam).some((label) => /owned|purchased|installed/i.test(label)));
});
