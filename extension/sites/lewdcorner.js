// SPDX-License-Identifier: GPL-3.0-or-later
(() => {
    if (globalThis.wlibLewdCornerLoaded) return;
    globalThis.wlibLewdCornerLoaded = true;

    const threadId = /^\/threads\/(?:[^/]+\.)?([1-9][0-9]*)(?:\/.*)?$/i.exec(location.pathname)?.[1];
    const threadUrl = id => `https://lewdcorner.com/threads/${id}/`;
    if (threadId) {
        const heading = document.querySelector('h1.p-title-value');
        const cleanHeading = heading?.cloneNode(true);
        cleanHeading?.querySelectorAll('.label').forEach(label => label.remove());
        const post = document.querySelector('article.message--post, article.message');
        const text = node => node?.textContent?.trim() || '';
        // A screenshot is a small /data/attachments/ copy inside a link to the
        // full /attachments/<name>.<id>/ image; the link is the URL to keep.
        const imageUrl = img => {
            const link = img.closest('a[href]')?.href || '';
            if (/^https:\/\/lewdcorner\.com\/attachments\/[^/?#]+\.\d+\/$/.test(link)) return link;
            return img.currentSrc || img.src || '';
        };
        // A title label links to "?prefix_id=<id>". The id tells apart the two
        // LC prefixes named "Other" (engine 22, render 29). Names stay plain
        // strings so an older wLib still reads them; ids go in a parallel list.
        const prefixLabels = Array.from(heading?.querySelectorAll('.label') || []).filter(label => text(label));
        const prefixId = label => {
            const id = /[?&]prefix_id=([1-9][0-9]*)/.exec(label.closest?.('a.labelLink')?.href || '')?.[1];
            return id ? Number(id) : null;
        };
        const images = [...new Set(Array.from(post?.querySelectorAll('.message-userContent img') || [], imageUrl)
            .filter(url => /^https:\/\//i.test(url)))];
        WLibSiteWidget.show(null, [], {
            url: threadUrl(threadId),
            title: text(cleanHeading) || document.title,
            prefixes: prefixLabels.map(text),
            prefix_ids: prefixLabels.map(prefixId),
            developer: text(post?.querySelector('[data-field="Developer" i] dd')),
            version: text(post?.querySelector('[data-field="version" i] dd')),
            tags: Array.from(document.querySelectorAll('.tagList .tagItem'), text).filter(Boolean),
            coverImage: images[0] || '',
            screenshots: images.slice(1),
        });
    }
})();
