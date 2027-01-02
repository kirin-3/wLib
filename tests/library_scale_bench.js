// SPDX-License-Identifier: GPL-3.0-or-later
// Library scale benchmark for the browser mock app. It is a measurement, not a
// pass/fail check, and does not run in CI. See "Library scale benchmarks" in
// docs/build.md. Build the UI, serve it with `npm run preview`, then:
//   playwright-cli -s=bench open "http://localhost:4173/?benchGames=1000#/"
//   playwright-cli -s=bench run-code --filename tests/library_scale_bench.js
//   playwright-cli -s=bench console info    (the results table)
// Query options: benchGames (default 1000), benchSeed (default 1), benchSmartTabs (default 20), benchCommit,
// benchOnly=covers (only the quick scroll for missing covers).
async (page) => {
  const STORAGE_KEYS = ["wlib-mock-games", "wlib-mock-settings", "wlib-library-view-state"];
  const COVER_ORIGIN = "http://wlib-bench.invalid";
  const COVER_SIZES = [[600, 338], [1280, 720], [1920, 1080]];
  const VARIANTS_PER_SIZE = 6;
  const VIEWPORT = { width: 1600, height: 1000 };
  // Quick scroll for missing covers: large magenta covers, so that screenshots can count them.
  const QUICK_SCROLL_GAMES = 183;
  const QUICK_SCROLL_STEP = 150; // px per frame
  const QUICK_SCROLL_TRIPS = 2; // down and up
  // A page cannot write AVIF, so this is a 1920x1080 file (ImageMagick, scaled gray noise, 75 % magenta).
  const LARGE_AVIF = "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";
  const REPEATS = 3;

  const startUrl = new URL(page.url());
  if (!/^https?:$/.test(startUrl.protocol)) throw new Error("Open the wLib preview first, for example http://localhost:4173/#/");
  const option = (name, fallback) => {
    const raw = startUrl.searchParams.get(name);
    const value = raw === null ? NaN : Number(raw);
    return Number.isInteger(value) && value > 0 ? value : fallback;
  };
  const gameCount = option("benchGames", 1000);
  const seed = option("benchSeed", 1);
  const rawSmartTabs = startUrl.searchParams.get("benchSmartTabs");
  const parsedSmartTabs = rawSmartTabs === null ? NaN : Number(rawSmartTabs);
  const smartTabCount = Number.isInteger(parsedSmartTabs) && parsedSmartTabs >= 0 ? parsedSmartTabs : 20;
  const commit = startUrl.searchParams.get("benchCommit") || "";
  const coversOnly = startUrl.searchParams.get("benchOnly") === "covers";
  const libraryUrl = new URL(startUrl);
  libraryUrl.hash = "/";

  const previousViewport = page.viewportSize();
  const previousStorage = await page.evaluate(keys => Object.fromEntries(keys.map(key => [key, localStorage.getItem(key)])), STORAGE_KEYS);

  // --- Generated library (same fields as scripts/bench_library_scale.py) ---
  const makeGames = (count, seedValue) => {
    let state = seedValue >>> 0;
    const random = () => { // mulberry32
      state = (state + 0x6d2b79f5) >>> 0;
      let t = state;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
    const int = (low, high) => low + Math.floor(random() * (high - low + 1));
    const pick = list => list[Math.floor(random() * list.length)];
    const sample = (list, size) => {
      const copy = [...list];
      for (let i = copy.length - 1; i > 0; i--) { const j = Math.floor(random() * (i + 1)); [copy[i], copy[j]] = [copy[j], copy[i]]; }
      return copy.slice(0, size);
    };
    const engines = ["Ren'Py", "Unity", "RPGM", "HTML", "Unreal Engine", "Wolf RPG", "QSP", "Others"];
    const statuses = ["Not Started", "Plan to Play", "Playing", "Waiting For Update", "On Hold", "Completed", "Abandoned"];
    const words = ["Summer", "Night", "Academy", "Secret", "Lust", "Island", "Dream", "Shadow", "Crimson", "Village", "Office", "Legacy", "Hearts", "Echoes", "Witch", "Kingdom", "Station", "Desire", "Lost", "Frontier", "Harem", "Campus", "Neon", "Tower", "Fallen", "Pact", "Garden", "Mansion", "Rogue", "Signal"];
    const tagPool = ["", "male", "female", "3d", "2d", "big"].flatMap(a => ["protagonist", "romance", "sandbox", "corruption", "harem", "humor", "animated", "fantasy", "sci-fi", "voyeurism", "milf", "teasing", "vaginal sex", "oral sex", "groping", "handjob", "dating sim", "rpg", "school setting", "incest", "graphic violence", "management", "mobile game", "point & click", "multiple endings"].map(b => `${a} ${b}`.trim()));
    const now = Date.UTC(2026, 10, 1, 12);
    return Array.from({ length: count }, (_, index) => {
      const id = index + 1;
      const version = `0.${int(1, 30)}.${int(0, 9)}`;
      const played = random() < 0.6;
      const [width, height] = COVER_SIZES[index % COVER_SIZES.length];
      return {
        id,
        title: `${sample(words, int(2, 3)).join(" ")} ${String(index).padStart(4, "0")}`,
        exe_path: `/games/bench/${String(index).padStart(4, "0")}/Game.exe`,
        f95_url: `https://f95zone.to/threads/bench-${index}.${200000 + index}/`,
        version,
        latest_version: random() < 0.15 ? `0.${int(31, 40)}` : version,
        engine: pick(engines),
        developer: `Studio ${String(int(1, 150)).padStart(3, "0")}`,
        play_status: pick(statuses),
        tags: sample(tagPool, int(8, 20)).sort().join(", "),
        rating: (2.5 + random() * 2.5).toFixed(1),
        is_favorite: random() < 0.05,
        overview: Array.from({ length: int(80, 160) }, () => pick(words)).join(" ").toLowerCase(),
        screenshots: Array.from({ length: int(4, 10) }, (_, shot) => `https://attachments.f95zone.to/2026/0${int(1, 9)}/${200000 + index}_${shot}.jpg`),
        playtime_seconds: played ? int(600, 200000) : 0,
        last_played: played ? new Date(now - int(1, 8000) * 3600000).toISOString() : null,
        cover_image_path: `${COVER_ORIGIN}/cover/${id}-${width}x${height}.jpg`,
      };
    });
  };

  const makeSmartTabs = (count) => {
    const engines = ["Ren'Py", "Unity", "RPGM", "HTML", "Unreal Engine", "Wolf RPG", "QSP", "Others"];
    const statuses = ["Playing", "Completed", "Plan to Play", "Waiting For Update", "On Hold", "Not Started"];
    const tags = ["romance", "sandbox", "fantasy", "sci-fi", "animated", "harem", "3d romance", "2d fantasy"];
    const excluded = ["incest", "graphic violence", "voyeurism", "corruption"];
    return Array.from({ length: count }, (_, index) => ({
      name: `Smart ${String(index + 1).padStart(2, "0")}`,
      filterCollection: index % 5 === 0 ? "Favorites" : index % 7 === 0 ? "Updates available" : "All",
      filterStatuses: [statuses[index % statuses.length]],
      filterInstallState: index % 4 === 0 ? "installed" : "",
      filterMinRating: "",
      filterThreadStates: [],
      filterSources: index % 3 === 0 ? ["f95"] : [],
      filterEngines: [engines[index % engines.length]],
      filterTags: [tags[index % tags.length]],
      filterExcludedSources: [],
      filterExcludedEngines: [],
      filterExcludedTags: [excluded[index % excluded.length]],
      sortBy: index % 2 === 0 ? "rating" : "title",
      sortDir: index % 2 === 0 ? "desc" : "asc",
    }));
  };

  // --- Quick scroll: how often covers are missing, with and without small copies ---
  const measureQuickScroll = async () => {
    const files = await page.evaluate(async ({ avif }) => {
      const encode = async (canvas, type, quality) => new Uint8Array(await (await canvas.convertToBlob({ type, quality })).arrayBuffer());
      const toBase64 = (bytes) => {
        let binary = "";
        for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
        return btoa(binary);
      };
      // Fine noise under 75 % magenta: a large file that the screenshots can still recognize.
      const draw = (width, height) => {
        const small = new OffscreenCanvas(width / 4, height / 4);
        const pixels = new ImageData(width / 4, height / 4);
        for (let i = 0; i < pixels.data.length; i += 4) { pixels.data.fill((Math.imul(i, 2654435761) >>> 24), i, i + 3); pixels.data[i + 3] = 255; }
        small.getContext("2d").putImageData(pixels, 0, 0);
        const big = new OffscreenCanvas(width, height);
        const context = big.getContext("2d");
        context.drawImage(small, 0, 0, width, height);
        context.fillStyle = "rgba(255, 0, 255, 0.75)";
        context.fillRect(0, 0, width, height);
        return big;
      };
      const out = {};
      const add = async (name, type, bytes) => {
        const full = await createImageBitmap(new Blob([bytes], { type }));
        const copy = new OffscreenCanvas(640, Math.round(full.height * 640 / full.width));
        copy.getContext("2d").drawImage(full, 0, 0, copy.width, copy.height);
        out[name] = { type, size: `${full.width}x${full.height}`, original: toBase64(bytes), copy: toBase64(await encode(copy, "image/webp", 0.8)) };
      };
      await add("jpeg", "image/jpeg", await encode(draw(1920, 1080), "image/jpeg", 0.85));
      await add("png", "image/png", await encode(draw(2000, 3000), "image/png"));
      await add("avif", "image/avif", Uint8Array.from(atob(avif), char => char.charCodeAt(0)));
      return out;
    }, { avif: LARGE_AVIF });
    // Each game gets its own address of the same file, as a blob that the page
    // makes before the app starts. A Playwright route would send each file
    // through the debug connection, which slows the scroll itself.
    const seedLibrary = ({ type, data, copyData, count }) => {
      const blob = (text, kind) => new Blob([Uint8Array.from(atob(text), char => char.charCodeAt(0))], { type: kind });
      const original = blob(data, type);
      const copy = copyData ? blob(copyData, "image/webp") : null;
      localStorage.setItem("wlib-mock-settings", JSON.stringify({ collections: [], library_filter_presets: [] }));
      localStorage.setItem("wlib-mock-games", JSON.stringify(Array.from({ length: count }, (_, index) => ({
        id: index + 1, title: `Game ${String(index).padStart(4, "0")}`, exe_path: `/games/bench/${index}/Game.exe`, f95_url: "", version: "1.0", latest_version: "1.0",
        engine: "Unity", developer: "Studio", play_status: "Playing", tags: "", rating: "4.0",
        cover_image_path: URL.createObjectURL(original),
        ...(copy ? { cover_card_still_url: URL.createObjectURL(copy) } : {}),
      }))));
      localStorage.setItem("wlib-library-view-state", JSON.stringify({ layoutMode: "grid", sortBy: "title", sortDir: "asc", cardSize: 2, filterCollection: "All", isFiltersCollapsed: true }));
    };
    const scrollQuickly = () => page.evaluate(async ({ step, trips }) => {
      let scroller = document.querySelector(".library-cards").parentElement;
      while (!/(auto|scroll)/.test(getComputedStyle(scroller).overflowY)) scroller = scroller.parentElement;
      const gaps = [];
      let last = await new Promise(requestAnimationFrame);
      for (let trip = 0; trip < trips; trip++) {
        for (const direction of [1, -1]) {
          for (;;) {
            scroller.scrollTop += direction * step;
            const now = await new Promise(requestAnimationFrame);
            gaps.push(now - last);
            last = now;
            if (direction > 0 ? scroller.scrollTop >= scroller.scrollHeight - scroller.clientHeight - 2 : scroller.scrollTop <= 0) break;
          }
        }
      }
      return gaps;
    }, { step: QUICK_SCROLL_STEP, trips: QUICK_SCROLL_TRIPS });
    const openLibrary = async () => {
      await page.reload();
      await page.waitForFunction((count) => {
        const images = [...document.querySelectorAll(".library-cards .game-card img:not(.cover-anim)")];
        return images.length > count && images.every(img => img.getBoundingClientRect().top > innerHeight || (img.complete && img.naturalWidth > 0));
      }, 20, { timeout: 30000 });
      await page.waitForTimeout(700); // decode what is on screen
    };
    const session = await page.context().newCDPSession(page);
    await session.send("Page.enable");
    await page.evaluate(() => { delete window.pywebview; });
    const rows = {};
    try {
      for (const [name, file] of Object.entries(files)) {
        for (const copies of [false, true]) {
          const library = { type: file.type, data: file.original, copyData: copies ? file.copy : "", count: QUICK_SCROLL_GAMES };
          const { identifier } = await session.send("Page.addScriptToEvaluateOnNewDocument", { source: `(${seedLibrary})(${JSON.stringify(library)})` });
          // Slow frames first, without a recording: recording slows frames itself.
          await openLibrary();
          const gaps = (await scrollQuickly()).slice(2).sort((a, b) => a - b);
          // Then the recording, on a fresh page: the first picture shows all covers.
          await openLibrary();
          const pictures = [];
          const onFrame = ({ data, sessionId }) => { pictures.push(data); session.send("Page.screencastFrameAck", { sessionId }).catch(() => {}); };
          session.on("Page.screencastFrame", onFrame);
          await session.send("Page.startScreencast", { format: "jpeg", quality: 50, maxWidth: 400, maxHeight: 250, everyNthFrame: 1 });
          await page.waitForTimeout(200);
          await scrollQuickly();
          await session.send("Page.stopScreencast");
          session.off("Page.screencastFrame", onFrame);
          const shares = [];
          for (let i = 0; i < pictures.length; i += 40) {
            shares.push(...await page.evaluate(async (list) => {
              const out = [];
              for (const data of list) {
                const bitmap = await createImageBitmap(new Blob([Uint8Array.from(atob(data), char => char.charCodeAt(0))], { type: "image/jpeg" }));
                const context = new OffscreenCanvas(bitmap.width, bitmap.height).getContext("2d");
                context.drawImage(bitmap, 0, 0);
                const pixels = context.getImageData(0, 0, bitmap.width, bitmap.height).data;
                let magenta = 0;
                for (let at = 0; at < pixels.length; at += 4) if (pixels[at] > 150 && pixels[at + 2] > 150 && pixels[at + 1] < 120) magenta++;
                out.push(magenta / (pixels.length / 4));
              }
              return out;
            }, pictures.slice(i, i + 40)));
          }
          const full = shares[0] ?? 0;
          const key = `${name}_${copies ? "copies" : "originals"}`;
          // Without covers on the first picture, every share would look fine.
          if (full < 0.1 || shares.length < 10) failures.push(`quick_scroll ${key}: no usable recording`);
          rows[key] = {
            cover: file.size, file_bytes: Math.round((copies ? file.copy : file.original).length * 0.75), pictures: shares.length, full_share: Number(full.toFixed(2)),
            missing_percent: Math.round(100 * shares.filter(share => share < full * 0.75).length / Math.max(1, shares.length)),
            frames: gaps.length, slow_frames: gaps.filter(gap => gap > 25).length, worst_frame_ms: Math.round(gaps.at(-1) ?? 0),
          };
          await session.send("Page.removeScriptToEvaluateOnNewDocument", { identifier });
        }
      }
    } finally {
      await session.detach().catch(() => {});
    }
    return rows;
  };

  const results = {};
  const failures = [];
  const measureActions = async () => {
    // --- Cover images: drawn in the page once, served by the route per game ---
    const encoded = await page.evaluate(async ({ sizes, variants, seedValue }) => {
      let state = (seedValue * 7919) >>> 0;
      const random = () => { state = (Math.imul(state, 1664525) + 1013904223) >>> 0; return state / 4294967296; };
      const out = {};
      for (const [width, height] of sizes) {
        out[`${width}x${height}`] = [];
        for (let v = 0; v < variants; v++) {
          const smallW = Math.max(8, Math.floor(width / 12)), smallH = Math.max(8, Math.floor(height / 12));
          const small = new OffscreenCanvas(smallW, smallH);
          const pixels = new ImageData(smallW, smallH);
          for (let i = 0; i < pixels.data.length; i++) pixels.data[i] = (i & 3) === 3 ? 255 : Math.floor(random() * 256);
          small.getContext("2d").putImageData(pixels, 0, 0);
          const big = new OffscreenCanvas(width, height);
          const context = big.getContext("2d");
          context.imageSmoothingEnabled = true;
          context.imageSmoothingQuality = "high";
          context.drawImage(small, 0, 0, width, height);
          const blob = await big.convertToBlob({ type: "image/jpeg", quality: 0.85 });
          const bytes = new Uint8Array(await blob.arrayBuffer());
          let binary = "";
          for (let i = 0; i < bytes.length; i += 0x8000) binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
          out[`${width}x${height}`].push(btoa(binary));
        }
      }
      return out;
    }, { sizes: COVER_SIZES, variants: VARIANTS_PER_SIZE, seedValue: seed });
    const coverBytes = Object.fromEntries(Object.entries(encoded).map(([size, list]) => [size, list.map(b64 => Buffer.from(b64, "base64"))]));
    const coverMeans = Object.fromEntries(Object.entries(coverBytes).map(([size, list]) => [size, Math.round(list.reduce((sum, b) => sum + b.length, 0) / list.length)]));
    const coverRequests = new Set();
    await page.route(`${COVER_ORIGIN}/cover/**`, async (route) => {
      const match = /\/cover\/(\d+)-(\d+x\d+)\.jpg$/.exec(route.request().url());
      const list = match && coverBytes[match[2]];
      if (!list) return route.fulfill({ status: 404, body: "" });
      coverRequests.add(Number(match[1]));
      return route.fulfill({
        status: 200,
        contentType: "image/jpeg",
        headers: { "Cache-Control": "max-age=31536000, immutable", "Access-Control-Allow-Origin": "*" },
        body: list[Number(match[1]) % list.length],
      });
    });

    // --- Page helpers, installed before the app starts ---
    await page.addInitScript(() => {
      const bench = window.__wlibBenchRuntime = { longTasks: [], firstCardAt: null, firstCardCount: 0 };
      try {
        new PerformanceObserver(list => { for (const entry of list.getEntries()) bench.longTasks.push([entry.startTime, entry.duration]); })
          .observe({ type: "longtask", buffered: true });
      } catch { bench.longTasks = null; }
      const watchCards = () => {
        const observer = new MutationObserver(() => {
          const count = document.querySelectorAll(".game-card, .game-row").length;
          if (!count) return;
          bench.firstCardAt = performance.now();
          bench.firstCardCount = count;
          observer.disconnect();
        });
        observer.observe(document.documentElement, { childList: true, subtree: true });
      };
      if (document.documentElement) watchCards(); else document.addEventListener("readystatechange", watchCards, { once: true });
      const frame = () => new Promise(resolve => requestAnimationFrame(() => resolve()));
      const tick = () => new Promise(resolve => { const channel = new MessageChannel(); channel.port1.onmessage = () => resolve(); channel.port2.postMessage(0); });
      // Time from the action until the frame after the expected change is painted.
      bench.measure = async (action, done, timeoutMs = 15000) => {
        const start = performance.now();
        await action();
        while (!done()) {
          if (performance.now() - start > timeoutMs) return { failed: "expected result did not appear", start, end: performance.now() };
          await tick();
        }
        await frame();
        await frame();
        return { ms: performance.now() - start, start, end: performance.now() };
      };
      bench.longTasksBetween = (start, end) => (bench.longTasks || []).filter(([at]) => at >= start && at <= end);
      bench.resources = () => ({
        rendered_cards: document.querySelectorAll(".game-card, .game-row").length,
        dom_nodes: document.getElementsByTagName("*").length,
        js_heap_mb: performance.memory ? Math.round(performance.memory.usedJSHeapSize / 1e6) : null,
      });
      bench.frames = async (count) => { for (let i = 0; i < count; i++) await frame(); };
      // The library keeps only the cards near the screen, so the checks read
      // the selection count from the bulk bar, not from the cards.
      bench.selectedCount = () => Number(/\d+/.exec(document.querySelector(".bulk-count")?.textContent || "0")?.[0] || 0);
      bench.cardIds = () => [...document.querySelectorAll(".game-card, .game-row")].map(card => card.getAttribute("data-game-id"));
      bench.scroller = () => {
        let element = document.querySelector(".library-cards, .library-table")?.parentElement ?? null;
        while (element && !/(auto|scroll)/.test(getComputedStyle(element).overflowY)) element = element.parentElement;
        return element ?? document.scrollingElement;
      };
    });

    // --- Load the generated library ---
    const games = makeGames(gameCount, seed);
    const smartTabs = makeSmartTabs(smartTabCount);
    const firstTitle = [...games].sort((a, b) => a.title.localeCompare(b.title))[0].title;
    await page.evaluate(({ games, smartTabs }) => {
      delete window.pywebview;
      localStorage.setItem("wlib-mock-games", JSON.stringify(games));
      localStorage.setItem("wlib-mock-settings", JSON.stringify({ collections: [], library_filter_presets: smartTabs }));
      localStorage.setItem("wlib-library-view-state", JSON.stringify({ layoutMode: "grid", sortBy: "title", sortDir: "asc", cardSize: 2, filterCollection: "All", isFiltersCollapsed: true }));
    }, { games, smartTabs });
    // A goto to the same URL only changes the hash; the reload runs the init script.
    await page.goto(libraryUrl.toString());
    await page.reload();
    await page.waitForFunction(() => !!window.__wlibBenchRuntime && window.__wlibBenchRuntime.firstCardAt !== null, null, { timeout: 60000 });
    // Covers near the screen load lazily; wait until those have decoded.
    const coversVisibleAt = await page.evaluate(async () => {
      const deadline = performance.now() + 30000;
      const visible = () => [...document.querySelectorAll(".game-card img:not(.cover-anim)")].filter(img => {
        const box = img.getBoundingClientRect();
        return box.bottom > 0 && box.top < innerHeight;
      });
      while (performance.now() < deadline) {
        const images = visible();
        if (images.length && images.every(img => img.complete && img.naturalWidth > 0)) break;
        await new Promise(resolve => setTimeout(resolve, 20));
      }
      return performance.now();
    });
    const firstRender = await page.evaluate(() => {
      const bench = window.__wlibBenchRuntime;
      return { first_card_ms: bench.firstCardAt, first_card_count: bench.firstCardCount, long_tasks_ms: bench.longTasksBetween(0, bench.firstCardAt).map(([, d]) => Math.round(d)) };
    });
    results.first_render = {
      first_card_ms: Math.round(firstRender.first_card_ms),
      covers_on_screen_loaded_ms: Math.round(coversVisibleAt),
      long_tasks_ms: firstRender.long_tasks_ms,
      ...(await page.evaluate(() => window.__wlibBenchRuntime.resources())),
    };

    // --- Scroll to the end, one screen height at a time ---
    // The library order for "title, ascending": trimmed lower-case titles,
    // compared with numeric collation, then the game id (see sortGames).
    const sortedIds = await page.evaluate((list) => list
      .map(game => ({ id: game.id, key: String(game.title ?? "").trim().toLowerCase() }))
      .sort((a, b) => a.key.localeCompare(b.key, undefined, { numeric: true }) || a.id - b.id)
      .map(game => game.id), games.map(({ id, title }) => ({ id, title })));
    const scroll = await page.evaluate(async () => {
      const bench = window.__wlibBenchRuntime;
      const steps = [];
      const scroller = bench.scroller();
      const start = performance.now();
      let maxCards = 0, maxNodes = 0;
      for (let i = 0; i < 2000; i++) {
        const end = scroller.scrollHeight - scroller.clientHeight;
        if (scroller.scrollTop >= end - 1) break;
        const target = Math.min(end, scroller.scrollTop + scroller.clientHeight);
        const before = bench.cardIds().join();
        // The page updates in the scroll event, so a step is done two frames later.
        const result = await bench.measure(
          () => { scroller.scrollTop = target; scroller.dispatchEvent(new Event("scroll")); },
          () => true,
        );
        const now = bench.resources();
        maxCards = Math.max(maxCards, now.rendered_cards);
        maxNodes = Math.max(maxNodes, now.dom_nodes);
        steps.push({ cards: now.rendered_cards, changed: bench.cardIds().join() !== before, ms: Math.round(result.ms) });
      }
      const end = performance.now();
      return { steps, max_cards: maxCards, max_nodes: maxNodes, long_tasks_ms: bench.longTasksBetween(start, end).map(([, d]) => Math.round(d)) };
    });
    const stepTimes = scroll.steps.map(step => step.ms).sort((a, b) => a - b);
    results.scroll_to_end = {
      steps: scroll.steps.length,
      step_median_ms: stepTimes[Math.floor(stepTimes.length / 2)] ?? 0,
      step_max_ms: stepTimes.at(-1) ?? 0,
      total_ms: stepTimes.reduce((sum, ms) => sum + ms, 0),
      max_rendered_cards: scroll.max_cards,
      max_dom_nodes: scroll.max_nodes,
      long_tasks_count: scroll.long_tasks_ms.length,
      long_tasks_total_ms: scroll.long_tasks_ms.reduce((sum, d) => sum + d, 0),
      long_tasks_max_ms: Math.max(0, ...scroll.long_tasks_ms),
      ...(await page.evaluate(() => window.__wlibBenchRuntime.resources())),
    };
    const lastShown = await page.evaluate(id => !!document.querySelector(`[data-game-id="${id}"]`), sortedIds.at(-1));
    if (!lastShown) failures.push("scroll_to_end: the last game is not in the page at the end");

    // --- Actions. The library keeps only the cards near the screen, so runs
    // start at a known place: the end of the library (search, sort, layout,
    // card size) or the top (selection, refresh). Moving there is not timed.
    const scrollTo = (place) => page.evaluate(async (place) => {
      const bench = window.__wlibBenchRuntime;
      const scroller = bench.scroller();
      scroller.scrollTop = place === "end" ? scroller.scrollHeight : 0;
      scroller.dispatchEvent(new Event("scroll"));
      await bench.frames(3);
    }, place);
    // Scroll down from the top until the game's card is in the page.
    const scrollToGame = (id) => page.evaluate(async (id) => {
      const bench = window.__wlibBenchRuntime;
      const scroller = bench.scroller();
      const selector = `[data-game-id="${id}"]`;
      for (let i = 0; i < 2000 && !document.querySelector(selector); i++) {
        if (scroller.scrollTop >= scroller.scrollHeight - scroller.clientHeight - 1) break;
        scroller.scrollTop += scroller.clientHeight / 2;
        scroller.dispatchEvent(new Event("scroll"));
        await bench.frames(2);
      }
      document.querySelector(selector)?.scrollIntoView({ block: "center" });
      await bench.frames(3);
      return !!document.querySelector(selector);
    }, id);
    const measureOnce = (actionId, args = {}) => page.evaluate(async ({ actionId, args }) => {
      const bench = window.__wlibBenchRuntime;
      const cards = () => [...document.querySelectorAll(".game-card, .game-row")];
      const checked = () => bench.selectedCount();
      // Layout, sort order and card size are items in the View menu. The menu
      // opens before the timer starts, so only the item click is measured.
      const viewItem = async (group, pick) => {
        document.querySelector('button[aria-label^="View: "]').click();
        await bench.frames(2);
        const menu = document.querySelector('[role="menu"][aria-label="View options"]');
        const section = [...menu.querySelectorAll('[role="group"]')]
          .find(element => document.getElementById(element.getAttribute("aria-labelledby"))?.textContent.trim() === group);
        const items = [...section.querySelectorAll('[role="menuitemradio"]')];
        return typeof pick === "string" ? items.find(item => itemName(item) === pick) : pick(items);
      };
      // Card size buttons show a short text ("L") and keep the full name in aria-label.
      const itemName = item => (item.getAttribute("aria-label") ?? item.textContent).trim();
      const unchecked = items => items.find(item => item.getAttribute("aria-checked") !== "true");
      const search = document.querySelector('input[aria-label="Search games"]');
      const setSearch = value => { search.value = value; search.dispatchEvent(new Event("input", { bubbles: true })); };
      const click = (element, init) => element.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, ...init }));
      const actions = {
        search_narrow: () => bench.measure(() => setSearch(args.query), () => cards().length === args.expected),
        search_clear: () => bench.measure(() => setSearch(""), () => cards().length > args.narrowed),
        reverse_sort: async () => {
          const first = cards()[0]?.getAttribute("data-game-id");
          // The direction switch is the two order buttons at the top of "Sort by".
          const item = await viewItem("Sort by", items => unchecked(items.filter(entry => entry.matches(".view-menu-seg-btn--order"))));
          return bench.measure(() => item.click(), () => cards()[0]?.getAttribute("data-game-id") !== first);
        },
        card_size: async () => {
          const columns = getComputedStyle(document.querySelector(".library-cards")).gridTemplateColumns;
          // Switch between Medium and Large, as the slider did between 2 and 3.
          const item = await viewItem("Card size", items => items.find(entry => itemName(entry) === "Large" && entry.getAttribute("aria-checked") !== "true") ?? items.find(entry => itemName(entry) === "Medium"));
          return bench.measure(
            () => item.click(),
            () => getComputedStyle(document.querySelector(".library-cards")).gridTemplateColumns !== columns,
          );
        },
        ctrl_click_first: () => bench.measure(() => click(cards()[3], { ctrlKey: true }), () => checked() === 1),
        ctrl_click_second: () => bench.measure(() => click(cards()[5], { ctrlKey: true }), () => checked() === 2),
        shift_click_range: () => bench.measure(() => click(document.querySelector(`[data-game-id="${args.targetId}"]`), { shiftKey: true }), () => checked() === args.expected),
        clear_selection: () => bench.measure(() => document.body.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true })), () => checked() === 0),
        grid_to_list: async () => {
          const item = await viewItem("Layout", "List");
          return bench.measure(() => item.click(), () => document.querySelector(".game-row") !== null && document.querySelector(".game-card") === null);
        },
        list_to_grid: async () => {
          const item = await viewItem("Layout", "Grid");
          return bench.measure(() => item.click(), () => document.querySelector(".game-card") !== null && document.querySelector(".game-row") === null);
        },
        refresh: () => {
          const stored = JSON.parse(localStorage.getItem("wlib-mock-games"));
          const marker = `AAAA Refreshed ${Math.round(performance.now())}`;
          stored[0].title = marker;
          localStorage.setItem("wlib-mock-games", JSON.stringify(stored));
          return bench.measure(() => window.dispatchEvent(new Event("wlib-refresh-library")), () => (cards()[0]?.textContent || "").includes(marker));
        },
        smart_tab_switch: () => {
          const target = document.querySelector(`[data-collection-tab][data-collection-kind="${args.kind}"][data-collection="${args.name}"]`);
          const before = cards()[0]?.getAttribute("data-game-id") ?? "";
          return bench.measure(
            () => target.click(),
            () => target.getAttribute("aria-selected") === "true" && (cards()[0]?.getAttribute("data-game-id") ?? "") !== before,
          );
        },
        // Only used to check that a wrong expected result is reported as failed.
        self_check: () => bench.measure(() => {}, () => false, 300),
      };
      const before = bench.resources().rendered_cards;
      const outcome = await actions[actionId]();
      return { ms: outcome.ms, failed: outcome.failed, cards_in_page: before, long_tasks_ms: bench.longTasksBetween(outcome.start, outcome.end).map(([, d]) => Math.round(d)) };
    }, { actionId, args });
    const runs = {};
    const record = (name, run) => { (runs[name] ||= []).push(run); };

    const selfCheck = await measureOnce("self_check");
    if (!selfCheck.failed) failures.push("self_check: a wrong expected result was not reported");

    // The page is at the end after the scroll test.
    for (let i = 0; i < REPEATS; i++) record("card_size", await measureOnce("card_size"));
    const rangeEnd = Math.min(400, gameCount - 1);
    for (let i = 0; i < REPEATS; i++) {
      await scrollTo("top");
      record("ctrl_click_first", await measureOnce("ctrl_click_first"));
      record("ctrl_click_second", await measureOnce("ctrl_click_second"));
      // Games 5..rangeEnd plus game 3, which stays selected.
      if (!(await scrollToGame(sortedIds[rangeEnd]))) failures.push("shift_click_range: target game not found");
      record("shift_click_range", await measureOnce("shift_click_range", { targetId: sortedIds[rangeEnd], expected: rangeEnd - 5 + 2 }));
      record("clear_selection", await measureOnce("clear_selection"));
    }
    for (let i = 0; i < REPEATS; i++) {
      await scrollTo("top");
      record("refresh", await measureOnce("refresh"));
    }
    // A unique 4-digit number from one title.
    const searchQuery = games[Math.floor(games.length / 2)].title.split(" ").at(-1);
    const searchExpected = games.filter(game => game.title.toLowerCase().includes(searchQuery.toLowerCase())).length;
    for (let i = 0; i < REPEATS; i++) {
      await scrollTo("end");
      record("search", await measureOnce("search_narrow", { query: searchQuery, expected: searchExpected }));
      record("search_clear", await measureOnce("search_clear", { narrowed: searchExpected }));
    }
    for (let i = 0; i < REPEATS; i++) {
      await scrollTo("end");
      record("reverse_sort", await measureOnce("reverse_sort"));
    }
    for (let i = 0; i < REPEATS; i++) {
      await scrollTo("end");
      record("grid_to_list", await measureOnce("grid_to_list"));
      await scrollTo("end");
      record("list_to_grid", await measureOnce("list_to_grid"));
    }
    if (smartTabCount > 0) {
      const targetTab = await page.evaluate(() => {
        const tabs = [...document.querySelectorAll('[data-collection-tab][data-collection-kind="smart"]')];
        const nonEmpty = tabs.find(el => Number(el.querySelector(".collection-count")?.textContent || "0") > 0);
        return nonEmpty ? nonEmpty.dataset.collection : "";
      });
      if (targetTab) {
        for (let i = 0; i < REPEATS; i++) {
          await scrollTo("top");
          record("smart_tab_open", await measureOnce("smart_tab_switch", { kind: "smart", name: targetTab }));
          record("smart_tab_all", await measureOnce("smart_tab_switch", { kind: "manual", name: "" }));
        }
      }
    }
    for (const [name, list] of Object.entries(runs)) {
      const failed = list.find(run => run.failed);
      if (failed) {
        failures.push(name);
        results[name] = { failed: failed.failed, cards_in_page: failed.cards_in_page };
        continue;
      }
      const times = list.map(run => Math.round(run.ms));
      const sorted = [...times].sort((a, b) => a - b);
      results[name] = {
        median_ms: sorted[Math.floor(sorted.length / 2)],
        runs_ms: times,
        cards_in_page: Math.max(...list.map(run => run.cards_in_page)),
        long_tasks_max_ms: Math.max(0, ...list.flatMap(run => run.long_tasks_ms)),
      };
    }
    results.covers = { requests: coverRequests.size, mean_bytes_by_size: coverMeans };
  };

  try {
    // A window that Playwright only attached to (Qt WebEngine) keeps its own size.
    if (previousViewport) await page.setViewportSize(VIEWPORT);
    if (!coversOnly) await measureActions();
    results.quick_scroll = await measureQuickScroll();
  } finally {
    await page.unroute(`${COVER_ORIGIN}/cover/**`).catch(() => {});
    await page.evaluate(entries => {
      for (const [key, value] of Object.entries(entries)) {
        if (value === null) localStorage.removeItem(key); else localStorage.setItem(key, value);
      }
    }, previousStorage).catch(() => {});
    if (previousViewport) await page.setViewportSize(previousViewport).catch(() => {});
  }

  const report = {
    tool: "frontend",
    games: gameCount,
    smart_tabs: smartTabCount,
    seed,
    date: new Date().toISOString(),
    commit,
    browser: await page.evaluate(() => navigator.userAgent),
    viewport: previousViewport ? VIEWPORT : await page.evaluate(() => ({ width: innerWidth, height: innerHeight })),
    failures,
    results,
  };
  const lines = [`wLib frontend benchmark: ${gameCount} games, ${smartTabCount} smart tabs, seed ${seed}, commit ${commit || "?"}`, "-".repeat(72)];
  for (const [name, value] of Object.entries(results)) {
    if (name === "scroll_to_end") {
      lines.push(`${name.padEnd(22)} ${value.steps} steps, median ${value.step_median_ms} ms, max ${value.step_max_ms} ms; at the end ${value.rendered_cards} cards, ${value.dom_nodes} nodes, heap ${value.js_heap_mb} MB; most ${value.max_rendered_cards} cards, ${value.max_dom_nodes} nodes; long tasks ${value.long_tasks_count} (max ${value.long_tasks_max_ms} ms)`);
    } else if (name === "first_render") {
      lines.push(`${name.padEnd(22)} first card ${value.first_card_ms} ms, covers on screen ${value.covers_on_screen_loaded_ms} ms, ${value.rendered_cards} cards, ${value.dom_nodes} nodes, heap ${value.js_heap_mb} MB`);
    } else if (name === "covers") {
      lines.push(`${name.padEnd(22)} ${value.requests} requests, mean bytes ${JSON.stringify(value.mean_bytes_by_size)}`);
    } else if (name === "quick_scroll") {
      for (const [key, row] of Object.entries(value)) {
        lines.push(`quick ${key.padEnd(16)} ${row.cover}, covers missing ${String(row.missing_percent).padStart(3)} % of ${row.pictures} pictures, slow frames ${row.slow_frames} of ${row.frames} (worst ${row.worst_frame_ms} ms)`);
      }
    } else if (value.failed) {
      lines.push(`${name.padEnd(22)} FAILED: ${value.failed}`);
    } else {
      lines.push(`${name.padEnd(22)} median ${String(value.median_ms).padStart(5)} ms  runs ${value.runs_ms.join("/")}  (${value.cards_in_page} cards in page, longest task ${value.long_tasks_max_ms} ms)`);
    }
  }
  lines.push("-".repeat(72));
  // run-code returns the JSON report; the table goes to the page console
  // (`playwright-cli console info`), and the report stays on window.__wlibBench.
  await page.evaluate(({ value, table }) => { window.__wlibBench = value; console.info(table); }, { value: report, table: lines.join("\n") });
  return report;
}
