// SPDX-License-Identifier: GPL-3.0-or-later
// State and messages for the "F95 account" tab on the Import / Export page.
import { t, tCountPlain } from "../i18n/index.ts";
import type {
  F95AccountImportResponse,
  F95AccountPreview,
  F95AccountReadProgress,
  F95AccountReadStartResponse,
  F95AccountReadStatus,
  F95AccountResponse,
} from "../services/api";

export interface F95AccountClient {
  startF95AccountRead(): Promise<F95AccountReadStartResponse>;
  getF95AccountReadStatus(): Promise<F95AccountReadStatus>;
  cancelF95AccountRead(): Promise<F95AccountResponse>;
  importF95AccountLists(readId: string): Promise<F95AccountImportResponse>;
}

export type F95AccountPhase = "idle" | "starting" | "reading" | "preview" | "importing" | "done" | "error" | "cancelled";

const ERROR_MESSAGES: Record<string, string> = {
  no_extension:
    t("add.f95.no_wlib_browser_extension"),
  extension_outdated:
    t("add.f95.your_wlib_browser_extension"),
  login_required:
    t("add.f95.you_are_signed_out"),
  blocked:
    t("add.f95.f95zone_blocked_the_request_open"),
  not_a_list:
    t("add.f95.f95zone_did_not_return"),
  rate_limited: t("add.f95.f95zone_asked_wlib_to_slow"),
  timeout: t("add.f95.browser_extension_did_not_answer"),
  fetch_failed: t("add.f95.browser_extension_could_not_read"),
  busy: t("add.f95.wlib_is_already_reading"),
  not_found: t("add.f95.this_preview_is_no_longer"),
  expired: t("add.f95.this_preview_expired_read"),
  empty: t("add.f95.no_watched_or_bookmarked_games"),
  import_failed: t("add.f95.import_could_not_be_saved"),
};

/** The message for an error code; it names the fix. */
export function f95AccountErrorMessage(code: string | undefined, fallback = ""): string {
  return (code && ERROR_MESSAGES[code]) || fallback || t("add.f95.reading_your_f95_lists_failed");
}

export function f95AccountProgressText(progress: F95AccountReadProgress | undefined): string {
  if (!progress?.list_label || !progress.page) return t("add.f95.starting");
  const found = progress.found ?? 0;
  const place = { list: progress.list_label, page: progress.page };
  return typeof progress.total === "number"
    ? tCountPlain("add.f95.progress_of", progress.total, { ...place, found })
    : tCountPlain("add.f95.progress", found, place);
}

const ADD_F95_TAGS_NOW = t("add.f95.add_tags_now");

export function f95AccountPreviewNote(preview: F95AccountPreview | null): string {
  const count = preview?.without_tags ?? 0;
  if (count <= 0) return "";
  const later = preview?.catalog_off
    ? t("add.f95.game_catalog_is_off")
    : t("add.f95.catalog_or_an_update_check");
  return `${tCountPlain("add.f95.new_without_tags", count)} ${later} ${ADD_F95_TAGS_NOW}`;
}

export function f95AccountResultText(result: F95AccountImportResponse): string {
  const numbers = { added: result.added ?? 0, tagged: result.tagged ?? 0 };
  const count = result.without_tags ?? 0;
  if (count <= 0) return t("add.f95.result", numbers);
  return `${t("add.f95.result_sentence", numbers)} ${tCountPlain("add.f95.without_tags", count)} ${ADD_F95_TAGS_NOW}`;
}

export class F95AccountImport {
  phase: F95AccountPhase = "idle";
  readId = "";
  progress: F95AccountReadProgress = {};
  preview: F95AccountPreview | null = null;
  result: F95AccountImportResponse | null = null;
  error = "";
  errorCode = "";
  cancelling = false;

  private readonly client: F95AccountClient;

  constructor(client: F95AccountClient) {
    this.client = client;
  }

  get busy(): boolean {
    return this.phase === "starting" || this.phase === "reading" || this.phase === "importing";
  }

  get emptyLists(): boolean {
    return this.phase === "preview" && (this.preview?.total ?? 0) === 0;
  }

  get canImport(): boolean {
    return this.phase === "preview" && (this.preview?.total ?? 0) > 0 && Boolean(this.readId);
  }

  private fail(response: F95AccountResponse | undefined, fallback: string): void {
    this.phase = response?.error_code === "cancelled" ? "cancelled" : "error";
    this.errorCode = response?.error_code ?? "";
    this.error = f95AccountErrorMessage(response?.error_code, response?.error || fallback);
  }

  /** Start a read. Returns true when it runs and the caller should poll. */
  async start(): Promise<boolean> {
    if (this.busy) return false;
    this.phase = "starting";
    this.readId = "";
    this.progress = {};
    this.preview = null;
    this.result = null;
    this.error = "";
    this.errorCode = "";
    this.cancelling = false;
    try {
      const response = await this.client.startF95AccountRead();
      if (!response || response.success === false || !response.read_id) {
        this.fail(response, t("add.f95.could_not_start_reading"));
        return false;
      }
      this.readId = response.read_id;
      this.phase = "reading";
      return true;
    } catch (error) {
      this.fail(undefined, t("add.f95.not_started", { reason: String(error) }));
      return false;
    }
  }

  /**
   * Join the backend's current read when the tab opens again: a running read
   * shows its progress and Cancel, a finished one its held preview. Any other
   * state (idle, cancelled, failed, expired, imported) leaves the tab idle.
   * Returns true when the read still runs and the caller should poll.
   */
  async attach(): Promise<boolean> {
    if (this.phase !== "idle") return false;
    let status: F95AccountReadStatus;
    try {
      status = await this.client.getF95AccountReadStatus();
    } catch {
      return false;
    }
    // The user started a read meanwhile; that read owns the tab.
    if (this.phase !== "idle" || !status?.read_id) return false;
    if (status.state === "running") {
      this.readId = status.read_id;
      this.progress = status.progress ?? {};
      this.phase = "reading";
      return true;
    }
    if (status.state === "done" && status.preview) {
      this.readId = status.read_id;
      this.progress = status.progress ?? {};
      this.preview = status.preview;
      this.phase = "preview";
    }
    return false;
  }

  /** Read the status once. Returns true while the read still runs. */
  async poll(): Promise<boolean> {
    if (this.phase !== "reading") return false;
    let status: F95AccountReadStatus;
    try {
      status = await this.client.getF95AccountReadStatus();
    } catch (error) {
      this.fail(undefined, t("add.f95.no_progress", { reason: String(error) }));
      return false;
    }
    if (status.read_id && status.read_id !== this.readId) {
      this.fail({ error_code: "not_found" }, "");
      return false;
    }
    this.progress = status.progress ?? this.progress;
    if (status.state === "running") return true;
    this.cancelling = false;
    if (status.state === "done" && status.preview) {
      this.preview = status.preview;
      this.phase = "preview";
      return false;
    }
    this.fail(status, t("add.f95.reading_your_f95_lists_failed_notice"));
    return false;
  }

  async cancel(): Promise<void> {
    if (this.phase !== "reading" || this.cancelling) return;
    this.cancelling = true;
    try {
      const response = await this.client.cancelF95AccountRead();
      if (response?.success === false && response.error_code !== "not_running") {
        this.cancelling = false;
      }
    } catch {
      this.cancelling = false;
    }
  }

  async importLists(): Promise<boolean> {
    if (!this.canImport) return false;
    this.phase = "importing";
    this.error = "";
    this.errorCode = "";
    try {
      const response = await this.client.importF95AccountLists(this.readId);
      if (!response || response.success === false) {
        this.fail(response, t("add.f95.import_failed"));
        // The library was not changed and the backend kept the preview: allow a retry.
        if (response?.error_code === "import_failed") this.phase = "preview";
        return false;
      }
      this.result = response;
      this.preview = null;
      this.phase = "done";
      return true;
    } catch (error) {
      this.fail(undefined, t("add.f95.import_failed_reason", { reason: String(error) }));
      return false;
    }
  }
}

type F95AccountSteps = Pick<F95AccountImport, "start" | "attach" | "poll">;

/**
 * Polls the read every `delayMs` until it ends. One timer at a time; after
 * dispose() (the view unmounted) no answer in flight schedules another poll.
 */
export function createF95AccountPolling(account: F95AccountSteps, delayMs = 500) {
  let timer: ReturnType<typeof setTimeout> | undefined;
  let disposed = false;
  const stop = () => {
    if (timer) clearTimeout(timer);
    timer = undefined;
  };
  const schedule = () => {
    stop();
    if (disposed) return;
    timer = setTimeout(async () => {
      timer = undefined;
      if ((await account.poll()) && !disposed) schedule();
    }, delayMs);
  };
  return {
    /** Start a new read and poll it. */
    async read(): Promise<void> {
      if ((await account.start()) && !disposed) schedule();
    },
    /** Join the backend's current read and poll it while it runs. */
    async attach(): Promise<void> {
      if ((await account.attach()) && !disposed) schedule();
    },
    dispose(): void {
      disposed = true;
      stop();
    },
  };
}
