// SPDX-License-Identifier: GPL-3.0-or-later
// Run with playwright-cli run-code against an isolated Vite mock session.
// Library grid cards: the facts line.
async (page) => {
  const previousUrl = page.url();
  const home = new URL("/", previousUrl).href;
  const keys = ["wlib-mock-settings", "wlib-library-view-state", "wlib-mock-games"];
  const previous = await page.evaluate((keys) => keys.map((key) => [key, localStorage.getItem(key)]), keys);
  const assert = (ok, message) => { if (!ok) throw new Error(message); };
  const seed = await page.addInitScript(() => {
    localStorage.setItem("wlib-mock-settings", JSON.stringify({ onboarding: "done" }));
    localStorage.setItem("wlib-library-view-state", JSON.stringify({ layoutMode: "grid" }));
    localStorage.setItem("wlib-mock-games", JSON.stringify([
      { id: 1, title: "Facts game", exe_path: "/a", version: "1.0.7", thread_completed: true, playtime_seconds: 138240 },
      { id: 2, title: "Long version game", exe_path: "/b", version: "Chapter 4 Update 12 Final Extended Supporter Build v2.10.4b" },
    ]));
  });
  const card = (title) => page.getByRole("row", { name: title, exact: true });
  try {
    await page.goto(home);
    await card("Facts game").waitFor();

    // One separator between each two facts, none before the version.
    const facts = await card("Facts game").locator(".card-meta > *").evaluateAll((nodes) => nodes.map((node) => ({
      text: node.textContent.trim(), separator: getComputedStyle(node, "::before").content,
    })));
    assert(facts.length === 3, `Expected 3 facts, got ${JSON.stringify(facts)}`);
    assert(facts[0].separator === "none", `The version has a separator: ${facts[0].separator}`);
    assert(facts.slice(1).every((fact) => fact.separator.startsWith('"·"')), `A fact has no separator: ${JSON.stringify(facts)}`);

    // A long version loses its start and keeps its end.
    const version = await card("Long version game").locator(".card-version").evaluate((node) => {
      const box = node.getBoundingClientRect();
      const text = node.querySelector("bdi").getBoundingClientRect();
      return { overflow: node.scrollWidth > node.clientWidth, endGap: Math.abs(box.right - text.right), before: getComputedStyle(node, "::before").content };
    });
    assert(version.overflow && version.endGap <= 1.5 && version.before === "none", `The long version lost its end: ${JSON.stringify(version)}`);

    return "Grid card facts have one separator between each two, and a long version keeps its end.";
  } finally {
    await seed.dispose();
    await page.evaluate((entries) => {
      for (const [key, value] of entries) value === null ? localStorage.removeItem(key) : localStorage.setItem(key, value);
    }, previous);
    await page.goto(previousUrl);
    await page.reload();
  }
}
