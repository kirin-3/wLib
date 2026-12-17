"""LC Plus detection after a catalog install."""

from core import lewdcorner_plus
from core.api import Api


def test_catalog_install_starts_lc_plus_detection(monkeypatch):
    api = Api()
    for name in (
        "_fill_lc_threads_from_catalog",
        "_fill_missing_f95_from_catalog",
        "_fill_thread_details_from_catalog",
    ):
        monkeypatch.setattr(api, name, lambda *_a, **_kw: 0)
    monkeypatch.setattr(api.source_resolver, "enqueue", lambda *_a, **_kw: None)
    triggers = []
    monkeypatch.setattr(
        lewdcorner_plus, "start", lambda trigger, **_kwargs: triggers.append(trigger)
    )

    api._on_catalog_installed()

    # "connect" keeps the 24-hour rule, so a catalog install never re-reads a recent tier.
    assert triggers == ["connect"]
