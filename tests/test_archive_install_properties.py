# SPDX-License-Identifier: GPL-3.0-or-later
"""Rules of the paths in an archive, checked with generated paths."""

import posixpath

from hypothesis import given
from hypothesis import strategies as st

from core.archive_install import ArchiveSafetyError, check_archive_entry_safe

# Mostly the parts of paths that try to leave the folder.
entries = st.text("ab. /\\:C~\x01", max_size=12)


@given(entries)
def test_an_accepted_path_stays_inside_the_folder(entry):
    try:
        check_archive_entry_safe(entry)
    except ArchiveSafetyError:
        return
    target = posixpath.join("/games/new", entry.replace("\\", "/"))
    assert posixpath.normpath(target).startswith("/games/new/")
