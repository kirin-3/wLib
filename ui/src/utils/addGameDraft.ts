// SPDX-License-Identifier: GPL-3.0-or-later
/**
 * The Add game draft: one value per field and origin, and request gates.
 *
 * Each descriptive field keeps a layer per origin. The value shown is the
 * first one set in this order:
 *
 *   typed  >  selection  >  extension  >  site  >  file
 *
 * so an edit wins over a selected catalog item, which wins over what the
 * browser extension sent, which wins over a guess from the chosen file.
 * Replacing a selection replaces its whole layer, so only untouched values
 * of the old selection go away. A typed empty value over a lower value is a
 * deliberate blank: it stays empty when other information arrives.
 *
 * The installed version comes only from typing or the file. The version of a
 * selection or an extension page is the remote version, kept apart (see
 * `remoteVersion`).
 */

export const DRAFT_ORIGINS = ["typed", "selection", "extension", "site", "file"] as const;
export type DraftOrigin = (typeof DRAFT_ORIGINS)[number];

export const DRAFT_FIELDS = ["title", "developer", "engine", "tags", "coverImage", "rating", "version"] as const;
export type DraftField = (typeof DRAFT_FIELDS)[number];

export type DraftLayer = Partial<Record<DraftField, string>>;
export type DraftLayers = Record<DraftOrigin, DraftLayer>;
export type DraftValues = Record<DraftField, string>;

/** The remote (latest) version and where it came from. */
export interface RemoteVersion {
  value: string;
  origin: "selection" | "extension" | "";
}

// Origins that can give the installed version.
const VERSION_ORIGINS: ReadonlySet<DraftOrigin> = new Set(["typed", "file"]);

export function emptyLayers(): DraftLayers {
  return { typed: {}, selection: {}, extension: {}, site: {}, file: {} };
}

function cleanLayer(origin: DraftOrigin, values: DraftLayer): DraftLayer {
  const layer: DraftLayer = {};
  for (const field of DRAFT_FIELDS) {
    const value = values[field];
    if (value === undefined) continue;
    if (field === "version" && !VERSION_ORIGINS.has(origin)) continue;
    const text = value.trim();
    // Only a typed value may be empty: that is a deliberate blank.
    if (!text && origin !== "typed") continue;
    layer[field] = origin === "typed" ? value : text;
  }
  return layer;
}

/** The origin whose value shows for `field`, or "" when none has one. */
export function fieldOrigin(layers: DraftLayers, field: DraftField): DraftOrigin | "" {
  for (const origin of DRAFT_ORIGINS) {
    if (layers[origin][field] !== undefined) return origin;
  }
  return "";
}

export function resolveDraft(layers: DraftLayers): DraftValues {
  const values = {} as DraftValues;
  for (const field of DRAFT_FIELDS) {
    const origin = fieldOrigin(layers, field);
    values[field] = origin ? (layers[origin][field] ?? "") : "";
  }
  return values;
}

/** Leave automatic details to the first source pass. Only edited site tags need a baseline. */
export function submittedDraft(layers: DraftLayers): DraftValues & { site_tags?: string[] } {
  const values = resolveDraft(layers);
  for (const field of ["tags", "coverImage", "rating"] as const) {
    if (fieldOrigin(layers, field) === "site") values[field] = "";
  }
  if (values.tags.trim() && layers.typed.tags !== undefined && layers.site.tags
    && fieldOrigin(clearLayer(layers, "typed"), "tags") === "site") {
    return { ...values, site_tags: layers.site.tags.split(",").map(tag => tag.trim()).filter(Boolean) };
  }
  return values;
}

/** The value below the typed layer, as other information would show it. */
export function untypedValue(layers: DraftLayers, field: DraftField): string {
  for (const origin of DRAFT_ORIGINS) {
    if (origin === "typed") continue;
    const value = layers[origin][field];
    if (value !== undefined) return value;
  }
  return "";
}

/**
 * Record what the user typed in `field`.
 *
 * Typing the value that other information already gives removes the typed
 * value, so the field follows that information again. An empty value over a
 * lower value is kept as a deliberate blank.
 */
export function setTyped(layers: DraftLayers, field: DraftField, value: string): DraftLayers {
  const typed = { ...layers.typed };
  const below = untypedValue(layers, field);
  if (value === below || (!value.trim() && !below)) delete typed[field];
  else typed[field] = value;
  return { ...layers, typed };
}

/** Replace one origin's layer (a new selection, another file, an extension draft). */
export function replaceLayer(layers: DraftLayers, origin: Exclude<DraftOrigin, "typed">, values: DraftLayer): DraftLayers {
  return { ...layers, [origin]: cleanLayer(origin, values) };
}

export function clearLayer(layers: DraftLayers, origin: DraftOrigin): DraftLayers {
  return { ...layers, [origin]: {} };
}

/** Deliberate blanks and the values they hide: `{field: hidden value}`. */
export function deliberateBlanks(layers: DraftLayers): Partial<Record<DraftField, string>> {
  const blanks: Partial<Record<DraftField, string>> = {};
  for (const field of DRAFT_FIELDS) {
    const typed = layers.typed[field];
    if (typed === undefined || typed.trim()) continue;
    const hidden = untypedValue(layers, field);
    if (hidden) blanks[field] = hidden;
  }
  return blanks;
}

/**
 * The remote version to show beside the installed one: the selection's,
 * else the extension page's. It never fills the installed version.
 */
export function remoteVersion(selection: string, extension: string): RemoteVersion {
  if (selection.trim()) return { value: selection.trim(), origin: "selection" };
  if (extension.trim()) return { value: extension.trim(), origin: "extension" };
  return { value: "", origin: "" };
}

/**
 * Discards superseded replies. `begin()` starts a request and cancels the
 * one before; `cancel()` cancels the current one (the dialog closed, another
 * file was chosen, the query changed). A reply is used only while its token
 * is current.
 */
export interface RequestToken {
  readonly current: boolean;
}

export interface RequestGate {
  begin(): RequestToken;
  cancel(): void;
}

export function createRequestGate(): RequestGate {
  let revision = 0;
  return {
    begin() {
      const mine = ++revision;
      return {
        get current() {
          return mine === revision;
        },
      };
    },
    cancel() {
      revision++;
    },
  };
}
