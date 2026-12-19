// SPDX-License-Identifier: GPL-3.0-or-later
/**
 * A game's tag contributor policy (mirrors core/source_tags.py). Pure: no
 * api, no Vue, so the browser mock and Game details share it.
 */

/** The sources that can give tags, in their built-in order. */
export const TAG_SITES = ["f95", "lc", "dlsite", "vndb", "steam", "itch"] as const;
export type TagSite = (typeof TAG_SITES)[number];

export const TAG_POLICY_MODES = ["all", "preferred", "selected"] as const;
export type TagPolicyMode = (typeof TAG_POLICY_MODES)[number];

export interface TagPolicy {
  mode: TagPolicyMode;
  sources: string[];
  exclude: string[];
}

export const DEFAULT_TAG_POLICY: TagPolicy = { mode: "all", sources: [], exclude: [] };

export const TAG_MODE_LABELS: Record<TagPolicyMode, string> = {
  all: "All sources",
  preferred: "One source first",
  selected: "Only selected sources",
};

export const TAG_MODE_HINTS: Record<TagPolicyMode, string> = {
  all: "Every source that gives tags adds them.",
  preferred: "Tags come from the first source in your order that has tags. The others are the fallback.",
  selected: "Only the sources you select add tags.",
};

export const isTagSite = (value: string): value is TagSite => (TAG_SITES as readonly string[]).includes(value);

/** The compare key of a tag: no case, spaces or punctuation (`core.tag_keys`). */
export const tagKey = (tag: string): string => {
  const folded = tag.normalize("NFKC").toLowerCase().normalize("NFD").replace(/\p{M}+/gu, "").normalize("NFC");
  return folded.replace(/['’`]/g, "").replace(/[^\p{L}\p{N}]+/gu, "");
};

/** Strip, drop empty tags and keep the first of each key. */
export const cleanTags = (tags: readonly string[]): string[] => {
  const seen = new Set<string>();
  const result: string[] = [];
  for (const raw of tags) {
    const tag = raw.trim();
    const key = tagKey(tag);
    if (!key || seen.has(key)) continue;
    seen.add(key);
    result.push(tag);
  }
  return result;
};

export const isDefaultPolicy = (policy: TagPolicy): boolean => policy.mode === "all" && policy.exclude.length === 0;

/** The policy with only usable parts; the shape the bridge accepts. */
export const normalizePolicy = (policy: TagPolicy): TagPolicy => {
  const mode: TagPolicyMode = (TAG_POLICY_MODES as readonly string[]).includes(policy.mode) ? policy.mode : "all";
  const sources: string[] = [];
  for (const site of policy.sources) {
    if (isTagSite(site) && !sources.includes(site)) sources.push(site);
  }
  return { mode, sources: mode === "all" ? [] : sources, exclude: cleanTags(policy.exclude) };
};

export type TagLists = Partial<Record<TagSite, string[] | null>>;

/**
 * The contributing sources, in built-in order. The switch "Add tags from other
 * sources" gates every source but F95, whatever the policy.
 */
export const contributors = (policy: TagPolicy, lists: TagLists, othersEnabled: boolean): TagSite[] => {
  const gated = TAG_SITES.filter((site) => site === "f95" || othersEnabled);
  if (policy.mode === "selected") return gated.filter((site) => policy.sources.includes(site));
  if (policy.mode === "preferred") {
    const order = [
      ...policy.sources.filter((site): site is TagSite => isTagSite(site) && gated.includes(site)),
      ...gated.filter((site) => !policy.sources.includes(site)),
    ];
    const first = order.find((site) => (lists[site] ?? []).length > 0);
    return first ? [first] : [];
  }
  return gated;
};

/** The automatic tags before personal edits. */
export const automaticTags = (lists: TagLists, policy: TagPolicy, othersEnabled: boolean): string[] => {
  const contributing = contributors(policy, lists, othersEnabled);
  const excluded = new Set(policy.exclude.map(tagKey));
  const seen = new Set<string>();
  const result: string[] = [];
  for (const site of TAG_SITES) {
    if (!contributing.includes(site)) continue;
    for (const tag of lists[site] ?? []) {
      const key = tagKey(tag);
      if (!key || excluded.has(key) || seen.has(key)) continue;
      seen.add(key);
      result.push(tag);
    }
  }
  return result;
};

/** The visible tags: automatic ones minus removals, then personal additions. */
export const mergeTags = (
  lists: TagLists,
  policy: TagPolicy,
  othersEnabled: boolean,
  removed: readonly string[],
  added: readonly string[],
): string[] => {
  const removedKeys = new Set(removed.map(tagKey));
  const result: string[] = [];
  const seen = new Set<string>();
  for (const tag of automaticTags(lists, policy, othersEnabled)) {
    const key = tagKey(tag);
    if (removedKeys.has(key) || seen.has(key)) continue;
    seen.add(key);
    result.push(tag);
  }
  for (const tag of added) {
    const key = tagKey(tag);
    if (!key || seen.has(key)) continue;
    seen.add(key);
    result.push(tag);
  }
  return result;
};

/** Toggle one source in a "selected" policy. */
export const toggleSelected = (policy: TagPolicy, site: string, on: boolean): TagPolicy => {
  const sources = policy.sources.filter((item) => item !== site);
  if (on) sources.push(site);
  return normalizePolicy({ ...policy, mode: "selected", sources: TAG_SITES.filter((item) => sources.includes(item)) });
};

/** Move a source one place in a "preferred" order (every source is listed). */
export const movePreferred = (policy: TagPolicy, site: string, delta: -1 | 1): TagPolicy => {
  const order = [
    ...policy.sources.filter(isTagSite),
    ...TAG_SITES.filter((item) => !policy.sources.includes(item)),
  ];
  const index = order.indexOf(site as TagSite);
  const target = index + delta;
  if (index < 0 || target < 0 || target >= order.length) return policy;
  const next = [...order];
  [next[index], next[target]] = [next[target] as TagSite, next[index] as TagSite];
  return normalizePolicy({ ...policy, mode: "preferred", sources: next });
};

/** The full order of a "preferred" policy, for display. */
export const preferredOrder = (policy: TagPolicy): TagSite[] => [
  ...policy.sources.filter(isTagSite),
  ...TAG_SITES.filter((item) => !policy.sources.includes(item)),
];

/** Add an excluded tag; null when it is not a usable tag. */
export const addExclusion = (policy: TagPolicy, tag: string): TagPolicy | null => {
  const text = tag.trim();
  if (!text || text.includes(",") || text.length > 100) return null;
  return normalizePolicy({ ...policy, exclude: [...policy.exclude, text] });
};

export const removeExclusion = (policy: TagPolicy, tag: string): TagPolicy =>
  normalizePolicy({ ...policy, exclude: policy.exclude.filter((item) => tagKey(item) !== tagKey(tag)) });

export type TagSourceStatus = "gives" | "left-out" | "gated" | "no-list" | "empty";

/** Why a source does or does not add tags now, as one status. */
export const sourceStatus = (source: {
  has_list: boolean;
  tags: readonly string[];
  contributing: boolean;
  gated: boolean;
}): TagSourceStatus => {
  if (source.gated) return "gated";
  if (!source.has_list) return "no-list";
  if (!source.tags.length) return "empty";
  return source.contributing ? "gives" : "left-out";
};

export const SOURCE_STATUS_TEXT: Record<TagSourceStatus, string> = {
  gives: "Adds tags",
  "left-out": "Left out by your choice",
  gated: "Off in Settings",
  "no-list": "No tags yet",
  empty: "Gives no tags",
};

/** "From F95Zone and VNDB" / "Yours" / "No source". */
export const originText = (
  item: { sources: readonly string[]; personal: boolean },
  names: Readonly<Record<string, string>>,
): string => {
  if (item.personal) return "Yours";
  if (!item.sources.length) return "No source";
  const labels = item.sources.map((site) => names[site] ?? site);
  if (labels.length === 1) return `From ${labels[0]}`;
  return `From ${labels.slice(0, -1).join(", ")} and ${labels[labels.length - 1]}`;
};
