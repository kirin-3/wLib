// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { after, test } from "node:test";
import vue from "@vitejs/plugin-vue";
import { createServer } from "vite";
import { createSSRApp, h, type Component } from "vue";
import { renderToString } from "vue/server-renderer";
import type { useLanguage as UseLanguage } from "../i18n/index.ts";

const server = await createServer({ configFile: false, plugins: [vue()], server: { middlewareMode: true, watch: null, hmr: false }, optimizeDeps: { noDiscovery: true }, appType: "custom" });
after(() => server.close());
const { default: TText } = await server.ssrLoadModule("/src/components/TText.vue") as { default: Component };
const { useLanguage } = await server.ssrLoadModule("/src/i18n/index.ts") as { useLanguage: typeof UseLanguage };

const show = async (text: string, values: Record<string, string>, slots: string[] = ["time", "before"]) => {
  useLanguage("de", text ? { "stats.recap.lead_compared": text } : {}, []);
  const parts = Object.fromEntries(slots.map((name) => [name, ({ text: inside }: { text: string }) => h(name === "time" ? "strong" : "em", inside)]));
  const html = await renderToString(createSSRApp({ render: () => h(TText, { name: "stats.recap.lead_compared", values }, parts) }));
  return html.replace(/<!--.*?-->/g, "");
};

test("the emphasis goes where the translation puts it", async () => {
  const values = { time: "12 h", comparison: "3 h more" };
  assert.equal(await show("", values), "<strong>12 h</strong> of play. <em>3 h more</em>");
  assert.equal(await show("<before>{{comparison}}</before>: du hast <time>{{time}}</time> gespielt", values), "<em>3 h more</em>: du hast <strong>12 h</strong> gespielt");
});

test("a value is never read as emphasis or as another value", async () => {
  assert.equal(
    await show("<time>{{time}}</time> {{comparison}}", { time: "</time><before>x</before>", comparison: "{{time}} <time>y</time>" }),
    "<strong>&lt;/time&gt;&lt;before&gt;x&lt;/before&gt;</strong> {{time}} &lt;time&gt;y&lt;/time&gt;",
  );
});

test("a part without a slot and markup show as they are written", async () => {
  assert.equal(await show("<time>{{time}}</time> <before>x</before>", { time: "1 h", comparison: "" }, ["time"]), "<strong>1 h</strong> &lt;before&gt;x&lt;/before&gt;");
  assert.equal(
    await show('<img src=x onerror=alert(1)> <time><script>x</script></time>', { time: "", comparison: "" }),
    "&lt;img src=x onerror=alert(1)&gt; <strong>&lt;script&gt;x&lt;/script&gt;</strong>",
  );
});
