# SPDX-License-Identifier: GPL-3.0-or-later
"""Source provider registry and multi-source metadata resolution."""

from core.sources.base import (
    RESOLVED_FIELDS,
    Capability,
    SourceProvider,
    SourceRef,
    SourceValues,
    format_rating,
)
from core.sources.game_sources import (
    GameSourcesDetail,
    sources_for_game,
    sources_for_games,
    sources_for_games_detailed,
)
from core.sources.registry import (
    PROVIDER_IDS,
    PROVIDER_ORDER,
    PROVIDERS,
    all_providers,
    get_provider,
    identify_url,
    provider_order,
)
from core.sources.resolve import (
    apply_choice,
    choose,
    effective_primary,
    extract_f95_page_values,
    extract_lc_page_values,
    merge_source_values,
    normalize_cover_url,
    store_page_values_for_game,
    store_page_values_for_url,
    user_set_fields,
    values_equal,
)
from core.sources.service import (
    ResolveResult,
    SourceResolveService,
    resolve_games,
    snapshot_game_undo_fields,
    source_values_for_game,
)

__all__ = [
    "Capability",
    "GameSourcesDetail",
    "PROVIDER_IDS",
    "PROVIDER_ORDER",
    "PROVIDERS",
    "RESOLVED_FIELDS",
    "ResolveResult",
    "SourceProvider",
    "SourceRef",
    "SourceResolveService",
    "SourceValues",
    "all_providers",
    "apply_choice",
    "choose",
    "effective_primary",
    "extract_f95_page_values",
    "extract_lc_page_values",
    "format_rating",
    "get_provider",
    "identify_url",
    "merge_source_values",
    "normalize_cover_url",
    "provider_order",
    "resolve_games",
    "snapshot_game_undo_fields",
    "source_values_for_game",
    "sources_for_game",
    "sources_for_games",
    "sources_for_games_detailed",
    "store_page_values_for_game",
    "store_page_values_for_url",
    "user_set_fields",
    "values_equal",
]
