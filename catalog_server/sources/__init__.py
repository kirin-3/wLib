# SPDX-License-Identifier: GPL-3.0-or-later
"""Source adapters. Each one writes pages to the catalog as it goes and keeps
its cursor in state.sqlite, so an interrupted run resumes where it stopped."""

from .base import BackfillSource, Source, SourceContext, Yield
from .dlsite import DlsiteSource
from .dlsite_details import DlsiteDetailsSource
from .f95 import F95Source
from .f95_threads import F95ThreadsSource
from .lc import LcSource
from .lc_plus import LcPlusSource
from .lc_threads import LcThreadsSource
from .ryuugames import RyuugamesSource
from .vndb import VndbSource

__all__ = [
    "STEPS",
    "BackfillSource",
    "Source",
    "SourceContext",
    "Yield",
    "get_sources",
]

# Everything a run can collect, in run order: the app's SOURCES plus
# builder-only steps. Thread steps follow their feed so the browser keeps its
# proxy; lc_threads follows lc_plus so it reads the Plus threads found in the
# same run, and the browser switches once from the LC login to the guest view.
# dlsite_details follows dlsite: the same proxy, so the browser stays open.
STEPS: tuple[str, ...] = (
    "f95",
    "f95_threads",
    "lc",
    "lc_plus",
    "lc_threads",
    "dlsite",
    "dlsite_details",
    "ryuugames",
    "vndb",
)


def get_sources() -> dict[str, Source]:
    sources: list[Source] = [
        F95Source(),
        F95ThreadsSource(),
        LcSource(),
        LcPlusSource(),
        LcThreadsSource(),
        DlsiteSource(),
        DlsiteDetailsSource(),
        RyuugamesSource(),
        VndbSource(),
    ]
    return {source.name: source for source in sources}
