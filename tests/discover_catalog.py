# SPDX-License-Identifier: GPL-3.0-or-later
"""A small catalog for the Discover tests."""

import json
import sqlite3
from collections.abc import Iterable
from contextlib import closing
from pathlib import Path

from catalog_server.store import CatalogStore

FIRST_SEEN = "2026-01-01T00:00:00Z"
SEEN = f"'{FIRST_SEEN}', '{FIRST_SEEN}'"
SHARED_ITCH_LINK_SQL = """
    UPDATE f95_thread_details
    SET external_ids = json_set(external_ids, '$.itch', json('[{"id": "dev/game-a"}]'))
    WHERE thread_id = 100;
    INSERT INTO f95_thread_details (thread_id, fetched_at, status, external_ids)
    VALUES (200, '2026-01-01', 'ok', '{"itch": [{"id": "dev/game-a"}]}');
"""
# A language for every site. `lc:400`, `f95:200` and `itch:dev/pack` stay
# without one; `vndb:v88` has only its original language.
LANGUAGES_SQL = f"""
    UPDATE f95_thread_details SET languages = '["Eng", "Japanese"]',
      language = 'Eng (MTL), Japanese (Voice)' WHERE thread_id = 100;
    INSERT INTO lc_thread_details (thread_id, fetched_at, status, languages, language)
      VALUES (300, '2026-01-01', 'ok', '["Deutsch"]', 'Deutsch');
    UPDATE dlsite_works SET languages = '["Japanese", "Chinese (Simplified)"]'
      WHERE product_id = 'RJ01234567';
    UPDATE vndb_vns SET olang = 'ja', languages = '["ja", "en", "zh-Hant"]'
      WHERE vn_id = 'v77';
    UPDATE vndb_vns SET olang = 'ko' WHERE vn_id = 'v88';
    UPDATE ryuu_posts SET language = 'English, Japanese (Official)' WHERE post_id = 5;
    INSERT INTO steam_apps (app_id, title, url, languages, first_seen, last_seen) VALUES
      (900, 'Steam Game', 'https://store.steampowered.com/app/900/',
       '[{{"language": "English", "interface": true, "audio": false, "subtitles": false}},
         {{"language": "Japanese", "interface": false, "audio": true, "subtitles": false}},
         {{"language": "Spanish - Latin America", "interface": false, "audio": false, "subtitles": true}}]',
       {SEEN});
    INSERT INTO itch_games (id, title, url, first_seen, last_seen) VALUES
      ('dev/pack', 'Itch Game', 'https://dev.itch.io/pack', {SEEN});
    INSERT INTO animesharing_threads (thread_id, raw_title, title, language,
      title_languages, url, first_seen, last_seen) VALUES
      (700, 'Shared', 'Shared', 'Other', '["Korean", "English"]',
       'https://www.anime-sharing.com/threads/700/', {SEEN}),
      (701, 'Upload', 'Upload', 'Japanese', '[]',
       'https://www.anime-sharing.com/threads/701/', {SEEN});
    INSERT INTO game_groups (src, id, group_key) VALUES
      ('steam', '900', 'steam:900'), ('itch', 'dev/pack', 'itch:dev/pack'),
      ('animesharing', '700', 'animesharing:700'),
      ('animesharing', '701', 'animesharing:701');
"""


def make_catalog(tmp_path: Path, *, groups: bool = True) -> Path:
    path = tmp_path / "catalog.db"
    store = CatalogStore(str(path))
    conn = store.conn
    with conn:
        _ = conn.executescript(
            f"""
            INSERT INTO f95_prefix_names (id, name, category) VALUES
              (1, 'Ren''Py', 'Engine'), (2, 'Completed', 'Status'), (3, 'Unity', 'Engine');
            INSERT INTO f95_tag_names (id, name) VALUES (10, 'big tits'), (11, 'sandbox');
            INSERT INTO lc_prefix_names (id, name) VALUES (9, 'RPGM'), (24, 'Abandoned');
            INSERT INTO f95_threads (thread_id, title, creator, version, ts, rating,
              prefixes, tags, cover_url, url, first_seen, last_seen) VALUES
              (100, 'Echo Park', 'EchoDev', 'v0.5', 1700000000, 4.6, '[1, 2]', '[10, 11]',
               'https://attachments.f95zone.to/2023/01/a.jpg', 'https://f95zone.to/threads/100/', {SEEN}),
              (200, 'Solo F95', 'Solo', '1.0', 1600000000, NULL, '[3]', '[]',
               NULL, 'https://f95zone.to/threads/200/', {SEEN});
            INSERT INTO f95_thread_details (thread_id, fetched_at, status, original_title,
              aliases, rating_count, external_ids) VALUES
              (100, '2026-01-01', 'ok', 'エコーパーク', '["Echo Town"]', 1200,
               '{{"steam": [{{"id": "943700"}}], "dlsite": [{{"id": "RJ01234567"}}]}}');
            INSERT INTO lc_threads (thread_id, title, creator, version, ts, tier, prefixes,
              tags, cover_url, url, first_seen, last_seen) VALUES
              (300, 'Echo Park LC', 'EchoDev', 'v0.6', 1710000000, 'Premium', '[9]',
               '["big-tits", "lc-only-tag"]', 'https://lewdcorner.com/attachments/a.1/',
               'https://lewdcorner.com/threads/300/', {SEEN}),
              (400, 'Only On LC', 'LcDev', '2.0', 1650000000, 'Free', '[9, 24]', '["big-tits"]',
               'https://lewdcorner.com/attachments/b.2/', 'https://lewdcorner.com/threads/400/', {SEEN});
            INSERT INTO lc_thread_details (thread_id, fetched_at, status, developer, released_at)
              VALUES (400, '2026-01-01', 'ok', 'LC Studio', '2022-03-04');
            INSERT INTO dlsite_works (product_id, site, title, title_en, circle, circle_en,
              released_at, cover_url, url, first_seen, last_seen) VALUES
              ('RJ01234567', 'maniax', '日本語タイトル', 'English Title', 'サークル', 'Circle EN',
               '2021-05-06 16:00:00', '//img.dlsite.jp/a.jpg', 'https://www.dlsite.com/', {SEEN}),
              ('RJ07654321', 'appx', 'スマホ版', NULL, 'サークル', NULL,
               '2021-05-06', NULL, 'https://www.dlsite.com/', {SEEN}),
              ('RJ09999999', 'maniax', 'Removed work', NULL, NULL, NULL,
               '2021-05-06', NULL, 'https://www.dlsite.com/', {SEEN});
            UPDATE dlsite_works SET removed_at = '2026-01-02' WHERE product_id = 'RJ09999999';
            INSERT INTO vndb_vns (vn_id, title, alttitle, developers, released, cover_url, url,
              first_seen, last_seen) VALUES
              ('v77', 'VN Title', '原題', '["VN Dev"]', '2020-01-02',
               'https://t.vndb.org/cv/1.jpg', 'https://vndb.org/v77', {SEEN}),
              ('v88', 'Planned VN', NULL, '[]', '2999-01-01', NULL, 'https://vndb.org/v88', {SEEN});
            INSERT INTO ryuu_posts (post_id, title, raw_title, developer, version, published_at,
              updated_at, cover_url, url, first_seen, last_seen) VALUES
              (5, 'Ryuu Game', '[ENG] Ryuu Game', 'Ryuu Dev', 'RJ01234567', '2019-02-03T00:00:00Z',
               '2026-06-01T00:00:00Z', 'https://www.ryuugames.com/c.jpg', 'https://www.ryuugames.com/?p=5', {SEEN});
            INSERT INTO links (src_a, id_a, src_b, id_b, origin) VALUES
              ('ryuugames', '5', 'steam', '111', 'ryuugames');
            """
        )
        if groups:
            _ = conn.executemany(
                "INSERT INTO game_groups (src, id, group_key) VALUES (?, ?, ?)",
                [
                    ("f95", "100", "f95:100"),
                    ("lc", "300", "f95:100"),
                    ("dlsite", "RJ01234567", "dlsite:RJ01234567"),
                    ("vndb", "v77", "dlsite:RJ01234567"),
                    ("f95", "200", "f95:200"),
                    ("lc", "400", "lc:400"),
                    ("vndb", "v88", "vndb:v88"),
                    ("ryuugames", "5", "ryuugames:5"),
                ],
            )
        else:
            _ = conn.execute("DROP TABLE game_groups")
    conn.close()
    return path


FOR_YOU_TAGS = {
    "rpg": ("rpg", "turn based combat", "fantasy", "monsters"),
    "sim": ("dating sim", "romance", "school", "harem"),
}


def add_tagged_games(catalog: Path, per_kind: int = 100, untagged: int = 0) -> None:
    """Role-playing games (thread 1000 on), dating sims (2000 on) and games
    without tags (3000 on), for the "For you" order.

    Each has 3 of the 4 tags of its kind, and every second one "animated". Every
    game has its own developer, and the first ones have the best rating.
    """
    names = [*FOR_YOU_TAGS["rpg"], *FOR_YOU_TAGS["sim"], "animated"]
    ids = {name: 100 + number for number, name in enumerate(names)}
    rows: list[tuple[int, str, str, float, str]] = []
    for start, kind in ((1000, "rpg"), (2000, "sim")):
        for number in range(per_kind):
            tags = [n for i, n in enumerate(FOR_YOU_TAGS[kind]) if i != number % 4]
            tags += ["animated"] if number % 2 else []
            rating = 4.5 - number / per_kind
            rows.append(_thread(start + number, kind, rating, (ids[t] for t in tags)))
    rows += [_thread(3000 + number, "plain", 4.0, ()) for number in range(untagged)]
    with closing(sqlite3.connect(catalog)) as conn, conn:
        _ = conn.executemany(
            "INSERT INTO f95_tag_names (id, name) VALUES (?, ?)",
            ((tag, name) for name, tag in ids.items()),
        )
        _ = conn.executemany(
            "INSERT INTO f95_threads (thread_id, title, creator, version, ts, rating, "
            + "prefixes, tags, url, first_seen, last_seen) VALUES "
            + "(?, ?, ?, '1', 1500000000, ?, '[]', ?, '', '', '')",
            rows,
        )
        if conn.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'game_groups'"
        ).fetchone():
            _ = conn.executemany(
                "INSERT INTO game_groups (src, id, group_key) VALUES ('f95', ?, ?)",
                ((str(row[0]), f"f95:{row[0]}") for row in rows),
            )


def _thread(
    thread: int, kind: str, rating: float, tags: Iterable[int]
) -> tuple[int, str, str, float, str]:
    title = f"{kind} {thread}"
    return (thread, title, f"Dev {thread}", rating, json.dumps(list(tags)))
