// SPDX-License-Identifier: GPL-3.0-or-later
import DOMPurify from "dompurify";
import { marked } from "marked";

/**
 * Release notes Markdown as sanitized HTML (style it with `.release-notes-md`).
 * `headingOffset` moves `##`/`###` down so they sit under the page's own
 * headings (2: `##` becomes h4, `###` becomes h5).
 */
export const renderReleaseNotes = (markdown: string, headingOffset = 0): string => {
  const shifted = headingOffset > 0
    ? markdown.replace(/^(#{1,6})(?=\s)/gm, (hashes) => "#".repeat(Math.min(6, hashes.length + headingOffset)))
    : markdown;
  return DOMPurify.sanitize(marked.parse(shifted, { async: false }));
};
