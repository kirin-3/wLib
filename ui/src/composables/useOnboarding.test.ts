// SPDX-License-Identifier: GPL-3.0-or-later
// Double presses and slow backend answers in the setup controller.
import assert from "node:assert/strict";
import { test } from "node:test";
import { createOnboardingController, libraryActions, type OnboardingApiClient } from "../utils/onboarding.ts";
import type { OnboardingFinishStatus, OnboardingStateResponse, OnboardingStepId } from "../services/api.ts";

function makeMockClient(initial: OnboardingStateResponse = { success: true, status: "", step: "", profile: "fresh" }) {
  const calls: Array<{ name: string; arg?: unknown }> = [];
  let releaseGate: Promise<void> = Promise.resolve();
  let finishGate: Promise<void> = Promise.resolve();
  const client: OnboardingApiClient = {
    async getOnboardingState() {
      calls.push({ name: "getOnboardingState" });
      return initial;
    },
    async setOnboardingStep(step: OnboardingStepId) {
      calls.push({ name: "setOnboardingStep", arg: step });
      return { success: true, step };
    },
    async finishOnboarding(status: OnboardingFinishStatus) {
      calls.push({ name: "finishOnboarding", arg: status });
      await finishGate;
      return { success: true, status, catalog_started: true };
    },
    async releaseCatalogHold() {
      calls.push({ name: "releaseCatalogHold" });
      await releaseGate;
      return { success: true, released: true, started: true };
    },
    async dismissOnboardingIntro() {
      calls.push({ name: "dismissOnboardingIntro" });
      return { success: true };
    },
    async getSettings() {
      return { catalog_enabled: true, lc_enabled: false };
    },
    async getCatalogStatus() {
      return { success: true, enabled: true, installed: false };
    },
  };
  const gate = () => {
    let open: () => void = () => {};
    const promise = new Promise<void>((resolve) => (open = resolve));
    return { promise, open };
  };
  return {
    client,
    calls,
    holdRelease: () => {
      const g = gate();
      releaseGate = g.promise;
      return g.open;
    },
    holdFinish: () => {
      const g = gate();
      finishGate = g.promise;
      return g.open;
    },
  };
}

const names = (calls: Array<{ name: string; arg?: unknown }>, name: string) =>
  calls.filter((call) => call.name === name).map((call) => call.arg);

test("a second Next while the hold release is pending does not skip a step", async () => {
  const { client, calls, holdRelease } = makeMockClient();
  const controller = createOnboardingController(client);
  await controller.start();
  await controller.next();
  const open = holdRelease();
  const first = controller.next();
  const second = await controller.next();
  assert.equal(second, false);
  open();
  assert.equal(await first, true);
  assert.equal(controller.step.value, "import");
  assert.equal(names(calls, "releaseCatalogHold").length, 1);
});

test("Back during the release is ignored", async () => {
  const { client, holdRelease } = makeMockClient();
  const controller = createOnboardingController(client);
  await controller.start();
  await controller.next();
  const open = holdRelease();
  const moving = controller.next();
  assert.equal(await controller.back(), false);
  open();
  await moving;
  assert.equal(controller.step.value, "import");
});

test("two library actions at once store completion once and hand off once", async () => {
  const { client, calls, holdFinish } = makeMockClient({ success: true, status: "", step: "import", profile: "pending" });
  const controller = createOnboardingController(client);
  await controller.start();
  const [scan, add] = libraryActions({ catalogEnabled: true });
  const open = holdFinish();
  const first = controller.chooseLibraryAction(scan!);
  const second = await controller.chooseLibraryAction(add!);
  assert.equal(second, null);
  open();
  assert.equal((await first)?.id, "scan");
  assert.deepEqual(names(calls, "finishOnboarding"), ["done"]);
});

test("Skip twice stores skipped once", async () => {
  const { client, calls, holdFinish } = makeMockClient();
  const controller = createOnboardingController(client);
  await controller.start();
  const open = holdFinish();
  const first = controller.skip();
  assert.equal(await controller.skip(), false);
  open();
  assert.equal(await first, true);
  assert.deepEqual(names(calls, "finishOnboarding"), ["skipped"]);
  assert.equal(controller.open.value, false);
});

test("a finished state does not open setup", async () => {
  const { client } = makeMockClient({ success: true, status: "done", step: "", profile: "finished", intro: false });
  const controller = createOnboardingController(client);
  assert.equal(await controller.start(), false);
  assert.equal(controller.introVisible.value, false);
});

test("a failed state read opens nothing", async () => {
  const { client } = makeMockClient({ success: false, error: "locked" });
  const controller = createOnboardingController(client);
  assert.equal(await controller.start(), false);
  assert.equal(controller.open.value, false);
});
