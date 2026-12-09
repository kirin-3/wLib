Recorded on 2026-12-09 with a signed-in DLsite account that owns no works.
No account data is in these files: the works are public catalog entries.

- `play_count.json`: `GET play.dlsite.com/api/v3/content/count` (200, signed in, no purchases).
- `play_unauthorized.json`: `content/count` and `content/sales` without cookies (HTTP 401, this body).
- `play_sales_empty.json`: `GET content/sales` (200) for an account without purchases.
  The shape of a sales item is not recorded (Lutris: `{workno, sales_date}`).
- `play_works.json`: `POST content/works` with `["RJ01609862", "RJ01776743"]`.
  The answer is `{"works": [...], "series": [...]}`, not a list. A workno DLsite
  does not know is left out. It answers for works the account does not own.
  `name` and `maker.name` are by locale (`en_US` may be missing), `tags` may be
  `null` and holds only credit names (`created_by`, `illust_by`, ...); genre ids
  are in `genre_ids`. `content_count` is the number of files; `site_id` (maniax,
  aix, pro, soft, ...) is the download page's site folder.
- `download_forbidden.html`: `GET www.dlsite.com/<site_id>/download/=/product_id/<id>.html`
  for a work the account does not own: HTTP 403 (trimmed body).

Signed out, the download page redirects to
`https://www.dlsite.com/<site_id>/regist/user/=/_query/<encoded download URL>`.

Not recorded (the account owns no work): the download of an owned one-file
work and of a split work.
