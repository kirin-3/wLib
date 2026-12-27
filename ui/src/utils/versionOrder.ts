// SPDX-License-Identifier: GPL-3.0-or-later

type Version = string | null | undefined;

// Keep in sync with normalize_version() in core/versions.py. String() also
// handles non-string values from hand-edited or imported library rows. A space
// goes, except between two numbers: "0.5 2" is not "0.52".
export const normalizeVersion = (version: Version): string =>
  String(version || "")
    .trim()
    .replace(/\s+/g, " ")
    .replace(/(?<![0-9]) | (?![0-9])/g, "")
    .toLowerCase()
    .replace(/^v(?=\d)/, "");

// Keep in sync with _version_spelling() in core/versions.py. Whatever stands
// between two numbers keeps them apart: "1-12" is not "11-2".
const versionSpelling = (version: Version): string => {
  const value = normalizeVersion(version)
    .replace(/(?<=[0-9])[ /()[\]\-_,:]+(?=[0-9])/g, "|")
    .replace(/[/()[\]\-_,:]/g, "");
  return (value !== "final" ? value.replace(/final$/, "") : value)
    // The zeros at the end of a plain number version: "1.0.0" is "1.0".
    .replace(/^([0-9]+(?:\.[0-9]+)*?)(?:\.0)+([a-z]*)$/, "$1$2");
};

export const sameVersion = (a: Version, b: Version): boolean =>
  versionSpelling(a) === versionSpelling(b);

const orderableVersion = /^([0-9]+(?:\.[0-9]+)*)[a-z]*$/;
// A number, then words that hold more: "0.6 Part 2", "1.0 + DLC".
const numberAndWords = /^v?([0-9]+(?:\.[0-9]+)*)[a-z]*\s[^\p{L}\p{N}]*\p{L}/iu;
// "28.12.2026" or "12.28.2026": which number is the month is not known.
const dateVersion = /^(?:[012]?[0-9]|3[01])\.(?:[012]?[0-9]|3[01])\.(?:19|20)[0-9]{2}$/;

export const compareVersions = (a: Version, b: Version): -1 | 0 | 1 | null => {
  if (sameVersion(a, b)) return 0;

  let left = orderableVersion.exec(normalizeVersion(a))?.[1];
  let right = orderableVersion.exec(normalizeVersion(b))?.[1];
  // Against a plain number, the number before the words decides.
  if (!left && right) left = numberAndWords.exec(String(a).trim())?.[1];
  else if (left && !right) right = numberAndWords.exec(String(b).trim())?.[1];
  if (!left || !right) return null;
  if (dateVersion.test(left) || dateVersion.test(right)) return null;

  const leftSegments = left.split(".");
  const rightSegments = right.split(".");
  const count = Math.max(leftSegments.length, rightSegments.length);
  for (let index = 0; index < count; index++) {
    const aSegment = leftSegments[index] ?? "0";
    const bSegment = rightSegments[index] ?? "0";
    if (aSegment === bSegment) continue;

    const aNumber = BigInt(aSegment);
    const bNumber = BigInt(bSegment);
    if (aNumber === bNumber) return null;
    const whole = aNumber > bNumber ? 1 : -1;
    if (index === 0) return whole;

    const width = Math.max(aSegment.length, bSegment.length);
    const aFraction = aSegment.padEnd(width, "0");
    const bFraction = bSegment.padEnd(width, "0");
    if (aFraction === bFraction) return null;
    const fraction = aFraction > bFraction ? 1 : -1;
    return whole === fraction ? whole : null;
  }

  return null;
};

export const hasNewerVersion = (installed: Version, latest: Version, skipped?: Version): boolean => {
  const normalizedLatest = normalizeVersion(latest);
  if (!normalizedLatest || normalizedLatest === normalizeVersion(skipped)) return false;
  if (!normalizeVersion(installed)) return true;
  const order = compareVersions(latest, installed);
  return order === 1 || order === null;
};
