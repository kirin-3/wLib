# SPDX-License-Identifier: GPL-3.0-or-later
"""Which filesystem holds a path, and whether it is on the network.

Standard library only: the data folder step (core/data_folder.py) runs before
the rest of wLib is imported.
"""

from __future__ import annotations

import ctypes
import ntpath
import os
import re
from typing import cast

NETWORK_FS_TYPES = frozenset(
    {
        "nfs",
        "nfs4",
        "cifs",
        "smb3",
        "smbfs",
        "9p",
        "afs",
        "ceph",
        "glusterfs",
        "fuse.glusterfs",
        "fuse.sshfs",
        "fuse.rclone",
        "fuse.davfs2",
        "fuse.gvfsd-fuse",
        "fuse.smbnetfs",
        "fuse.kio-fuse",
        "fuse.curlftpfs",
        "fuse.s3fs",
        "davfs",
    }
)


def _unescape_mountinfo(field: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), field)


def filesystem_type(path: str, mountinfo: str = "/proc/self/mountinfo") -> str:
    """Filesystem type of the Linux mount holding `path` ("" when unknown).

    Uses the deepest mount point containing the nearest existing ancestor, so
    a library folder that does not exist yet still resolves to its drive.
    """
    probe = os.path.abspath(os.path.expanduser(path or ""))
    while probe and not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    probe = os.path.realpath(probe)
    best, best_type = "", ""
    try:
        with open(mountinfo, encoding="utf-8", errors="replace") as f:
            for line in f:
                pre, sep, post = line.partition(" - ")
                fields = pre.split()
                if not sep or len(fields) < 5 or not post.split():
                    continue
                mount_point = _unescape_mountinfo(fields[4])
                if mount_point != "/" and not (
                    probe == mount_point
                    or probe.startswith(mount_point.rstrip("/") + "/")
                ):
                    continue
                # Later lines are mounted over earlier ones at the same point.
                if len(mount_point) >= len(best):
                    best, best_type = mount_point, post.split()[0]
    except OSError:
        return ""
    return best_type


def is_network_filesystem(path: str, *, windows: bool) -> bool:
    if windows:
        return _windows_network_filesystem(path)
    return filesystem_type(path).lower() in NETWORK_FS_TYPES


def is_unc_path(path: str) -> bool:
    r"""True for `\\server\share`, also in its `\\?\UNC\` form."""
    probe = path.replace("/", "\\")
    if probe[:8].casefold() == "\\\\?\\unc\\":
        return True
    return probe.startswith("\\\\") and not probe.startswith(("\\\\.\\", "\\\\?\\"))


def _windows_network_filesystem(path: str) -> bool:
    if is_unc_path(path):
        return True
    probe = path.replace("/", "\\").removeprefix("\\\\?\\")
    if probe.startswith("\\\\"):
        return False
    try:
        probe = ntpath.abspath(probe)
        while not os.path.isdir(probe):
            parent = ntpath.dirname(probe)
            if parent == probe:
                return False
            probe = parent
        load_dll = cast(type[ctypes.CDLL], getattr(ctypes, "WinDLL"))
        kernel = load_dll("kernel32")
        volume_path = kernel.GetVolumePathNameW
        volume_path.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32)
        volume_path.restype = ctypes.c_int
        drive_type = kernel.GetDriveTypeW
        drive_type.argtypes = (ctypes.c_wchar_p,)
        drive_type.restype = ctypes.c_uint32
        root = ctypes.create_unicode_buffer(32768)
        if not volume_path(probe, root, len(root)):
            return False
        return cast(int, drive_type(ctypes.wstring_at(root))) == 4  # DRIVE_REMOTE
    except (AttributeError, OSError, ValueError, ctypes.ArgumentError):
        return False
