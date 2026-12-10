// SPDX-License-Identifier: GPL-3.0-or-later
// Steam store app pages only (`/app/<id>`). Search, bundle, package and age
// check pages have another path; an in-page age gate has no app name yet.
(() => {
    const page = WLibStoreLinks.parseStoreLink(location.href);
    if (page?.source !== 'steam') return;
    const title = document.querySelector('#appHubAppName')?.textContent?.trim() || '';
    if (!title) return;
    const developers = [...document.querySelectorAll('#developers_list a')]
        .map(anchor => anchor.textContent?.trim() || '').filter(Boolean);
    WLibSiteWidget.show(page,[],{
        title,
        developer:[...new Set(developers)].join(', '),
        coverImage:document.querySelector('meta[property="og:image"]')?.content || '',
    });
})();
