// SPDX-License-Identifier: GPL-3.0-or-later
// Canonical thread URLs from IDs. Both sites redirect `/threads/<id>/` to the
// full URL with the title slug.

const validId = (id: number | null | undefined): id is number =>
  typeof id === "number" && Number.isInteger(id) && id > 0;

export const f95ThreadUrl = (id: number | null | undefined): string =>
  validId(id) ? `https://f95zone.to/threads/${id}/` : "";

export const lcThreadUrl = (id: number | null | undefined): string =>
  validId(id) ? `https://lewdcorner.com/threads/${id}/` : "";
