import pytest

from core import steam_env


def test_discovery_accounts_and_running(tmp_path):
    root = tmp_path / ".local/share/Steam"
    (root / "userdata/123/config").mkdir(parents=True)
    (root / "userdata/456/config").mkdir(parents=True)
    (root / "config").mkdir()
    (root / "config/loginusers.vdf").write_text(
        '"users" { "76561197960265851" { "MostRecent" "1" } }'
    )
    assert steam_env.steam_root(tmp_path) == root
    assert steam_env.accounts(root) == ["123", "456"]
    assert steam_env.most_recent_account(root) == "123"
    proc = tmp_path / "proc"
    (proc / "42").mkdir(parents=True)
    (proc / "42/comm").write_text("steam\n")
    (root / "steam.pid").write_text("42")
    assert steam_env.steam_running(root, proc)
    (proc / "42/comm").write_text("other")
    assert not steam_env.steam_running(root, proc, tmp_path)
    (tmp_path / ".steam").mkdir()
    (tmp_path / ".steam/steam.pid").write_text("42")
    (proc / "42/comm").write_text("steam")
    assert steam_env.steam_running(root, proc, tmp_path)


def test_flatpak_and_deck(tmp_path, monkeypatch):
    (tmp_path / ".var/app/com.valvesoftware.Steam").mkdir(parents=True)
    assert steam_env.flatpak_steam_only(tmp_path)
    release = tmp_path / "os-release"
    release.write_text("ID=steamos\n")
    monkeypatch.delenv("WLIB_STEAM_DECK", raising=False)
    assert steam_env.is_deck(release)
    monkeypatch.setenv("WLIB_STEAM_DECK", "0")
    assert not steam_env.is_deck(release)
    monkeypatch.setenv("WLIB_STEAM_DECK", "1")
    assert steam_env.is_deck(release)
    assert steam_env.effective_mode(None, True) == "all-installed"
    assert steam_env.effective_mode(None, False) == "off"
    assert steam_env.effective_mode("marked", True) == "marked"
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "gamescope")
    assert steam_env.gaming_mode()


def _steam_root_with_users(tmp_path, vdf: bytes | None, *accounts: int):
    root = tmp_path / "Steam"
    for account in accounts:
        (root / f"userdata/{account}/config").mkdir(parents=True)
    (root / "config").mkdir(parents=True)
    if vdf is not None:
        (root / "config/loginusers.vdf").write_bytes(vdf)
    return root


def _steam_id(account: int) -> int:
    return 76561197960265728 + account


def test_account_names_read_the_profile_name(tmp_path):
    vdf = f'''\ufeff// a comment with "quotes" and {{
"users"
{{
    "{_steam_id(1)}"
    {{
        "AccountName"   "login_one"
        "PersonaName"   "A \\"b\\" \\\\ }}{{ Ünï 猫"
        "MostRecent"    "0"
    }}
    "{_steam_id(2)}"
    {{
        "AccountName"   "login_two"
        "PersonaName"   " \\t "
        "mostrecent"    "1"
    }}
    "{_steam_id(3)}" {{ "MostRecent" "0" }}
    "{_steam_id(4)}" {{ "PersonaName" "No folder here" }}
}}
'''.encode()
    root = _steam_root_with_users(tmp_path, vdf, 1, 2, 3)
    # Profile name first; the sign-in name only when there is none.
    assert steam_env.account_names(root) == {
        "1": 'A "b" \\ }{ Ünï 猫',
        "2": "login_two",
    }
    # A brace in a name does not hide the most recent account.
    assert steam_env.most_recent_account(root) == "2"


def test_account_names_survive_bad_files(tmp_path):
    user = str(_steam_id(1)).encode()
    cases = {
        "missing": (None, {}),
        "empty": (b"", {}),
        "not_vdf": (b'\x00\xff\xfe{{{}}}"', {}),
        "bad_bytes": (
            b'"users" { "' + user + b'" { "PersonaName" "caf\xe9" } }',
            {"1": "caf\ufffd"},
        ),
        "cut_off": (b'"users" { "' + user + b'" { "PersonaName" "Kept" "Acc', "Kept"),
        "control_characters": (
            b'"users" { "' + user + b'" { "PersonaName" "a\\nb\x07\xe2\x80\xaec" } }',
            {"1": "a bc"},
        ),
    }
    for name, (vdf, expected) in cases.items():
        root = _steam_root_with_users(tmp_path / name, vdf, 1)
        if isinstance(expected, str):
            expected = {"1": expected}
        assert steam_env.account_names(root) == expected, name
        assert steam_env.most_recent_account(root) is None, name
    long_name = b'"users" { "' + user + b'" { "PersonaName" "' + b"x" * 500 + b'" } }'
    root = _steam_root_with_users(tmp_path / "long", long_name, 1)
    assert steam_env.account_names(root) == {"1": "x" * 64}


@pytest.mark.parametrize(
    ("value", "app_id"),
    [
        (str(3000000001 << 32 | 0x02000000), 3000000001),  # A shortcut.
        ("620", 620),  # A Steam game.
        ("0", 0),
        ("", 0),
        ("wlib", 0),
    ],
)
def test_launched_app_id(monkeypatch, value, app_id):
    monkeypatch.delenv("WLIB_HOST_SteamGameId", raising=False)
    monkeypatch.setenv("SteamGameId", value)
    assert steam_env.launched_app_id() == app_id
    # The Flatpak script passes it under its own name.
    monkeypatch.delenv("SteamGameId")
    monkeypatch.setenv("WLIB_HOST_SteamGameId", value)
    assert steam_env.launched_app_id() == app_id
