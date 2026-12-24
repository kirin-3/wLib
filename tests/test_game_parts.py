import pytest

from core import game_parts as gp


@pytest.mark.parametrize(
    ("left", "right", "same"),
    [
        ("Ep2", "Episode 2", True),
        ("S3", "season 3", True),
        ("Ch.4", "CHAPTER 4", True),
        ("P.4", "Part 4", True),
        ("PART 3", "Part-3", True),
        ("S3 Ep5", "Season 3 Episode 5", True),
        ("Kollege Days", " kollege days ", True),
        ("Season 2", "Episode 2", False),
        ("Season 2", "Season 3", False),
        ("Season 1", "Season 1 & 2", False),
        ("Kollege Days", "Season 1", False),
        ("", "", False),
    ],
)
def test_same_part(left, right, same):
    assert gp.same_part(left, right) is same


@pytest.mark.parametrize(
    "text", ["PS2", "v1.2p3", "Party 2", "1080p", "P2P", "33a", "Chapter", "E1.2", ""]
)
def test_text_that_names_no_part(text):
    assert gp.numbers_in_title(text) == []
    assert gp.heading_parts(text) == 0
    assert gp.part_key(text)[0] == "text"


@pytest.mark.parametrize(
    ("heading", "name"),
    [
        ("Season 2 (v0.8 - v0.14)", "Season 2"),
        ("Season 3 (v0.15+)", "Season 3"),
        ("PART 3", "Part 3"),
        ("[Chapter 3]", "Chapter 3"),
        ("Ep.2", "Episode 2"),
        ("Chapter 2.5", "Chapter 2.5"),
        ("Season 2: The Trip", "Season 2: The Trip"),
        ("SIDE STORY", "Side Story"),
        ("Kollege Days", "Kollege Days"),
    ],
)
def test_part_name(heading, name):
    assert gp.part_name(heading) == name


@pytest.mark.parametrize(
    ("text", "refs"),
    [
        ("Projekt: Passion [S3 v0.19]", [("season", 3)]),
        ("The Fiery Scion [P.4 v33a Public]", [("part", 4)]),
        ("S3v0.1", [("season", 3)]),
        # A range is the release of its last part.
        ("Ch. 1-4 v1.01", [("chapter", 4)]),
        ("Season 2 Ep. 5", [("season", 2), ("episode", 5)]),
        ("S2E5", [("season", 2), ("episode", 5)]),
        ("v0.21", []),
    ],
)
def test_numbers_in_title(text, refs):
    assert gp.numbers_in_title(text) == refs


def test_headings_that_name_several_parts():
    assert gp.heading_parts("Season 1 & 2 + Spin Off") > 1
    assert gp.heading_parts("Season 2 (v0.8 - v0.14)") == 1
    assert gp.heading_parts("Prologue") == 1
    assert gp.heading_parts("Uncensored") == 0
    assert gp.heading_parts("Steam version") == 0


@pytest.mark.parametrize(
    ("file", "title", "names", "part"),
    [
        ("ProjektPassion-S2-pc.zip", "Projekt: Passion", (), "Season 2"),
        ("Projekt_Season_2_pc.zip", "Projekt: Passion", (), "Season 2"),
        # The game's own name of the part is used.
        ("Projekt-S2.zip", "Projekt", ("Season 2 (old)",), "Season 2 (old)"),
        ("Fall-of-Grace-Chapter-2-0.5.zip", "Fall of Grace: Chapter 2", (), ""),
        (
            "Fall-of-Grace-Chapter-2-Ep3.zip",
            "Fall of Grace: Chapter 2",
            (),
            "Episode 3",
        ),
        ("Game-1.0.part1.rar", "Game", (), ""),
        ("Game-S2.part1.rar", "Game", (), "Season 2"),
        ("Season2.7z.001", "Game", (), "Season 2"),
        ("ProjektPassion-pc.zip", "Projekt: Passion", ("Season 1",), ""),
        (
            "ProjektPassion-KollegeDays-pc.zip",
            "Projekt: Passion",
            ("Season 1", "Kollege Days"),
            "Kollege Days",
        ),
        # The whole name, not a piece of another word.
        ("ProjektPassion-Daystar.zip", "Projekt: Passion", ("Days",), ""),
        # A name that the title has says nothing.
        ("ProjektPassion.zip", "Projekt: Passion", ("Passion",), ""),
        # A file with several parts names no single one.
        ("Game-Ep1-3.zip", "Game", (), ""),
    ],
)
def test_part_in_file_name(file, title, names, part):
    assert gp.part_in_file_name(file, title, names) == part


def test_file_on_its_own_can_be_the_current_part():
    assert gp.file_part_is_current("Season 4", "S4 v0.25", "") is True
    assert gp.file_part_is_current("Season 2", "S4 v0.25", "") is False
    assert gp.file_part_is_current("Kollege Days", "v1.2", "1.2") is True
    assert gp.file_part_is_current("Season 2", "", "") is False


def _target(target_id, label, kind="part"):
    return {"id": target_id, "label": label, "version_kind": kind}


def _plan(part, *, label="", version="", targets=(), **kwargs):
    plan = gp.plan_part_install(
        {"default_target_label": label, "version": version}, targets, part, **kwargs
    )
    return plan["mode"], plan["target_id"], plan["reason"]


def test_new_season_is_added_as_a_part():
    game = {"default_target_label": "Season 3", "version": "S3 v0.24"}
    plan = gp.plan_part_install(game, [], "Season 4", current=True)
    assert plan == {
        "mode": "part",
        "reason": "",
        "target_id": None,
        "name": "Season 4",
        "installed_name": "Season 3",
        "installed_name_required": False,
        "make_default": True,
    }


def test_update_of_the_installed_part():
    assert _plan("Season 3", label="Season 3") == ("update", None, "")
    # The part comes from the version when the default has no name.
    assert _plan("Season 3", version="S3 v0.18") == ("update", None, "")


def test_update_of_another_installed_part():
    targets = [_target(4, "S3"), _target(5, "Season 2", "kept")]
    assert _plan("Season 3", label="Season 1", targets=targets) == ("update", 4, "")
    # A version target is never an update destination.
    assert _plan("Season 2", label="Season 1", targets=targets)[0] == "part"


def test_ordinary_target_can_hold_the_part():
    targets = [_target(4, "Season 2", "")]
    assert _plan("Season 2", label="Season 3", targets=targets) == ("update", 4, "")


def test_unknown_installed_part_asks():
    assert _plan("Part 4", version="33a") == ("ask", None, "installed_unknown")


def test_file_without_a_part():
    assert _plan("", label="Season 3") == ("ask", None, "file_unnamed")
    assert _plan("", label="Main", targets=[_target(1, "Extra")])[0] == "ask"
    assert _plan("", version="1.0") == ("update", None, "")
    assert _plan("", label="Japanese") == ("update", None, "")


def test_default_version_of_an_older_default_part():
    assert _plan("Season 1", version="S3 v0.19", default_version="S1 v0.7") == (
        "update",
        None,
        "",
    )


def test_names_of_an_installed_part_without_a_name():
    game = {"default_target_label": "", "version": "S3 v0.18"}
    plan = gp.plan_part_install(game, [], "Season 4")
    assert plan["installed_name"] == "Season 3"
    assert plan["installed_name_required"] is True


def test_game_that_is_not_installed():
    assert _plan("Season 1", installed=False) == ("new", None, "")


@pytest.mark.parametrize(
    ("part", "latest", "outdated"),
    [
        ("Season 3", "S4 v0.25", True),
        ("Season 4", "S4 v0.25", False),
        # Newer than the last update check.
        ("Season 5", "S4 v0.25", False),
        ("Season 2", "Ep.5", False),
        ("Part 4", "34a", False),
        ("Kollege Days", "S4 v0.25", False),
        ("Season 3", "", False),
    ],
)
def test_part_is_outdated(part, latest, outdated):
    assert gp.part_is_outdated(part, latest) is outdated
