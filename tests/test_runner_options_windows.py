# SPDX-License-Identifier: GPL-3.0-or-later
"""Windows has no RPG Maker Linux runner: every bridge method says so."""

from core import database
from core.api import Api


def test_windows_refuses(monkeypatch):
    api = Api()
    monkeypatch.setattr("core.api_mixins.rpgm_runtime.is_linux", lambda: False)
    for result in (
        api.get_rpgmaker_runner_options({"targets": []}),
        api.get_nwjs_versions(),
        api.get_nwjs_downloads(),
        api.download_nwjs_version("0.90.0"),
        api.remove_nwjs_version("0.90.0"),
    ):
        assert result["success"] is False
        assert result["error_code"] == "unsupported_platform"
        assert "only available on Linux" in str(result["error"])
    assert api.get_nwjs_download_status()["state"] == "idle"
    assert api.cancel_nwjs_download()["error_code"] == "not_running"


def test_windows_names_the_custom_tool(monkeypatch):
    monkeypatch.setattr(
        database,
        "get_companion_tool",
        lambda tool_id: {"id": tool_id, "name": "Editor"},
    )
    monkeypatch.setattr("core.api_mixins.launch.is_linux", lambda: False)
    refused = Api().launch_companion_tool(1, 2)
    assert refused["error_code"] == "unsupported_platform"
    assert refused["error"] == "Editor is only available on Linux."
