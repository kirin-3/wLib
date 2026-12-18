// SPDX-License-Identifier: GPL-3.0-or-later
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  ONBOARDING_STEPS,
  SCOPE_LABEL,
  catalogStepCopy,
  compactRailFor,
  createOnboardingController,
  extensionRequestAllowed,
  lcThreadsState,
  libraryActions,
  nextStep,
  normalizeStep,
  prevStep,
  railStepStates,
  sitesScope,
  stepAnnouncement,
  stepNumber,
  type OnboardingApiClient,
} from "./onboarding.ts";
import { siteSwitches } from "./sourceSites.ts";
import type { OnboardingStepId } from "../services/api";

const PROVIDERS = [
  { id: "f95", display_name: "F95Zone" },
  { id: "lc", display_name: "LewdCorner" },
  { id: "dlsite", display_name: "DLsite" },
  { id: "vndb", display_name: "VNDB" },
  { id: "ryuugames", display_name: "Ryuugames" },
  { id: "steam", display_name: "Steam" },
  { id: "itch", display_name: "itch.io" },
  { id: "animesharing", display_name: "Anime-Sharing" },
];

test("setup has three steps in a fixed order", () => {
  assert.deepEqual(
    ONBOARDING_STEPS.map((step) => [step.id, step.label]),
    [
      ["welcome", "Welcome"],
      ["catalog", "Information sources"],
      ["import", "Build your library"],
    ],
  );
});

test("normalizeStep maps every six-step id to its new step", () => {
  const cases: Array<[unknown, OnboardingStepId]> = [
    ["welcome", "welcome"],
    ["catalog", "catalog"],
    ["lc", "catalog"],
    ["import", "import"],
    ["extension", "import"],
    ["done", "import"],
    [" CATALOG ", "catalog"],
    ["", "welcome"],
    ["unknown", "welcome"],
    ["toString", "welcome"],
    [null, "welcome"],
    [42, "welcome"],
  ];
  for (const [input, expected] of cases) assert.equal(normalizeStep(input), expected, String(input));
});

test("nextStep and prevStep move one step and stop at the ends", () => {
  assert.equal(prevStep("welcome"), null);
  assert.equal(nextStep("welcome"), "catalog");
  assert.equal(nextStep("catalog"), "import");
  assert.equal(nextStep("import"), null);
  assert.equal(prevStep("import"), "catalog");
  assert.equal(prevStep("catalog"), "welcome");
});

test("announcements say Step n of 3 and the step title", () => {
  assert.equal(stepNumber("import"), 3);
  assert.equal(stepAnnouncement("welcome"), "Step 1 of 3, Welcome");
  assert.equal(stepAnnouncement("catalog"), "Step 2 of 3, Information sources");
  assert.equal(stepAnnouncement("import"), "Step 3 of 3, Build your library");
});

test("the rail marks passed steps done and later ones not started", () => {
  assert.deepEqual(
    railStepStates("catalog").map((item) => [item.id, item.state, item.srLabel]),
    [
      ["welcome", "done", "Welcome, done"],
      ["catalog", "current", "Information sources"],
      ["import", "upcoming", "Build your library, not started"],
    ],
  );
});

test("all eight site switches show, in provider order, each with its line", () => {
  const switches = siteSwitches([...PROVIDERS].reverse());
  assert.deepEqual(
    switches.map((item) => item.label),
    ["F95Zone", "LewdCorner", "DLsite", "VNDB", "Ryuugames", "Steam", "itch.io", "Anime-Sharing"],
  );
  for (const item of switches) assert.ok(item.help.length > 0, item.id);
  assert.equal(
    switches.find((item) => item.id === "steam")?.help,
    "Titles, covers, descriptions and ratings of Steam games.",
  );
});

test("scope indicators name shared and device settings", () => {
  assert.equal(sitesScope(false), "shared");
  assert.equal(sitesScope(true), "device");
  assert.equal(SCOPE_LABEL.shared, "All your devices");
  assert.equal(SCOPE_LABEL.device, "This device");
});

test("Find LewdCorner threads depends only on LewdCorner, and notes the catalog", () => {
  const on = lcThreadsState(true, true);
  assert.equal(on.disabled, false);
  assert.equal(on.catalogNote, "");
  const lcOff = lcThreadsState(false, true);
  assert.equal(lcOff.disabled, true);
  assert.match(lcOff.help, /Turn on LewdCorner/);
  const catalogOff = lcThreadsState(true, false);
  assert.equal(catalogOff.disabled, false);
  assert.match(catalogOff.catalogNote, /does not suggest LewdCorner threads/);
});

test("catalog copy names the deletion only with a local copy", () => {
  assert.match(catalogStepCopy(true, true).help, /deletes its local catalog copy/);
  assert.match(catalogStepCopy(true, false).help, /does not download it/);
  assert.equal(catalogStepCopy(false, false).tone, "muted");
});

test("library actions keep local choices without the catalog", () => {
  const off = libraryActions({ catalogEnabled: false });
  assert.deepEqual(
    off.map((action) => [action.id, action.available]),
    [
      ["scan", true],
      ["add", true],
      ["external", true],
      ["discover", false],
      ["empty", true],
    ],
  );
  assert.match(off.find((action) => action.id === "discover")?.note ?? "", /Turn on the game catalog/);
  const on = libraryActions({ catalogEnabled: true });
  assert.equal(on.find((action) => action.id === "discover")?.available, true);
  assert.deepEqual(on.find((action) => action.id === "external")?.target, {
    path: "/import-export",
    query: { from: "setup" },
    hash: "#external",
  });
});

test("large text reaches the compact rail sooner", () => {
  // 1024 CSS px: wide rail at the default 16 px, compact at Extra large (20 px).
  assert.equal(compactRailFor(1024, 16, false), false);
  assert.equal(compactRailFor(1024, 20, false), true);
  assert.equal(compactRailFor(1000, 16, true), true);
  assert.equal(compactRailFor(1100, 0, false), false);
});

test("a queued extension request runs while one of its sites is on", () => {
  const request = { title: "Game", sites: ["f95"], run: () => {} };
  assert.equal(extensionRequestAllowed(request, []), true);
  assert.equal(extensionRequestAllowed(request, ["f95"]), false);
  assert.equal(extensionRequestAllowed({ ...request, sites: ["f95", "lc"] }, ["f95"]), true);
  assert.equal(extensionRequestAllowed({ ...request, sites: [] }, ["f95", "lc"]), true);
});

// ---------------------------------------------------------------------------
// Controller

interface FakeClient extends OnboardingApiClient {
  calls: string[];
  finishFails: number;
  releaseFails: number;
  settings: Record<string, unknown>;
}

function fakeClient(state: Record<string, unknown> = { success: true, status: "", step: "", profile: "fresh" }): FakeClient {
  const client: FakeClient = {
    calls: [],
    finishFails: 0,
    releaseFails: 0,
    settings: { catalog_enabled: true, sources_off: [], providers: PROVIDERS },
    getOnboardingState: async () => {
      client.calls.push("state");
      return state;
    },
    setOnboardingStep: async (step) => {
      client.calls.push(`step:${step}`);
      return { success: true, step };
    },
    finishOnboarding: async (status) => {
      client.calls.push(`finish:${status}`);
      if (client.finishFails > 0) {
        client.finishFails--;
        return { success: false, error: "database is locked" };
      }
      return { success: true, status };
    },
    releaseCatalogHold: async () => {
      client.calls.push("release");
      if (client.releaseFails > 0) {
        client.releaseFails--;
        return { success: false, error: "locked" };
      }
      return { success: true, released: true, started: true };
    },
    dismissOnboardingIntro: async () => {
      client.calls.push("dismiss");
      return { success: true };
    },
    getSettings: async () => client.settings,
    getCatalogStatus: async () => ({ success: true, enabled: true, installed: false }),
  };
  return client;
}

test("a fresh profile opens on Welcome and stores the step at once", async () => {
  const client = fakeClient();
  const controller = createOnboardingController(client);
  assert.equal(await controller.start(), true);
  assert.equal(controller.open.value, true);
  assert.equal(controller.step.value, "welcome");
  assert.deepEqual(client.calls, ["state", "step:welcome"]);
  assert.equal(controller.providers.value.length, 8);
});

test("an old session resumes at the mapped step", async () => {
  const controller = createOnboardingController(
    fakeClient({ success: true, status: "", step: "import", profile: "pending" }),
  );
  assert.equal(await controller.start(), true);
  assert.equal(controller.step.value, "import");
});

test("existing and finished profiles get only the introduction", async () => {
  for (const profile of ["existing", "finished"]) {
    const client = fakeClient({ success: true, status: "", step: "", profile, intro: true });
    const controller = createOnboardingController(client);
    assert.equal(await controller.start(), false);
    assert.equal(controller.open.value, false);
    assert.equal(controller.introVisible.value, true);
    assert.equal(await controller.dismissIntro(), true);
    assert.equal(controller.introVisible.value, false);
    assert.ok(client.calls.includes("dismiss"));
  }
});

test("Next from Information sources waits for saves, then releases the hold", async () => {
  const client = fakeClient();
  const controller = createOnboardingController(client);
  await controller.start();
  await controller.next();
  let resolveSave: (ok: boolean) => void = () => {};
  void controller.trackSave("Local only", () => new Promise<boolean>((resolve) => (resolveSave = resolve)));
  const moving = controller.next();
  await Promise.resolve();
  assert.equal(client.calls.includes("release"), false);
  resolveSave(true);
  assert.equal(await moving, true);
  assert.equal(controller.step.value, "import");
  assert.deepEqual(client.calls.slice(-2), ["step:import", "release"]);
});

test("a failed save keeps setup on the step; Retry saves, then moves on", async () => {
  const client = fakeClient();
  const controller = createOnboardingController(client);
  await controller.start();
  await controller.next();
  let attempts = 0;
  await controller.trackSave("Local only", async () => ++attempts > 1);
  assert.equal(await controller.next(), false);
  assert.equal(controller.step.value, "catalog");
  assert.match(controller.actionError.value, /Local only was not saved/);
  assert.equal(client.calls.includes("release"), false);
  await controller.retry();
  assert.equal(attempts, 2);
  assert.equal(controller.step.value, "import");
  assert.equal(controller.actionError.value, "");
});

test("a failed Skip save keeps setup open and nothing is released", async () => {
  const client = fakeClient();
  const controller = createOnboardingController(client);
  await controller.start();
  let attempts = 0;
  await controller.trackSave("Local only", async () => ++attempts > 1);
  assert.equal(await controller.skip(), false);
  assert.equal(controller.open.value, true);
  assert.equal(client.calls.some((call) => call.startsWith("finish")), false);
  // The save works on retry, then Skip runs.
  const closed = await controller.retry();
  assert.deepEqual(closed, { action: null });
  assert.equal(controller.open.value, false);
  assert.ok(client.calls.includes("finish:skipped"));
});

test("a library action stores completion first, and a failure retries without a second hand-off", async () => {
  const client = fakeClient({ success: true, status: "", step: "import", profile: "pending" });
  client.finishFails = 1;
  const controller = createOnboardingController(client);
  await controller.start();
  const scan = libraryActions({ catalogEnabled: true })[0]!;
  assert.equal(await controller.chooseLibraryAction(scan), null);
  assert.equal(controller.open.value, true);
  assert.match(controller.actionError.value, /could not be saved/);
  const closed = await controller.retry();
  assert.equal(closed?.action?.id, "scan");
  assert.equal(controller.open.value, false);
  assert.deepEqual(
    client.calls.filter((call) => call.startsWith("finish")),
    ["finish:done", "finish:done"],
  );
  // Closed: a second choice does nothing.
  assert.equal(await controller.chooseLibraryAction(scan), null);
});

test("an unavailable action cannot end setup", async () => {
  const client = fakeClient({ success: true, status: "", step: "import", profile: "pending" });
  const controller = createOnboardingController(client);
  await controller.start();
  const discover = libraryActions({ catalogEnabled: false }).find((action) => action.id === "discover")!;
  assert.equal(await controller.chooseLibraryAction(discover), null);
  assert.equal(controller.open.value, true);
});

test("Back goes one step back and stops on Welcome", async () => {
  const client = fakeClient({ success: true, status: "", step: "import", profile: "pending" });
  const controller = createOnboardingController(client);
  await controller.start();
  assert.equal(await controller.back(), true);
  assert.equal(controller.step.value, "catalog");
  assert.equal(controller.direction.value, "backward");
  assert.equal(await controller.back(), true);
  assert.equal(await controller.back(), false);
  assert.equal(controller.step.value, "welcome");
  assert.equal(controller.open.value, true);
});

test("replay saves no step, no completion and no release", async () => {
  const client = fakeClient();
  const controller = createOnboardingController(client);
  await controller.replay();
  await controller.next();
  await controller.next();
  const empty = libraryActions({ catalogEnabled: true }).find((action) => action.id === "empty")!;
  assert.equal((await controller.chooseLibraryAction(empty))?.id, "empty");
  assert.deepEqual(client.calls, []);
});

test("queued extension requests run in arrival order and recheck sites", async () => {
  const client = fakeClient();
  const controller = createOnboardingController(client);
  const ran: string[] = [];
  const dropped: string[] = [];
  controller.enqueueExtensionRequest({ title: "First", sites: ["f95"], run: () => void ran.push("First") });
  controller.enqueueExtensionRequest({ title: "Second", sites: ["dlsite"], run: () => void ran.push("Second") });
  controller.enqueueExtensionRequest({ title: "Third", sites: [], run: () => void ran.push("Third") });
  // DLsite was turned off during setup.
  client.settings = { ...client.settings, effective_sources_off: ["dlsite"] };
  await controller.drainExtensionRequests((request) => dropped.push(request.title));
  assert.deepEqual(ran, ["First", "Third"]);
  assert.deepEqual(dropped, ["Second"]);
  assert.equal(controller.pendingExtensionRequests.length, 0);
});

test("rapid provider changes update the same saved list in order", async () => {
  const controller = createOnboardingController(fakeClient());
  const turnOff = (id: string) => controller.trackSave(id, async () => {
    const next = [...controller.sitesOff.value, id];
    await Promise.resolve();
    controller.sitesOff.value = next;
    return true;
  });
  await Promise.all([turnOff("lc"), turnOff("dlsite")]);
  assert.deepEqual(controller.sitesOff.value, ["lc", "dlsite"]);
});

test("a second save failure cannot hide an unsaved Local only choice", async () => {
  const client = fakeClient();
  const controller = createOnboardingController(client);
  await controller.start();
  await controller.next();
  let localAttempts = 0;
  let siteAttempts = 0;
  await controller.trackSave("Local only", async () => ++localAttempts > 2);
  await controller.trackSave("Steam", async () => ++siteAttempts > 1);
  assert.equal(await controller.next(), false);
  await controller.retry();
  assert.equal(client.calls.includes("release"), false);
  await controller.retry();
  assert.equal(controller.step.value, "import");
  assert.equal(localAttempts, 3);
  assert.equal(siteAttempts, 2);
});

test("a failed step write keeps the hold and permits a retry", async () => {
  const client = fakeClient();
  const controller = createOnboardingController(client);
  await controller.start();
  await controller.next();
  const save = client.setOnboardingStep;
  client.setOnboardingStep = async () => ({ success: false });
  assert.equal(await controller.next(), false);
  assert.equal(controller.step.value, "catalog");
  assert.equal(client.calls.includes("release"), false);
  client.setOnboardingStep = save;
  await controller.retry();
  assert.equal(controller.step.value, "import");
});

test("the introduction remains dismissible if saving fails", async () => {
  const client = fakeClient({ success: true, profile: "existing", intro: true });
  const controller = createOnboardingController(client);
  await controller.start();
  client.dismissOnboardingIntro = async () => ({ success: false });
  assert.equal(await controller.dismissIntro(), false);
  assert.equal(controller.introVisible.value, true);
});
