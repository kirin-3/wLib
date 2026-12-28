// SPDX-License-Identifier: GPL-3.0-or-later
import { computed, readonly, ref } from "vue";
import { t } from "../i18n/index.ts";
import { api } from "../services/api";
import { colorKey } from "./colorKey.ts";
import { refreshEventGameIds } from "./libraryRefresh.ts";

export const TAG_COLOR_SWATCHES = ["red", "orange", "yellow", "green", "teal", "blue", "purple", "pink"] as const;
export type TagSwatch = typeof TAG_COLOR_SWATCHES[number];
export { colorKey };
export const normalizeTagName = (tag: string): string => tag.trim().toLowerCase();

interface TagColorApi {
  getSettings(): Promise<{ tag_colors: Record<string, string> }>;
  setTagColor(tag: string, swatch: string | null): Promise<{ success?: boolean; error?: string | undefined; tag_colors?: Record<string, string> }>;
}

// Injection keeps state and rollback behavior testable without a desktop bridge.
export function createTagColors(getApi: () => Promise<TagColorApi>) {
  const colors = ref<Record<string, TagSwatch>>({});
  let loaded: Promise<void> | null = null;
  let loadGeneration = 0;
  let confirmed: Record<string, TagSwatch> = {};
  // Edits not yet settled, the newest per color key (null clears). They stay on screen over refreshes.
  const pending = new Map<string, { name: string; swatch: TagSwatch | null }>();
  const tagRevisions = new Map<string, number>();
  let revisions = 0;
  // Successful saves are numbered so a refresh that started before one cannot undo it.
  let saveCount = 0;
  const savedAt = new Map<string, number>();
  let queue = Promise.resolve();
  const normalize = (map: Record<string, string>) => Object.fromEntries(
    Object.entries(map).filter(([tag, swatch]) => normalizeTagName(tag) && TAG_COLOR_SWATCHES.includes(swatch as TagSwatch))
      .map(([tag, swatch]) => [normalizeTagName(tag), swatch as TagSwatch]),
  );
  const hasOwn = (map: object, key: string) => Object.prototype.hasOwnProperty.call(map, key);
  // The colors without any spelling of one tag: a color belongs to all of them.
  const without = (map: Record<string, TagSwatch>, key: string) =>
    Object.fromEntries(Object.entries(map).filter(([name]) => colorKey(name) !== key));
  const withColor = (map: Record<string, TagSwatch>, key: string, name: string, swatch: TagSwatch | null) =>
    ({ ...without(map, key), ...(swatch ? { [name]: swatch } : {}) });
  const render = () => {
    let next = { ...confirmed };
    for (const [key, { name, swatch }] of pending) next = withColor(next, key, name, swatch);
    colors.value = next;
  };
  // The first stored spelling wins when none is the tag's own.
  const byKey = computed(() => {
    const found = new Map<string, TagSwatch>();
    for (const [name, swatch] of Object.entries(colors.value)) {
      const key = colorKey(name);
      if (!found.has(key)) found.set(key, swatch);
    }
    return found;
  });
  const colorForTag = (tag: string): TagSwatch | undefined => {
    const name = normalizeTagName(tag);
    if (hasOwn(colors.value, name)) return colors.value[name];
    return byKey.value.size ? byKey.value.get(colorKey(name)) : undefined;
  };
  const load = (force = false): Promise<void> => {
    if (loaded && !force) return loaded;
    const revision = ++loadGeneration;
    const savesAtStart = saveCount;
    loaded = getApi().then(api => api.getSettings()).then(settings => {
      if (revision !== loadGeneration) return;
      let next = normalize(settings.tag_colors || {});
      // A save that settled after this read began is newer than what it read.
      for (const [key, count] of savedAt) {
        if (count <= savesAtStart) continue;
        next = without(next, key);
        for (const [name, swatch] of Object.entries(confirmed)) if (colorKey(name) === key) next[name] = swatch;
      }
      confirmed = next;
      render();
    }).catch(error => { loaded = null; throw error; });
    return loaded;
  };
  const set = (tag: string, swatch: TagSwatch | null): Promise<void> => {
    const name = normalizeTagName(tag);
    const key = colorKey(name);
    const revision = ++revisions;
    tagRevisions.set(key, revision);
    pending.set(key, { name, swatch });
    render();
    const settle = () => {
      if (tagRevisions.get(key) === revision) pending.delete(key);
      render();
    };
    const save = queue.then(async () => {
      try {
        const result = await (await getApi()).setTagColor(name, swatch);
        if (!result.success) throw new Error(result.error || t("frame.tag_color.could_not_save_tag_color"));
        if (result.tag_colors) confirmed = normalize(result.tag_colors);
        else confirmed = withColor(confirmed, key, name, swatch);
        savedAt.set(key, ++saveCount);
      } catch (error) {
        settle();
        throw error;
      }
      settle();
    });
    queue = save.catch(() => {});
    return save;
  };
  return { colors: readonly(colors), load, set, colorForTag };
}

const shared = createTagColors(async () => api);
export const tagColors = shared.colors;
export const loadTagColors = shared.load;
export const colorForTag = shared.colorForTag;
export const setTagColor = shared.set;
if (typeof window !== "undefined") {
  window.addEventListener("wlib-refresh-library", (event) => {
    // Tag colors are a setting: a change to some games (a partial refresh) leaves them.
    if (refreshEventGameIds(event)) return;
    void loadTagColors(true).catch(error => console.error("Could not reload tag colors", error));
  });
}
