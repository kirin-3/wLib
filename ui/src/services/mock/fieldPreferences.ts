// SPDX-License-Identifier: GPL-3.0-or-later
/** Browser mocks for field orders and per-game field choices (same payload shapes as the bridge). */
import type {
  ApiBasicResponse,
  CopyFieldResponse,
  FieldOrderChangeResponse,
  FieldOrderPreviewResponse,
  FieldOrderRow,
  FieldOrdersResponse,
  GameRecord,
  SourceActionResponse,
} from "../api";
import {
  COPYABLE_FIELDS,
  ORDERABLE_FIELDS,
  PROVIDER_NAMES,
  effectiveOrder,
  isOrderField,
  orderError,
  type OrderField,
} from "../../utils/fieldOrder.ts";
import { isFieldLocked } from "../../utils/metadataLocks.ts";
import { readMockGames } from "./games";
import { readMockSettings } from "./settings";

const ORDERS_KEY = "wlib-mock-field-orders";

export const readMockFieldOrders = (): Partial<Record<OrderField, string[]>> => {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(ORDERS_KEY) || "{}");
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return {};
    const orders: Partial<Record<OrderField, string[]>> = {};
    for (const [field, value] of Object.entries(raw as Record<string, unknown>)) {
      if (!isOrderField(field) || !Array.isArray(value)) continue;
      const sites = value.filter((site): site is string => typeof site === "string");
      if (sites.length) orders[field] = sites;
    }
    return orders;
  } catch {
    return {};
  }
};

const writeMockFieldOrders = (orders: Partial<Record<OrderField, string[]>>): void => {
  try {
    localStorage.setItem(ORDERS_KEY, JSON.stringify(orders));
  } catch {
    // Ignore storage errors in restricted previews.
  }
};

const writeMockGames = (games: GameRecord[]): void => {
  try {
    localStorage.setItem("wlib-mock-games", JSON.stringify(games));
  } catch {
    // Ignore storage errors in restricted previews.
  }
};

const rows = (orders: Partial<Record<OrderField, string[]>>): FieldOrderRow[] => {
  const off = readMockSettings().effective_sources_off;
  return ORDERABLE_FIELDS.map((field) => ({
    field,
    order: [...(orders[field] ?? [])],
    automatic: !orders[field]?.length,
    providers: effectiveOrder(field, orders[field] ?? []).map((site) => ({
      site,
      display_name: PROVIDER_NAMES[site] ?? site,
      enabled: !off.includes(site),
    })),
  }));
};

const invalid = (field: unknown, order: unknown): ApiBasicResponse | null => {
  if (typeof field !== "string" || !isOrderField(field)) {
    return { success: false, error: "This field has no source order.", error_code: "invalid_field" };
  }
  if (!Array.isArray(order) || !order.every((site) => typeof site === "string")) {
    return { success: false, error: "The order must be a list of sources.", error_code: "invalid_order" };
  }
  const message = orderError(field, order as string[]);
  if (!message) return null;
  const code = message.includes("only once")
    ? "duplicate_provider"
    : message.includes("cannot give")
      ? "incapable_provider"
      : "invalid_order";
  return { success: false, error: message, error_code: code, field } as ApiBasicResponse;
};

// Undo snapshots: token -> {field: [written, previous]}.
const undoStore = new Map<string, Partial<Record<OrderField, [string[], string[]]>>>();
let undoCounter = 0;

const remember = (snapshot: Partial<Record<OrderField, [string[], string[]]>>): string => {
  undoCounter += 1;
  const token = `mock-order-${undoCounter}`;
  undoStore.set(token, snapshot);
  return token;
};

export const mockGetMetadataFieldOrders = (): FieldOrdersResponse => ({
  success: true,
  fields: rows(readMockFieldOrders()),
});

/** Mock games whose field holds a different stored value count as changes. */
export const mockPreviewMetadataFieldOrder = (field: unknown, order: unknown): FieldOrderPreviewResponse => {
  const error = invalid(field, order);
  if (error) return error;
  const name = field as OrderField;
  const games = readMockGames();
  const first = (order as string[])[0] ?? "";
  const samples = games
    .filter((game) => first && String((game as unknown as Record<string, unknown>)[name] ?? "").trim())
    .slice(0, 3)
    .map((game) => ({
      game_id: game.id,
      title: game.title,
      before: String((game as unknown as Record<string, unknown>)[name] ?? ""),
      after: `${String((game as unknown as Record<string, unknown>)[name] ?? "")} (${PROVIDER_NAMES[first] ?? first})`,
      site: first,
    }));
  const kept = games.filter((game) => isFieldLocked(game.metadata_locked, game.locked_fields, name)).length;
  return { success: true, field: name, changed: samples.length, kept, checked: games.length, samples };
};

export const mockSetMetadataFieldOrder = (field: unknown, order: unknown): FieldOrderChangeResponse => {
  const error = invalid(field, order);
  if (error) return error;
  const name = field as OrderField;
  const orders = readMockFieldOrders();
  const before = orders[name] ?? [];
  const after = [...(order as string[])];
  if (after.length) orders[name] = after;
  else delete orders[name];
  writeMockFieldOrders(orders);
  const changed = JSON.stringify(before) !== JSON.stringify(after);
  return {
    success: true,
    changed,
    undo_token: changed ? remember({ [name]: [after, before] }) : "",
    fields: rows(orders),
  };
};

export const mockSetMetadataFieldOrders = (changes: unknown): FieldOrderChangeResponse => {
  if (!changes || typeof changes !== "object" || Array.isArray(changes) || !Object.keys(changes).length) {
    return { success: false, error: "The orders must list at least one field.", error_code: "invalid_order" };
  }
  const entries = Object.entries(changes as Record<string, unknown>);
  for (const [field, order] of entries) {
    const error = invalid(field, order);
    if (error) return error;
  }
  const orders = readMockFieldOrders();
  const snapshot: Partial<Record<OrderField, [string[], string[]]>> = {};
  for (const [field, order] of entries as [OrderField, string[]][]) {
    const before = orders[field] ?? [];
    if (JSON.stringify(before) === JSON.stringify(order)) continue;
    snapshot[field] = [[...order], before];
    if (order.length) orders[field] = [...order];
    else delete orders[field];
  }
  writeMockFieldOrders(orders);
  const changed = Object.keys(snapshot).length > 0;
  return { success: true, changed, undo_token: changed ? remember(snapshot) : "", fields: rows(orders) };
};

export const mockResetMetadataFieldOrders = (): FieldOrderChangeResponse => {
  const before = readMockFieldOrders();
  writeMockFieldOrders({});
  const snapshot: Partial<Record<OrderField, [string[], string[]]>> = {};
  for (const [field, order] of Object.entries(before) as [OrderField, string[]][]) {
    snapshot[field] = [[], order];
  }
  const changed = Object.keys(before).length > 0;
  return { success: true, changed, undo_token: changed ? remember(snapshot) : "", fields: rows({}) };
};

export const mockUndoMetadataFieldOrder = (token: unknown): FieldOrdersResponse => {
  const snapshot = typeof token === "string" ? undoStore.get(token) : undefined;
  if (!snapshot) {
    return { success: false, error: "This change can no longer be undone.", error_code: "undo_expired" };
  }
  undoStore.delete(token as string);
  const orders = readMockFieldOrders();
  for (const [field, [written]] of Object.entries(snapshot) as [OrderField, [string[], string[]]][]) {
    if (JSON.stringify(orders[field] ?? []) !== JSON.stringify(written)) {
      return { success: false, error: "The order changed again since; it was kept.", error_code: "changed_since" };
    }
  }
  for (const [field, [, previous]] of Object.entries(snapshot) as [OrderField, [string[], string[]]][]) {
    if (previous.length) orders[field] = previous;
    else delete orders[field];
  }
  writeMockFieldOrders(orders);
  return { success: true, fields: rows(orders) };
};

const isResponse = (value: GameRecord | ApiBasicResponse): value is ApiBasicResponse =>
  typeof (value as ApiBasicResponse).success === "boolean" && !("id" in value);

const gameUndos = new Map<string, { before: GameRecord; after: GameRecord; fields: string[] }>();

export const rememberMockFields = (before: GameRecord, after: GameRecord, fields: string[]) => {
  const token = `mock-field-${++undoCounter}`;
  gameUndos.set(token, { before, after, fields });
  if (gameUndos.size > 20) gameUndos.delete(gameUndos.keys().next().value ?? "");
  return { field_undo_token: token };
};

export const undoMockFields = (gameId: number, token: unknown): SourceActionResponse => {
  const snapshot = typeof token === "string" ? gameUndos.get(token) : undefined;
  const games = readMockGames();
  const game = games.find((item) => item.id === gameId);
  if (!snapshot || !game || snapshot.before.id !== gameId) {
    return { success: false, error: "This field change cannot be undone.", error_code: "undo_expired" };
  }
  gameUndos.delete(String(token));
  const { before, after, fields } = snapshot;
  const values = (row: GameRecord) => row as unknown as Record<string, unknown>;
  const state = (row: GameRecord, field: string) => JSON.stringify([
    values(row)[field], row.metadata_field_choices?.[field],
    row.metadata_personal_fields?.includes(field) ?? false,
    isOrderField(field) && isFieldLocked(row.metadata_locked, row.locked_fields, field),
  ]);
  if (fields.some((field) => state(game, field) !== state(after, field))) {
    return { success: false, error: "The field changed again.", error_code: "changed_since" };
  }
  const choices = { ...game.metadata_field_choices };
  const personal = new Set(game.metadata_personal_fields);
  for (const field of fields) {
    values(game)[field] = values(before)[field];
    const choice = before.metadata_field_choices?.[field];
    if (choice) choices[field] = choice;
    else delete choices[field];
    if (before.metadata_personal_fields?.includes(field)) personal.add(field);
    else personal.delete(field);
  }
  game.metadata_field_choices = choices;
  game.metadata_personal_fields = [...personal];
  writeMockGames(games);
  return { success: true, changed: true, changed_game_ids: [gameId] };
};

const updateMockGame = (
  gameId: number,
  field: OrderField,
  change: (game: GameRecord) => GameRecord | ApiBasicResponse,
): SourceActionResponse => {
  const games = readMockGames();
  const index = games.findIndex((item) => item.id === gameId);
  const game = games[index];
  if (!game) return { success: false, error: "Game not found", error_code: "game_not_found" };
  const next = change(game);
  if (isResponse(next)) return next;
  games[index] = next;
  writeMockGames(games);
  const previous = rememberMockFields(game, next, [field]);
  return { success: true, changed: true, previous, changed_game_ids: [gameId] } as SourceActionResponse;
};

export const mockSetGameFieldChoice = (
  gameId: number,
  field: unknown,
  choice: unknown,
  followedValue?: string | undefined,
): SourceActionResponse => {
  if (typeof field !== "string" || !isOrderField(field)) {
    return { success: false, error: "This field cannot follow a source.", error_code: "invalid_field" };
  }
  const value = typeof choice === "string" ? choice : "";
  return updateMockGame(gameId, field, (game) => {
    if (value && isFieldLocked(game.metadata_locked, game.locked_fields, field)) {
      return {
        success: false,
        error: "Unlock this field before it can follow a source.",
        error_code: "field_locked",
      };
    }
    const choices = { ...(game.metadata_field_choices ?? {}) };
    const personal = (game.metadata_personal_fields ?? []).filter((item) => !value || item !== field);
    if (value) choices[field] = value;
    else delete choices[field];
    const shown = value && followedValue ? { [field]: followedValue } : {};
    return { ...game, ...shown, metadata_field_choices: choices, metadata_personal_fields: personal };
  });
};

export const mockCopyGameFieldValue = (
  gameId: number,
  field: unknown,
  site: unknown,
  value: string,
): CopyFieldResponse => {
  if (typeof field !== "string" || !(COPYABLE_FIELDS as readonly string[]).includes(field)) {
    return { success: false, error: "This field cannot be copied.", error_code: "invalid_field" };
  }
  if (typeof site !== "string" || !value) {
    return {
      success: false,
      error: "This source has no value for this field now.",
      error_code: "unavailable_listing",
    };
  }
  const result = updateMockGame(gameId, field as OrderField, (game) => {
    const choices = { ...(game.metadata_field_choices ?? {}) };
    delete choices[field];
    const personal = Array.from(new Set([...(game.metadata_personal_fields ?? []), field]));
    return { ...game, [field]: value, metadata_field_choices: choices, metadata_personal_fields: personal };
  });
  return result.success ? { ...result, value } : result;
};
