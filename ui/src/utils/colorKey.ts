// SPDX-License-Identifier: GPL-3.0-or-later

/**
 * One key for the spellings of a tag that share a color ("big tits",
 * "big-tits"), in every script. The same function as `color_key()` in
 * `core/tag_keys.py`; both are tested with `tests/tag_color_key_cases.json`.
 */
export function colorKey(name: string): string {
  const key = name.normalize("NFKC").toLowerCase().replace(/ß/g, "ss").replace(/ς/g, "σ")
    .normalize("NFD").replace(/[\u0300-\u036f]/g, "").normalize("NFC")
    .replace(/[^\p{L}\p{N}]+/gu, "");
  return key || name.trim().toLowerCase();
}
