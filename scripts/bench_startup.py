"""Measure how long wLib takes to start until the Library is on screen.

Linux only. Each round starts the real desktop app twice on a copy of a data
folder:

- cold: wLib's caches are empty. The WebView profile (HTTP, code and GPU
  caches, local storage) and the wLib cache folder start empty, and the app
  files (Python runtime, .venv with Qt, core/, ui/dist, or /opt/wlib) and the
  data copy are dropped from the OS page cache (posix_fadvise DONTNEED, no
  root needed). The font and GPU shader caches that all desktop apps share
  are linked in from your real cache folder; --empty-system-caches leaves
  them out too.
- warm: a second start on the same folders, so every cache the cold start
  filled is used.

The script reads the page over the Qt WebEngine remote-debugging port. A
small probe in the page records, on each animation frame, when the Library
shows game cards (or its empty state) and when every cover in view has
loaded. Times count from the moment the process is spawned.

Metrics (ms after spawn):
  debug_port     Qt WebEngine answers on the debug port
  page_start     the UI page starts to load (navigation start)
  first_paint    first contentful paint
  library_shown  the Library shows game cards, no loading skeletons
  covers_loaded  every cover in view has loaded: the main result
  lcp            largest contentful paint, read 1 s after covers_loaded

By default the copy turns off network work at start (update checks, catalog
download, library sync) so the numbers do not depend on the network. Pass
--keep-network to keep the copied settings as they are.

Examples:
  .venv/bin/python scripts/bench_startup.py
  .venv/bin/python scripts/bench_startup.py --app installed --rounds 5
  .venv/bin/python scripts/bench_startup.py --json out.json --screenshots shots/
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import signal
import socket
import sqlite3
import statistics
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.host_platform import get_data_dir  # noqa: E402

INSTALLED_LAUNCHER = Path("/opt/wlib/wlib")
EXTENSION_PORT = 8183
MIN_AVAILABLE_RAM_BYTES = 3 * 1024**3
POLL_SECONDS = 0.05
SETTLE_SECONDS = 1.0
STOP_TIMEOUT_SECONDS = 30.0

# Top-level data folder entries the copy leaves out: large, not read at start,
# or caches the cold start must not get (webview).
SKIP_DATA_ENTRIES = {
    "prefix",
    "proton",
    "webview",
    "logs",
    "db-backups",
    "bepinex-cache",
    "wlib.db",
    "wlib.db-wal",
    "wlib.db-shm",
    ".wlib-instance.lock",
}

# Caches every app on the desktop shares, not wLib's own. Cold runs link them
# from the real XDG_CACHE_HOME unless --empty-system-caches is given, so a
# cold start does not also rebuild the font cache or Mesa's shader cache.
SHARED_CACHE_NAMES = (
    "fontconfig",
    "mesa_shader_cache",
    "mesa_shader_cache_db",
    "mesa_shader_cache_sf",
    "radv_builtin_shaders",
    "nvidia",
)

METRICS = (
    "debug_port",
    "page_start",
    "first_paint",
    "library_shown",
    "covers_loaded",
    "lcp",
)

# Runs in the page on every probe. It installs itself once per page load,
# then checks the Library on each animation frame until the covers are in.
PROBE_JS = r"""
(() => {
  const b = window.__wlibBench || (window.__wlibBench = (() => {
    const s = {
      installedAt: performance.now(), shownAt: null, coversAt: null,
      shownLate: false, coversLate: false, lcp: null, lcpError: null,
      cards: 0, coversInView: 0, coversPending: 0, emptyLibrary: false,
    };
    try {
      new PerformanceObserver((list) => {
        const entries = list.getEntries();
        const last = entries[entries.length - 1];
        if (!last) return;
        const el = last.element;
        s.lcp = {
          t: last.startTime, size: last.size,
          el: el ? (el.tagName.toLowerCase() + "." + String(el.className || "")).slice(0, 60) : "",
        };
      }).observe({ type: "largest-contentful-paint", buffered: true });
    } catch (e) { s.lcpError = String(e); }
    const visible = (el) => {
      const r = el.getBoundingClientRect();
      return r.width > 0 && r.height > 0 && r.bottom > 0 && r.right > 0
        && r.top < innerHeight && r.left < innerWidth;
    };
    let first = true;
    const check = (now) => {
      const cards = document.querySelectorAll("[data-game-id]");
      const empty = !!document.querySelector(".library-first-run");
      const skeleton = !!document.querySelector(".library-skeletons");
      s.cards = cards.length;
      s.emptyLibrary = empty;
      if (s.shownAt === null && !skeleton && (cards.length > 0 || empty)) {
        s.shownAt = now;
        s.shownLate = first;
      }
      if (s.shownAt !== null) {
        let inView = 0, pending = 0;
        for (const card of cards) {
          if (!visible(card)) continue;
          for (const img of card.querySelectorAll("img:not(.cover-anim)")) {
            if (!visible(img)) continue;
            inView++;
            if (!img.complete) pending++;
          }
          for (const c of card.querySelectorAll("canvas")) {
            if (!visible(c)) continue;
            inView++;
            // A cover canvas keeps the 300x150 default size until its frame is drawn.
            if (c.width === 300 && c.height === 150) pending++;
          }
        }
        s.coversInView = inView;
        s.coversPending = pending;
        if (pending === 0) {
          s.coversAt = now;
          s.coversLate = first;
          return;
        }
      }
      first = false;
      requestAnimationFrame(check);
    };
    requestAnimationFrame(check);
    return s;
  })());
  return Object.assign({}, b, {
    perfNow: performance.now(),
    timeOrigin: performance.timeOrigin,
    href: location.href,
    fcp: (performance.getEntriesByName("first-contentful-paint")[0] || {}).startTime ?? null,
  });
})()
"""


class CdpError(RuntimeError):
    pass


class CdpClient:
    """A minimal Chrome DevTools Protocol client over a stdlib WebSocket."""

    def __init__(self, ws_url: str, timeout: float = 10.0) -> None:
        parts = urllib.parse.urlsplit(ws_url)
        host = parts.hostname or "127.0.0.1"
        port = parts.port or 80
        self._sock: socket.socket = socket.create_connection(
            (host, port), timeout=timeout
        )
        self._buf: bytes = b""
        self._next_id: int = 0
        key = base64.b64encode(os.urandom(16)).decode()
        path = parts.path + (f"?{parts.query}" if parts.query else "")
        request = (
            f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\n"
            + "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            + f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
        )
        self._sock.sendall(request.encode())
        head = self._read_until(b"\r\n\r\n")
        status = head.split(b"\r\n", 1)[0]
        if b" 101 " not in status:
            raise CdpError(
                f"WebSocket handshake failed: {status.decode(errors='replace')}"
            )

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass

    def _read_until(self, marker: bytes) -> bytes:
        while marker not in self._buf:
            chunk = self._sock.recv(65536)
            if not chunk:
                raise CdpError("connection closed")
            self._buf += chunk
        head, self._buf = self._buf.split(marker, 1)
        return head

    def _read_exact(self, size: int) -> bytes:
        while len(self._buf) < size:
            chunk = self._sock.recv(max(65536, size - len(self._buf)))
            if not chunk:
                raise CdpError("connection closed")
            self._buf += chunk
        data, self._buf = self._buf[:size], self._buf[size:]
        return data

    def _send_frame(self, opcode: int, data: bytes) -> None:
        header = bytearray([0x80 | opcode])
        size = len(data)
        if size < 126:
            header.append(0x80 | size)
        elif size < 65536:
            header.append(0x80 | 126)
            header += struct.pack("!H", size)
        else:
            header.append(0x80 | 127)
            header += struct.pack("!Q", size)
        mask = os.urandom(4)
        header += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self._sock.sendall(bytes(header) + masked)

    def _recv_message(self) -> str:
        parts: list[bytes] = []
        while True:
            first, second = self._read_exact(2)
            opcode = first & 0x0F
            size = second & 0x7F
            if size == 126:
                size = struct.unpack("!H", self._read_exact(2))[0]
            elif size == 127:
                size = struct.unpack("!Q", self._read_exact(8))[0]
            mask = self._read_exact(4) if second & 0x80 else b""
            payload = self._read_exact(size)
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 0x8:
                raise CdpError("page closed the connection")
            if opcode == 0x9:
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:
                continue
            parts.append(payload)
            if first & 0x80:
                return b"".join(parts).decode()

    def call(
        self, method: str, params: dict[str, object] | None = None
    ) -> dict[str, object]:
        self._next_id += 1
        message_id = self._next_id
        message = {"id": message_id, "method": method, "params": params or {}}
        self._send_frame(0x1, json.dumps(message).encode())
        while True:
            reply = json.loads(self._recv_message())
            if not isinstance(reply, dict) or reply.get("id") != message_id:
                continue  # an event
            if "error" in reply:
                raise CdpError(f"{method} failed: {reply['error']}")
            result = reply.get("result")
            return result if isinstance(result, dict) else {}

    def evaluate(self, expression: str) -> object:
        result = self.call(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True, "awaitPromise": True},
        )
        if "exceptionDetails" in result:
            raise CdpError(f"page error: {result['exceptionDetails']}")
        value = result.get("result")
        return value.get("value") if isinstance(value, dict) else None


@dataclass
class ClockMap:
    """Maps page time (performance.now) to seconds after spawn."""

    rtt: float = float("inf")
    offset: float = 0.0  # spawn seconds = offset + page_ms / 1000

    def update(self, send: float, recv: float, page_now_ms: float) -> None:
        if recv - send < self.rtt:
            self.rtt = recv - send
            self.offset = (send + recv) / 2 - page_now_ms / 1000

    def to_ms(self, page_ms: float) -> float:
        return (self.offset + page_ms / 1000) * 1000


@dataclass
class RunResult:
    mode: str
    round: int
    ok: bool
    error: str = ""
    metrics: dict[str, float] = field(default_factory=dict)
    notes: dict[str, object] = field(default_factory=dict)


def fail(message: str) -> None:
    print(f"error: {message}", file=sys.stderr)
    raise SystemExit(2)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
        return port


def port_in_use(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def available_ram() -> int:
    with open("/proc/meminfo", encoding="ascii") as meminfo:
        for line in meminfo:
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) * 1024
    return 0


def evict_from_page_cache(paths: list[Path]) -> tuple[int, int]:
    """Drop the files' clean pages from the OS page cache. Returns (files, bytes)."""
    os.sync()  # dirty pages cannot be dropped
    seen: set[tuple[int, int]] = set()
    files = 0
    total = 0

    def evict(path: str) -> None:
        nonlocal files, total
        try:
            info = os.stat(path)
        except OSError:
            return
        key = (info.st_dev, info.st_ino)
        if key in seen:
            return
        seen.add(key)
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
        except OSError:
            return
        try:
            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
            files += 1
            total += info.st_size
        except OSError:
            pass
        finally:
            os.close(fd)

    for root in paths:
        if root.is_file():
            evict(str(root))
            continue
        for folder, _dirs, names in os.walk(root, followlinks=False):
            for name in names:
                full = os.path.join(folder, name)
                if not os.path.islink(full):
                    evict(full)
    return files, total


def python_runtime_paths(python: Path) -> list[Path]:
    """The interpreter, its shared library and its standard library."""
    code = (
        "import json, os, sys, sysconfig; "
        "lib = os.path.join(sysconfig.get_config_var('LIBDIR') or '', "
        "sysconfig.get_config_var('LDLIBRARY') or ''); "
        "print(json.dumps([os.path.realpath(sys.executable), lib, "
        "sysconfig.get_paths()['stdlib']]))"
    )
    out = subprocess.run(
        [str(python), "-c", code], capture_output=True, text=True, check=True
    )
    paths = json.loads(out.stdout)
    return [Path(p) for p in paths if isinstance(p, str) and p and os.path.exists(p)]


def link_shared_caches(cache_dir: Path) -> list[str]:
    """Link the desktop's shared caches into the run's XDG_CACHE_HOME."""
    real = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    linked: list[str] = []
    for name in SHARED_CACHE_NAMES:
        source = real / name
        if source.is_dir():
            (cache_dir / name).symlink_to(source, target_is_directory=True)
            linked.append(name)
    return linked


def app_command(app: str) -> tuple[list[str], list[Path]]:
    """The command to start wLib and the app files to evict for a cold start."""
    if app == "installed":
        if not INSTALLED_LAUNCHER.exists():
            fail(f"{INSTALLED_LAUNCHER} not found")
        return [str(INSTALLED_LAUNCHER)], [INSTALLED_LAUNCHER.parent]
    python = ROOT / ".venv" / "bin" / "python"
    if not python.exists():
        fail("no .venv: run `uv sync` first")
    index = ROOT / "ui" / "dist" / "index.html"
    if not index.exists():
        fail("no ui/dist: run `cd ui && npm run build` first")
    newest_src = max(
        (p.stat().st_mtime for p in (ROOT / "ui" / "src").rglob("*") if p.is_file()),
        default=0.0,
    )
    if newest_src > index.stat().st_mtime:
        print(
            "warning: ui/src is newer than ui/dist. Run `cd ui && npm run build` to measure it."
        )
    evict = [ROOT / "main.py", ROOT / "core", ROOT / "ui" / "dist", ROOT / ".venv"]
    evict.extend(python_runtime_paths(python))
    return [str(python), str(ROOT / "main.py")], evict


# Runs in a child Python with WLIB_DATA_DIR set, because core.database reads
# the data folder when it is imported. argv: repo root, games, seed.
MOCK_LIBRARY_CODE = """
import sys
root = sys.argv[1]
sys.path[:0] = [root, root + "/scripts"]
import bench_library_scale as scale
from PyQt6.QtGui import QGuiApplication
from core import cover_cards, database
from core.api_mixins.base import SOURCE_TAGS_MERGED_ONCE_SETTING, SOURCES_RESOLVED_ONCE_SETTING
database.init_db()
for key, value in (
    (SOURCES_RESOLVED_ONCE_SETTING, "1"),
    (SOURCE_TAGS_MERGED_ONCE_SETTING, "1"),
    ("onboarding", "done"),
    ("catalog_enabled", "0"),
):
    database.update_setting(key, value)
games, seed = int(sys.argv[2]), int(sys.argv[3])
_ = scale.seed_library(scale.make_game_specs(games, seed), 0.1, seed)
_app = QGuiApplication.instance() or QGuiApplication([sys.argv[0]])
if not cover_cards.webp_writer_available():
    print("skipping card copies: Qt has no WebP writer")
else:
    sources = cover_cards.pending_sources()
    made = 0
    for source in sources:
        still, _anim = cover_cards.make_card_copies(source)
        made += int(still)
    print(f"made {made}/{len(sources)} card copies")
"""


def build_mock_library(target: Path, games: int, seed: int) -> None:
    """A generated library from scripts/bench_library_scale.py: real JPEG
    covers (600 to 1920 px wide) and animated GIFs for 10 % of the games."""
    python = ROOT / ".venv" / "bin" / "python"
    env = {k: v for k, v in os.environ.items() if k != "DEV_MODE"}
    env["WLIB_DATA_DIR"] = str(target)
    env["QT_QPA_PLATFORM"] = "offscreen"
    started = time.monotonic()
    _ = subprocess.run(
        [str(python), "-c", MOCK_LIBRARY_CODE, str(ROOT), str(games), str(seed)],
        env=env,
        cwd=ROOT,
        check=True,
    )
    print(f"built {games} mock games in {time.monotonic() - started:.1f} s")


def prepare_base_data(source: Path, base: Path, keep_network: bool) -> int:
    """Copy the data folder once. Returns the number of games."""
    if not (source / "wlib.db").exists():
        fail(f"no wlib.db in {source}")

    def ignore(folder: str, names: list[str]) -> set[str]:
        if Path(folder) == source:
            return {n for n in names if n in SKIP_DATA_ENTRIES or n.endswith(".log")}
        return set()

    _ = shutil.copytree(source, base, ignore=ignore, symlinks=True)
    src_db = sqlite3.connect(f"file:{source / 'wlib.db'}?mode=ro", uri=True)
    dst_db = sqlite3.connect(base / "wlib.db")
    try:
        src_db.backup(dst_db)
        if not keep_network:
            with dst_db:
                for key, value in (
                    ("auto_update_check", "off"),
                    ("update_notifications", "off"),
                    ("catalog_enabled", "0"),
                ):
                    _ = dst_db.execute(
                        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                        (key, value),
                    )
                _ = dst_db.execute(
                    "DELETE FROM settings WHERE key LIKE 'sync\\_%' ESCAPE '\\'"
                )
        row = dst_db.execute("SELECT COUNT(*) FROM games").fetchone()
        dst_db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()
    finally:
        dst_db.close()
        src_db.close()
    return int(row[0]) if row else 0


def find_page(port: int) -> str | None:
    url = f"http://127.0.0.1:{port}/json/list"
    with urllib.request.urlopen(url, timeout=1) as response:
        targets = json.loads(response.read())
    if not isinstance(targets, list):
        return None
    for target in targets:
        if not isinstance(target, dict) or target.get("type") != "page":
            continue
        page_url = str(target.get("url") or "")
        ws = target.get("webSocketDebuggerUrl")
        if page_url.startswith(("http:", "https:", "file:")) and isinstance(ws, str):
            return ws
    return None


def stop_app(proc: subprocess.Popen[bytes]) -> None:
    # SIGTERM closes the window, so Qt writes its caches to disk for the warm run.
    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
        try:
            _ = proc.wait(timeout=STOP_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            print("  warning: the app did not close in time, killing it")
    try:
        os.killpg(proc.pid, signal.SIGKILL)  # leftover helper processes
    except (ProcessLookupError, PermissionError):
        pass
    _ = proc.wait()


def as_float(value: object) -> float | None:
    return float(value) if isinstance(value, int | float) else None


def run_once(
    mode: str,
    round_no: int,
    cmd: list[str],
    data_dir: Path,
    cache_dir: Path,
    log_path: Path,
    timeout: float,
    screenshot: Path | None,
) -> RunResult:
    result = RunResult(mode=mode, round=round_no, ok=False)
    port = free_port()
    env = {
        k: v for k, v in os.environ.items() if k not in {"DEV_MODE", "WLIB_CACHE_DIR"}
    }
    env.update(
        {
            "WLIB_DATA_DIR": str(data_dir),
            "XDG_CACHE_HOME": str(cache_dir),
            "QTWEBENGINE_REMOTE_DEBUGGING": f"127.0.0.1:{port}",
        }
    )
    clocks: dict[float, ClockMap] = {}
    state: dict[str, object] = {}
    client: CdpClient | None = None
    with open(log_path, "wb") as log:
        spawn = time.monotonic()
        proc = subprocess.Popen(
            cmd,
            env=env,
            cwd=ROOT,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            deadline = spawn + timeout
            covers_seen_at: float | None = None
            while True:
                now = time.monotonic()
                if now > deadline:
                    result.error = (
                        f"timed out after {timeout:.0f} s; last page state: {state}"
                    )
                    break
                if proc.poll() is not None:
                    result.error = f"the app exited with code {proc.returncode}"
                    break
                if client is None:
                    try:
                        ws = find_page(port)
                    except (OSError, ValueError, urllib.error.URLError):
                        time.sleep(0.02)
                        continue
                    _ = result.metrics.setdefault("debug_port", (now - spawn) * 1000)
                    if ws is None:
                        time.sleep(0.02)
                        continue
                    try:
                        client = CdpClient(ws)
                    except (OSError, CdpError):
                        time.sleep(0.02)
                        continue
                try:
                    send = time.monotonic() - spawn
                    value = client.evaluate(PROBE_JS)
                    recv = time.monotonic() - spawn
                except (OSError, CdpError):
                    client.close()
                    client = None
                    continue
                if not isinstance(value, dict):
                    time.sleep(POLL_SECONDS)
                    continue
                state = {str(k): v for k, v in value.items()}
                origin = as_float(state.get("timeOrigin")) or 0.0
                page_now = as_float(state.get("perfNow"))
                if page_now is not None:
                    clocks.setdefault(origin, ClockMap()).update(send, recv, page_now)
                if state.get("coversAt") is not None:
                    if covers_seen_at is None:
                        covers_seen_at = now
                    elif now - covers_seen_at >= SETTLE_SECONDS:
                        result.ok = True
                        break
                time.sleep(POLL_SECONDS)

            if result.ok:
                clock = clocks[as_float(state.get("timeOrigin")) or 0.0]
                result.metrics["page_start"] = clock.to_ms(0.0)
                for metric, key in (
                    ("first_paint", "fcp"),
                    ("library_shown", "shownAt"),
                    ("covers_loaded", "coversAt"),
                ):
                    page_ms = as_float(state.get(key))
                    if page_ms is not None:
                        result.metrics[metric] = clock.to_ms(page_ms)
                lcp = state.get("lcp")
                if isinstance(lcp, dict):
                    lcp_ms = as_float(lcp.get("t"))
                    if lcp_ms is not None:
                        result.metrics["lcp"] = clock.to_ms(lcp_ms)
                    result.notes["lcp_element"] = lcp.get("el")
                result.notes.update(
                    {
                        "cards": state.get("cards"),
                        "covers_in_view": state.get("coversInView"),
                        "empty_library": state.get("emptyLibrary"),
                        "page_loads": len(clocks),
                        "probe_rtt_ms": round(clock.rtt * 1000, 1),
                        "shown_before_probe": state.get("shownLate"),
                        "lcp_error": state.get("lcpError"),
                    }
                )
                if screenshot is not None and client is not None:
                    shot = client.call("Page.captureScreenshot", {"format": "png"})
                    data = shot.get("data")
                    if isinstance(data, str):
                        _ = screenshot.write_bytes(base64.b64decode(data))
        finally:
            if client is not None:
                client.close()
            stop_app(proc)
    return result


def dir_size(path: Path) -> int:
    total = 0
    for folder, _dirs, names in os.walk(path):
        for name in names:
            try:
                total += os.lstat(os.path.join(folder, name)).st_size
            except OSError:
                pass
    return total


def report_cache_folders(cache_dir: Path, data_dir: Path) -> None:
    rows: list[tuple[str, int]] = []
    if cache_dir.exists():
        for entry in sorted(cache_dir.iterdir()):
            if entry.is_symlink():
                continue  # a linked shared cache
            rows.append((f"XDG_CACHE_HOME/{entry.name}", dir_size(entry)))
    webview = data_dir / "webview"
    if webview.exists():
        rows.append(("data/webview", dir_size(webview)))
    if rows:
        print("  caches the cold start filled:")
        for name, size in rows:
            print(f"    {name:<40} {size / 1024**2:8.1f} MiB")


def summarize(results: list[RunResult]) -> None:
    print()
    print("Milliseconds after spawn (median, min-max over successful runs)")
    header = f"{'metric':<15}" + "".join(f"{mode:>26}" for mode in ("cold", "warm"))
    print(header)
    print("-" * len(header))
    for metric in METRICS:
        cells: list[str] = []
        for mode in ("cold", "warm"):
            values = [
                r.metrics[metric]
                for r in results
                if r.mode == mode and r.ok and metric in r.metrics
            ]
            if values:
                cells.append(
                    f"{statistics.median(values):8.0f} ({min(values):.0f}-{max(values):.0f})"
                )
            else:
                cells.append("-")
        print(f"{metric:<15}" + "".join(f"{c:>26}" for c in cells))
    failed = [r for r in results if not r.ok]
    if failed:
        print(f"\n{len(failed)} run(s) failed:")
        for r in failed:
            print(f"  {r.mode} round {r.round}: {r.error}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    _ = parser.add_argument(
        "--app",
        choices=("source", "installed"),
        default="source",
        help="source: .venv + main.py + ui/dist (default); installed: /opt/wlib/wlib",
    )
    _ = parser.add_argument(
        "--rounds", type=int, default=3, help="cold+warm pairs (default 3)"
    )
    _ = parser.add_argument(
        "--data-from",
        type=Path,
        default=None,
        help="data folder to copy (default: your wLib data folder; it is only read)",
    )
    _ = parser.add_argument(
        "--mock-games",
        type=int,
        default=0,
        help="measure a generated library of N games instead of a copied data folder",
    )
    _ = parser.add_argument(
        "--mock-seed", type=int, default=1, help="seed for --mock-games (default 1)"
    )
    _ = parser.add_argument(
        "--work-dir",
        type=Path,
        default=Path.home() / ".cache" / "wlib-startup-bench",
        help="scratch folder on a real disk (default ~/.cache/wlib-startup-bench)",
    )
    _ = parser.add_argument(
        "--keep-work-dir", action="store_true", help="do not delete it after"
    )
    _ = parser.add_argument(
        "--keep-network",
        action="store_true",
        help="keep update checks, catalog download and sync as set in the copied data",
    )
    _ = parser.add_argument(
        "--no-evict", action="store_true", help="cold runs keep the OS page cache"
    )
    _ = parser.add_argument(
        "--empty-system-caches",
        action="store_true",
        help="cold runs also start without the font and GPU shader caches all apps share",
    )
    _ = parser.add_argument(
        "--timeout", type=float, default=120.0, help="seconds per start"
    )
    _ = parser.add_argument(
        "--json", type=Path, default=None, help="write all runs here"
    )
    _ = parser.add_argument(
        "--screenshots",
        type=Path,
        default=None,
        help="save a PNG per run at covers_loaded",
    )
    args = parser.parse_args()

    if not sys.platform.startswith("linux"):
        fail("this script runs on Linux only")
    rounds: int = args.rounds
    if rounds < 1:
        fail("--rounds must be 1 or more")
    if port_in_use(EXTENSION_PORT):
        fail(f"port {EXTENSION_PORT} is in use: close wLib before you measure")

    cmd, evict_paths = app_command(args.app)
    data_from: Path = args.data_from or Path(
        get_data_dir(
            environ={k: v for k, v in os.environ.items() if k != "WLIB_DATA_DIR"}
        )
    )
    data_from = data_from.expanduser().resolve()
    work: Path = args.work_dir.expanduser().resolve()
    if work.exists():
        fail(f"{work} exists: remove it or pass another --work-dir")
    screenshots: Path | None = args.screenshots
    if screenshots is not None:
        screenshots.mkdir(parents=True, exist_ok=True)

    print(f"app: {' '.join(cmd)}")
    mock_games: int = args.mock_games
    if mock_games < 0:
        fail("--mock-games must be 0 or more")
    if mock_games and args.data_from is not None:
        fail("use --mock-games or --data-from, not both")
    if not mock_games:
        print(f"data copied from: {data_from}")
    results: list[RunResult] = []
    try:
        if mock_games:
            data_from = work / "mock-data"
            build_mock_library(data_from, mock_games, args.mock_seed)
        base = work / "base-data"
        games = prepare_base_data(data_from, base, args.keep_network)
        print(f"games in library: {games}")
        print(f"network at start: {'as copied' if args.keep_network else 'off'}")
        for round_no in range(1, rounds + 1):
            run_root = work / f"round-{round_no}"
            data_dir = run_root / "data"
            cache_dir = run_root / "cache"
            _ = shutil.copytree(base, data_dir, symlinks=True)
            cache_dir.mkdir(parents=True)
            if not args.empty_system_caches:
                linked = link_shared_caches(cache_dir)
                if round_no == 1 and linked:
                    print(
                        f"shared caches linked from your desktop: {', '.join(linked)}"
                    )
            for mode in ("cold", "warm"):
                ram = available_ram()
                if ram < MIN_AVAILABLE_RAM_BYTES:
                    fail(
                        f"only {ram / 1024**3:.1f} GiB RAM free: close other heavy jobs first"
                    )
                print(
                    f"round {round_no} {mode}: starting ({ram / 1024**3:.1f} GiB RAM free)"
                )
                if mode == "cold" and not args.no_evict:
                    files, size = evict_from_page_cache([*evict_paths, data_dir])
                    print(
                        f"  dropped {files} files ({size / 1024**2:.0f} MiB) from the page cache"
                    )
                shot = (
                    screenshots / f"round{round_no}-{mode}.png" if screenshots else None
                )
                result = run_once(
                    mode,
                    round_no,
                    cmd,
                    data_dir,
                    cache_dir,
                    run_root / f"{mode}.log",
                    args.timeout,
                    shot,
                )
                results.append(result)
                if result.ok:
                    m = result.metrics
                    print(
                        f"  library shown {m.get('library_shown', 0):.0f} ms, "
                        + f"covers loaded {m.get('covers_loaded', 0):.0f} ms "
                        + f"({result.notes.get('cards')} cards, "
                        + f"{result.notes.get('covers_in_view')} covers in view)"
                    )
                    if result.notes.get("shown_before_probe"):
                        print(
                            "  note: the Library was shown before the probe ran; time is late"
                        )
                else:
                    print(f"  FAILED: {result.error}")
                    print(f"  app log: {run_root / f'{mode}.log'}")
                if mode == "cold" and round_no == 1:
                    report_cache_folders(cache_dir, data_dir)
                time.sleep(2)
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        summarize(results)
        if args.json is not None:
            payload = [
                {
                    "mode": r.mode,
                    "round": r.round,
                    "ok": r.ok,
                    "error": r.error,
                    "metrics": r.metrics,
                    "notes": r.notes,
                }
                for r in results
            ]
            _ = args.json.write_text(
                json.dumps(payload, indent=2) + "\n", encoding="utf-8"
            )
            print(f"\nruns written to {args.json}")
        if args.keep_work_dir or any(not r.ok for r in results):
            print(f"work folder kept: {work}")
        else:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
