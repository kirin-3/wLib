import pytest

from core.display_server import (
    DisplayPlan,
    display_env_changes,
    effective_mode,
    normalize_game_value,
    normalize_setting_value,
)


@pytest.mark.parametrize(
    ("value", "game", "setting"),
    [
        ("default", "default", "auto"),
        ("auto", "auto", "auto"),
        ("x11", "x11", "x11"),
        ("wayland", "wayland", "wayland"),
        ("mir", "default", "auto"),
        (None, "default", "auto"),
    ],
)
def test_normalize_modes(value, game, setting):
    assert normalize_game_value(value) == game
    assert normalize_setting_value(value) == setting


@pytest.mark.parametrize("mode", ["auto", "x11", "wayland"])
def test_effective_mode(mode):
    assert effective_mode("default", mode) == mode
    assert effective_mode(mode, "mir") == mode


def test_auto_override_wins_over_global_setting():
    assert effective_mode("auto", "wayland") == "auto"


@pytest.mark.parametrize("session", ["x11", "wayland"])
def test_x11_display_plan(session):
    env = {"DISPLAY": ":1", "XDG_SESSION_TYPE": session}
    if session == "wayland":
        env.update(
            WAYLAND_DISPLAY="wayland-0",
            WAYLAND_SOCKET="4",
            PROTON_ENABLE_WAYLAND="1",
            PROTON_USE_WAYLAND="1",
        )

    plan = display_env_changes("x11", env, "proton")

    assert plan.error is None
    assert plan.set == {
        "XDG_SESSION_TYPE": "x11",
        "SDL_VIDEODRIVER": "x11",
        "SDL_VIDEO_DRIVER": "x11",
        "GDK_BACKEND": "x11",
        "QT_QPA_PLATFORM": "xcb",
        "ELECTRON_OZONE_PLATFORM_HINT": "x11",
    }
    assert set(plan.unset) == {
        "WAYLAND_DISPLAY",
        "WAYLAND_SOCKET",
        "PROTON_ENABLE_WAYLAND",
        "PROTON_USE_WAYLAND",
    }
    assert plan.argv_extra == ()


@pytest.mark.parametrize("display", [{}, {"DISPLAY": ""}])
def test_x11_without_x_display(display):
    plan = display_env_changes(
        "x11", {"WAYLAND_DISPLAY": "wayland-0", **display}, "native"
    )
    assert plan.error == "display_x11_unavailable"


@pytest.fixture
def wayland_env(tmp_path):
    (tmp_path / "wayland-0").touch()
    return {
        "DISPLAY": ":1",
        "XDG_RUNTIME_DIR": str(tmp_path),
        "WAYLAND_DISPLAY": "wayland-0",
    }


@pytest.mark.parametrize("driver_dir", ["lib", "lib64", "files/lib"])
@pytest.mark.parametrize("has_driver", [False, True])
@pytest.mark.parametrize("runtime", ["wine", "proton"])
def test_wayland_wine_and_proton(
    wayland_env, tmp_path, monkeypatch, driver_dir, has_driver, runtime
):
    monkeypatch.setattr("core.display_server.is_flatpak", lambda: False)
    wine = tmp_path / "bin" / "wine"
    wine.parent.mkdir()
    wine.touch()
    if has_driver:
        driver = tmp_path / driver_dir / "wine/x86_64-unix/winewayland.so"
        driver.parent.mkdir(parents=True)
        driver.touch()

    plan = display_env_changes("wayland", wayland_env, runtime, wine_path=str(wine))

    if runtime == "proton":
        assert plan.set["PROTON_ENABLE_WAYLAND"] == "1"
        assert not plan.unset
    else:
        assert "PROTON_ENABLE_WAYLAND" not in plan.set
        assert plan.unset == (("DISPLAY",) if has_driver else ())
        assert bool(plan.log) == (not has_driver)


@pytest.mark.parametrize(
    "args", [[], ["--ozone-platform=x11"], ["--ozone-platform", "x11"]]
)
def test_wayland_nwjs(wayland_env, args):
    plan = display_env_changes("wayland", wayland_env, "nwjs", user_args=args)
    assert plan.argv_extra == (() if args else ("--ozone-platform-hint=auto",))
    assert plan.set == {
        "SDL_VIDEODRIVER": "wayland,x11",
        "SDL_VIDEO_DRIVER": "wayland,x11",
        "GDK_BACKEND": "wayland,x11",
        "QT_QPA_PLATFORM": "wayland;xcb",
        "ELECTRON_OZONE_PLATFORM_HINT": "auto",
    }


def test_wayland_without_wayland_socket(tmp_path):
    env = {
        "DISPLAY": ":1",
        "XDG_RUNTIME_DIR": str(tmp_path),
        "WAYLAND_DISPLAY": "wayland-0",
    }
    assert display_env_changes("wayland", env, "proton") == DisplayPlan(
        log=["Display mode skipped: no Wayland display found"]
    )


def test_auto_keeps_environment(wayland_env):
    assert display_env_changes("auto", wayland_env, "nwjs") == DisplayPlan()


@pytest.mark.parametrize(
    "version", ["7, 4, 4, vc_version", "7, 5, 0, vc_version", "8, 3, 7, 0"]
)
def test_wayland_keeps_legacy_renpy_sdl_defaults(wayland_env, tmp_path, version):
    engine = tmp_path / "renpy"
    engine.mkdir()
    (engine / "__init__.py").write_text(
        f"version_tuple = ({version})\n", encoding="utf-8"
    )

    plan = display_env_changes("wayland", wayland_env, "native", game_dir=str(tmp_path))

    expected = None if version.startswith("7, 4,") else "wayland,x11"
    assert plan.set.get("SDL_VIDEODRIVER") == expected
    assert plan.set.get("SDL_VIDEO_DRIVER") == expected
    assert plan.set["QT_QPA_PLATFORM"] == "wayland;xcb"
    assert bool(plan.log) == (expected is None)
    assert (
        display_env_changes("x11", wayland_env, "native", game_dir=str(tmp_path)).set[
            "SDL_VIDEODRIVER"
        ]
        == "x11"
    )
