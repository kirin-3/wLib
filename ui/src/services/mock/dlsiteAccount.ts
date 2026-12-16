// SPDX-License-Identifier: GPL-3.0-or-later
// Browser-preview mocks for the DLsite account (connect/disconnect_dlsite_account)
// and the purchase import (start_dlsite_purchase_read, get_dlsite_purchase_read_status,
// cancel_dlsite_purchase_read, import_dlsite_purchases).
//
// localStorage "wlib-mock-dlsite": "" (not signed in), "connected" or "expired".
// "wlib-mock-dlsite-read": an error code (expired, network) makes the read fail.
import type {
  DlsitePurchaseImportResult,
  DlsitePurchaseItem,
  DlsitePurchasePreview,
  DlsitePurchaseReadStart,
  DlsitePurchaseReadStatus,
  GameRecord,
} from "../api";
import { readMockGames } from "./games";

const SESSION_KEY = "wlib-mock-dlsite";
const READ_KEY = "wlib-mock-dlsite-read";
const PURCHASES_KEY = "wlib-mock-dlsite-purchases";
const STEP_MS = 600;

const storage = (key: string): string => {
  try {
    return localStorage.getItem(key) || "";
  } catch {
    return "";
  }
};

export const mockDlsiteAccount = () => {
  const state = storage(SESSION_KEY);
  const purchases = Number(storage(PURCHASES_KEY) || "0");
  return {
    connected: state === "connected",
    expired: state === "expired",
    purchases: state ? purchases : 0,
    read_at: state && purchases ? "2026-12-09T10:00:00Z" : "",
  };
};

const item = (n: number, extra: Partial<DlsitePurchaseItem> = {}): DlsitePurchaseItem => ({
  workno: `RJ0100${String(n).padStart(4, "0")}`,
  title: `Mock DLsite Game ${n}`,
  original_title: `モックゲーム${n}`,
  developer: "Mock Circle",
  image_url: "",
  ...extra,
});

const demoPreview = (games: GameRecord[]): DlsitePurchasePreview => {
  const first = games[0];
  const second = games[1];
  return {
    groups: {
      new: [1, 2, 3, 4, 5, 6].map((n) => item(n)),
      link: first ? [item(7, { game_id: first.id, game_title: first.title })] : [],
      linked: second ? [item(8, { game_id: second.id, game_title: second.title })] : [],
      ambiguous: [item(9, { title: "Mock Twin Game" })],
    },
    other_works: 12,
    total: 9,
  };
};

export class MockDlsiteAccount {
  private readId = "";
  private state: DlsitePurchaseReadStatus["state"] = "idle";
  private progress: DlsitePurchaseReadStatus["progress"] = {};
  private preview: DlsitePurchasePreview | null = null;
  private error = "";
  private errorCode = "";
  private timers: ReturnType<typeof setTimeout>[] = [];

  respond(method: string, args: unknown[]): unknown {
    switch (method) {
      case "connect_dlsite_account":
        localStorage.setItem(SESSION_KEY, "connected");
        return { success: true };
      case "disconnect_dlsite_account":
        localStorage.removeItem(SESSION_KEY);
        localStorage.removeItem(PURCHASES_KEY);
        return { success: true };
      case "start_dlsite_purchase_read":
        return this.start();
      case "get_dlsite_purchase_read_status":
        return this.status();
      case "cancel_dlsite_purchase_read":
        return this.cancel();
      case "import_dlsite_purchases":
        return this.importPurchases(args[0], args[1]);
      default:
        return { success: false, error: `Unknown method ${method}` };
    }
  }

  private start(): DlsitePurchaseReadStart {
    if (this.state === "running") return { success: false, error: "wLib is already reading your DLsite purchases.", error_code: "busy" };
    if (storage(SESSION_KEY) !== "connected") {
      return { success: false, error: "Sign in to DLsite in Settings → Downloads first.", error_code: "not_connected" };
    }
    this.readId = `mock-dlsite-${Date.now()}`;
    this.state = "running";
    this.preview = null;
    this.error = "";
    this.errorCode = "";
    this.progress = { step: "count" };
    const readId = this.readId;
    const steps: DlsitePurchaseReadStatus["progress"][] = [
      { step: "sales" },
      { step: "works", done: 0, total: 21 },
      { step: "works", done: 21, total: 21 },
    ];
    steps.forEach((progress, index) => {
      this.timers.push(setTimeout(() => {
        if (this.readId === readId && this.state === "running") this.progress = progress;
      }, STEP_MS * (index + 1)));
    });
    this.timers.push(setTimeout(() => this.finish(readId), STEP_MS * (steps.length + 1)));
    return { success: true, read_id: readId };
  }

  private finish(readId: string): void {
    if (this.readId !== readId || this.state !== "running") return;
    const failure = storage(READ_KEY);
    if (failure === "expired") {
      localStorage.setItem(SESSION_KEY, "expired");
      this.state = "error";
      this.errorCode = "expired";
      this.error = "Your DLsite sign-in expired. Sign in again in Settings → Downloads.";
      return;
    }
    if (failure) {
      this.state = "error";
      this.errorCode = failure;
      this.error = "DLsite could not be reached. Try again later.";
      return;
    }
    this.preview = demoPreview(readMockGames());
    localStorage.setItem(PURCHASES_KEY, String(this.preview.total));
    this.state = "done";
  }

  private status(): DlsitePurchaseReadStatus {
    const payload: DlsitePurchaseReadStatus = {
      success: true,
      read_id: this.readId,
      state: this.state,
      progress: { ...this.progress },
    };
    if (this.state === "done" && this.preview) payload.preview = this.preview;
    if (this.state === "error" || this.state === "cancelled") {
      payload.error = this.error;
      payload.error_code = this.errorCode;
    }
    return payload;
  }

  private cancel() {
    if (this.state !== "running") return { success: false, error: "wLib is not reading your DLsite purchases.", error_code: "not_running" };
    this.timers.forEach(clearTimeout);
    this.timers = [];
    this.state = "cancelled";
    this.error = "The read was cancelled.";
    this.errorCode = "cancelled";
    return { success: true };
  }

  private importPurchases(readId: unknown, worknos: unknown): DlsitePurchaseImportResult {
    if (readId !== this.readId || this.state !== "done" || !this.preview) {
      return { success: false, error: "Read your DLsite purchases again.", error_code: "unknown_read" };
    }
    if (!Array.isArray(worknos)) return { success: false, error: "Choose the purchases to import" };
    const chosen = new Set(worknos.filter((value): value is string => typeof value === "string"));
    const groups = this.preview.groups;
    const added = groups.new.filter((entry) => chosen.has(entry.workno));
    const linked = groups.link.filter((entry) => chosen.has(entry.workno));
    const games = readMockGames();
    let nextId = games.reduce((max, game) => Math.max(max, game.id), 0) + 1;
    const addedIds: number[] = [];
    const newGames = added.map((entry): GameRecord => {
      const id = nextId++;
      addedIds.push(id);
      return {
        ...games[0]!,
        id,
        title: entry.title,
        developer: entry.developer,
        exe_path: "",
        ownership: "owned",
        f95_url: "",
        lc_url: "",
        version: "",
        latest_version: "",
        links: [{ source: "dlsite", id: entry.workno, url: `https://www.dlsite.com/maniax/work/=/product_id/${entry.workno}.html` }],
      };
    });
    localStorage.setItem("wlib-mock-games", JSON.stringify([...games, ...newGames]));
    this.preview = {
      ...this.preview,
      groups: {
        ...groups,
        new: groups.new.filter((entry) => !chosen.has(entry.workno)),
        link: groups.link.filter((entry) => !chosen.has(entry.workno)),
        linked: [...groups.linked, ...linked, ...added],
      },
    };
    return {
      success: true,
      added: added.length,
      linked: linked.length,
      added_ids: addedIds,
      linked_ids: linked.map((entry) => entry.game_id ?? 0).filter(Boolean),
    };
  }
}
