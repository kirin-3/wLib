# SPDX-License-Identifier: GPL-3.0-or-later
"""Windows has no RPG Maker Linux runner: every bridge method says so."""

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
