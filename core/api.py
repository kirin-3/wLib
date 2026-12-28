# SPDX-License-Identifier: GPL-3.0-or-later
"""The PyWebView bridge class.

``Api`` only combines the feature mixins in ``core/api_mixins/``. Put a new method in
the mixin for its feature, or in ``ApiBase`` (``core/api_mixins/base.py``) when two or
more mixins use it."""

from __future__ import annotations

from core.api_mixins.app_update import AppUpdateMixin
from core.api_mixins.data_folder import DataFolderMixin
from core.api_mixins.artwork import ArtworkMixin
from core.api_mixins.closing import ClosingMixin
from core.api_mixins.download_policy import DownloadPolicyMixin
from core.api_mixins.discover import DiscoverMixin
from core.api_mixins.discover_hidden import DiscoverHiddenMixin
from core.api_mixins.discover_searches import DiscoverSearchesMixin
from core.api_mixins.discover_seen import DiscoverSeenMixin
from core.api_mixins.discover_taste import DiscoverTasteMixin
from core.api_mixins.dlsite import DlsiteMixin
from core.api_mixins.downloads import DownloadsMixin
from core.api_mixins.extension import ExtensionMixin
from core.api_mixins.field_preferences import FieldPreferencesMixin
from core.api_mixins.game_tools import GameToolsMixin
from core.api_mixins.language import LanguageMixin
from core.api_mixins.launch import LaunchMixin
from core.api_mixins.library import LibraryMixin
from core.api_mixins.login import LoginMixin
from core.api_mixins.match_review import MatchReviewMixin
from core.api_mixins.mods import ModsMixin
from core.api_mixins.native_drop import NativeDropMixin
from core.api_mixins.onboarding import OnboardingMixin
from core.api_mixins.recipes import RecipesMixin
from core.api_mixins.rpgm_runtime import RpgmRuntimeMixin
from core.api_mixins.runtimes import RuntimesMixin
from core.api_mixins.saves import SavesMixin
from core.api_mixins.schedule import ScheduleMixin
from core.api_mixins.settings import SettingsMixin
from core.api_mixins.sources import SourcesMixin
from core.api_mixins.stats import StatsMixin
from core.api_mixins.storage import StorageMixin
from core.api_mixins.sync import SyncMixin
from core.api_mixins.tag_policy import TagPolicyMixin
from core.api_mixins.tracking import TrackingMixin
from core.api_mixins.updates import UpdatesMixin
from core.api_mixins.web_media import WebMediaMixin
from core.api_mixins.base import ApiBase
from core.app_version import APP_VERSION as APP_VERSION
from core.versions import normalize_version as normalize_version


class Api(
    # Before DiscoverMixin, which they extend.
    MatchReviewMixin,
    DiscoverHiddenMixin,
    DiscoverTasteMixin,
    DiscoverSeenMixin,
    DiscoverMixin,
    DiscoverSearchesMixin,
    # Before LibraryMixin, which they extend.
    NativeDropMixin,
    ArtworkMixin,
    LibraryMixin,
    SyncMixin,
    ClosingMixin,
    LanguageMixin,
    LoginMixin,
    ExtensionMixin,
    LaunchMixin,
    # Before UpdatesMixin and AppUpdateMixin, which it extends.
    ScheduleMixin,
    UpdatesMixin,
    GameToolsMixin,
    RuntimesMixin,
    RpgmRuntimeMixin,
    DownloadsMixin,
    DlsiteMixin,
    SavesMixin,
    # Before AppUpdateMixin, which it extends.
    DataFolderMixin,
    # Before SettingsMixin, which it extends.
    AppUpdateMixin,
    SettingsMixin,
    SourcesMixin,
    FieldPreferencesMixin,
    TagPolicyMixin,
    TrackingMixin,
    DownloadPolicyMixin,
    OnboardingMixin,
    StatsMixin,
    StorageMixin,
    WebMediaMixin,
    # Before ModsMixin, which it extends.
    RecipesMixin,
    ModsMixin,
    ApiBase,
):
    """The object that PyWebView lists on ``window.pywebview.api``."""
