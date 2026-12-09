Recorded from www.ryuugames.com on 2026-12-09 with a desktop client (no challenge).

- `posts_include.json`: `wp-json/wp/v2/posts?include=116270,169623,24446,1&per_page=100&_fields=id,link,title,modified_gmt`.
  Posts 169623 and 1 are missing from the answer (not public).
- `post_ryuucloud.json`: `posts/116270?_fields=id,title,content,modified_gmt`. Has a bare RyuuCloud link and safelink buttons.
- `post_safelink.json`: `posts/24446?_fields=id,title,content,modified_gmt`. Only safelink buttons.

Mirror buttons have no link: each one POSTs `ryuu_sl_action=process`, `post_id`,
`shortcode_id` and `link_key` to `https://www.ryuugames.com/processing/`.
The archive password is in `<code id="passwordText-...">`.
