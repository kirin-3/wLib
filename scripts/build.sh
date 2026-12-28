#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# wLib Build Script — produces tar.gz and AppImage packages using PyInstaller
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
cd "$PROJECT_DIR"

VERSION="${1:-dev}"
SIGNED_FIREFOX_XPI="${WLIB_SIGNED_FIREFOX_XPI:-${2:-}}"
APP_NAME="wLib"
BUILD_DIR="$PROJECT_DIR/build"
DIST_DIR="$PROJECT_DIR/dist"
STAGED_EXTENSION_DIR="$BUILD_DIR/extension"
PACKAGE_NAME="${APP_NAME}-${VERSION}-linux-x86_64"
APPIMAGE_NAME="${APP_NAME}-${VERSION}-x86_64.AppImage"
PACKAGE_VERSION="${VERSION#v}"
WLIB_BUILD_NATIVE_PACKAGES="${WLIB_BUILD_NATIVE_PACKAGES:-auto}"
WLIB_BUILD_AUR="${WLIB_BUILD_AUR:-auto}"
WLIB_BUILD_FLATPAK="${WLIB_BUILD_FLATPAK:-auto}"
WLIB_PACKAGE_RELEASE="${WLIB_PACKAGE_RELEASE:-1}"
FLATPAK_APP_ID="io.github.kirin_3.wLib"
FLATPAK_NAME="${APP_NAME}-${VERSION}-x86_64.flatpak"

echo "🔨 Building $APP_NAME $VERSION"

is_valid_package_version() {
    [[ "$PACKAGE_VERSION" =~ ^[0-9][0-9A-Za-z._+~-]*$ ]]
}

aur_pkgver() {
    printf '%s' "$PACKAGE_VERSION" | tr '-' '_'
}

require_package_metadata_if_needed() {
    if [ "${WLIB_REQUIRE_PACKAGE_METADATA:-0}" = "1" ] && [ -z "${WLIB_MAINTAINER:-}" ]; then
        echo "WLIB_MAINTAINER is required for release package metadata." >&2
        exit 1
    fi
}

should_build_native_packages() {
    case "$WLIB_BUILD_NATIVE_PACKAGES" in
        1|true|yes)
            return 0
            ;;
        0|false|no)
            return 1
            ;;
        auto)
            command -v nfpm >/dev/null 2>&1 && is_valid_package_version
            ;;
        *)
            echo "Invalid WLIB_BUILD_NATIVE_PACKAGES value: $WLIB_BUILD_NATIVE_PACKAGES" >&2
            exit 1
            ;;
    esac
}

should_generate_aur_metadata() {
    case "$WLIB_BUILD_AUR" in
        1|true|yes)
            return 0
            ;;
        0|false|no)
            return 1
            ;;
        auto)
            is_valid_package_version
            ;;
        *)
            echo "Invalid WLIB_BUILD_AUR value: $WLIB_BUILD_AUR" >&2
            exit 1
            ;;
    esac
}

should_build_flatpak() {
    case "$WLIB_BUILD_FLATPAK" in
        1|true|yes)
            return 0
            ;;
        0|false|no)
            return 1
            ;;
        auto)
            command -v flatpak-builder >/dev/null 2>&1 \
                || flatpak info --user org.flatpak.Builder >/dev/null 2>&1
            ;;
        *)
            echo "Invalid WLIB_BUILD_FLATPAK value: $WLIB_BUILD_FLATPAK" >&2
            exit 1
            ;;
    esac
}

build_flatpak() {
    if ! should_build_flatpak; then
        echo "📦 Skipping Flatpak bundle build (WLIB_BUILD_FLATPAK=$WLIB_BUILD_FLATPAK)"
        return
    fi

    if ! command -v flatpak >/dev/null 2>&1; then
        echo "flatpak is required to build the Flatpak bundle." >&2
        exit 1
    fi

    local flatpak_dir="$BUILD_DIR/flatpak"
    # Prefer Flathub's org.flatpak.Builder: distro builders as old as 1.2.x
    # invoke the legacy `appstream-compose` binary that current SDKs no longer
    # ship, while the modern builder runs `appstreamcli compose`. The Builder's
    # dependency install needs a session bus, which headless CI runners lack,
    # so provide one with dbus-run-session when available.
    local builder=()
    if flatpak info --user org.flatpak.Builder >/dev/null 2>&1; then
        if command -v dbus-run-session >/dev/null 2>&1; then
            builder=(dbus-run-session --)
        fi
        builder+=(flatpak run --user "--filesystem=$flatpak_dir" org.flatpak.Builder)
    elif command -v flatpak-builder >/dev/null 2>&1; then
        builder=(flatpak-builder)
    else
        echo "flatpak-builder (or Flathub's org.flatpak.Builder) is required to build the Flatpak bundle." >&2
        exit 1
    fi

    echo "📦 Creating Flatpak bundle..."
    rm -rf "$flatpak_dir"
    mkdir -p "$flatpak_dir"
    cp "$PROJECT_DIR/packaging/flatpak/io.github.kirin_3.wLib.yml" "$flatpak_dir/"
    rm -rf "$flatpak_dir/staged"
    cp -a "$BUILD_DIR/$PACKAGE_NAME" "$flatpak_dir/staged"
    cp "$PROJECT_DIR/packaging/flatpak/io.github.kirin_3.wLib.metainfo.xml" \
        "$flatpak_dir/staged/io.github.kirin_3.wLib.metainfo.xml"

    (
        cd "$flatpak_dir"
        "${builder[@]}" --force-clean --user \
            --install-deps-from=flathub \
            --repo="$flatpak_dir/repo" \
            "$flatpak_dir/build" \
            "$flatpak_dir/io.github.kirin_3.wLib.yml"
        flatpak build-bundle \
            "$flatpak_dir/repo" \
            "$DIST_DIR/${FLATPAK_NAME}" \
            "$FLATPAK_APP_ID"
    )

    echo "   ✅ $DIST_DIR/${FLATPAK_NAME}"
}

build_native_packages() {
    if ! should_build_native_packages; then
        echo "📦 Skipping .deb/.rpm package build (WLIB_BUILD_NATIVE_PACKAGES=$WLIB_BUILD_NATIVE_PACKAGES)"
        return
    fi

    if ! command -v nfpm >/dev/null 2>&1; then
        echo "nFPM is required to build native packages." >&2
        exit 1
    fi

    if ! is_valid_package_version; then
        echo "Native package versions must start with a digit; got: $PACKAGE_VERSION" >&2
        exit 1
    fi

    require_package_metadata_if_needed

    echo "📦 Creating .deb and .rpm packages..."
    export WLIB_PACKAGE_SOURCE="$BUILD_DIR/$PACKAGE_NAME"
    export WLIB_PACKAGE_VERSION="$PACKAGE_VERSION"
    export WLIB_PACKAGE_RELEASE
    local nfpm_config="$BUILD_DIR/nfpm.yaml"
    local maintainer="${WLIB_MAINTAINER:-wLib Maintainers <maintainers@example.invalid>}"
    local yaml_escaped_maintainer
    local sed_escaped_maintainer
    # YAML-escape first (backslash, double quote: the value lands in a
    # double-quoted scalar), then escape sed-replacement metacharacters
    # (&, the | delimiter, backslash) so the value survives the substitution.
    yaml_escaped_maintainer="$(printf '%s' "$maintainer" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g')"
    sed_escaped_maintainer="$(printf '%s' "$yaml_escaped_maintainer" | sed -e 's/\\/\\\\/g' -e 's/[&|]/\\&/g')"
    sed \
        -e "s|^maintainer: .*|maintainer: \"$sed_escaped_maintainer\"|" \
        "$PROJECT_DIR/packaging/nfpm.yaml" > "$nfpm_config"

    (
        cd "$PROJECT_DIR"
        nfpm package \
            --config "$nfpm_config" \
            --packager deb \
            --target "$DIST_DIR/${PACKAGE_NAME}.deb"

        nfpm package \
            --config "$nfpm_config" \
            --packager rpm \
            --target "$DIST_DIR/${PACKAGE_NAME}.rpm"
    )

    echo "   ✅ $DIST_DIR/${PACKAGE_NAME}.deb"
    echo "   ✅ $DIST_DIR/${PACKAGE_NAME}.rpm"
}

generate_aur_metadata() {
    if ! should_generate_aur_metadata; then
        echo "📦 Skipping AUR metadata generation (WLIB_BUILD_AUR=$WLIB_BUILD_AUR)"
        return
    fi

    local pkgver
    pkgver="$(aur_pkgver)"
    if [[ ! "$pkgver" =~ ^[0-9][0-9A-Za-z._+~]*$ ]]; then
        echo "AUR pkgver contains unsupported characters after normalization; got: $pkgver" >&2
        exit 1
    fi

    require_package_metadata_if_needed

    echo "📦 Generating AUR wlib-bin metadata..."
    "$PROJECT_DIR/scripts/generate-aur-package.sh" "$VERSION"
}

# ── Clean ──
rm -rf "$BUILD_DIR" "$DIST_DIR"
mkdir -p "$BUILD_DIR/$PACKAGE_NAME" "$DIST_DIR"

# ── Stage Browser Extension ──
echo "🧩 Staging browser extension..."
cp -R "$PROJECT_DIR/extension" "$STAGED_EXTENSION_DIR"
rm -rf "$STAGED_EXTENSION_DIR/firefox"

if [ -n "$SIGNED_FIREFOX_XPI" ]; then
    if [ ! -f "$SIGNED_FIREFOX_XPI" ]; then
        echo "Signed Firefox XPI not found: $SIGNED_FIREFOX_XPI" >&2
        exit 1
    fi

    mkdir -p "$STAGED_EXTENSION_DIR/firefox"
    cp "$SIGNED_FIREFOX_XPI" "$STAGED_EXTENSION_DIR/firefox/wLib.xpi"
fi

# ── Build Vue Frontend ──
echo "📦 Building frontend..."
cd "$PROJECT_DIR/ui"
npm ci --silent
npm run build
cd "$PROJECT_DIR"

# ── Ensure PyInstaller & deps are available ──
echo "📦 Installing Python dependencies for build..."
if ! command -v uv &>/dev/null; then
    echo "uv is required to build wLib: https://docs.astral.sh/uv/" >&2
    exit 1
fi
# --inexact keeps the dev tools in a developer's .venv.
uv sync --locked --no-dev --inexact
# shellcheck disable=SC1091
source "${UV_PROJECT_ENVIRONMENT:-$PROJECT_DIR/.venv}/bin/activate"

# ── Embed the Google Drive client secret (gitignored; removed after the build) ──
GDRIVE_SECRET_MODULE="$PROJECT_DIR/core/_gdrive_secret.py"
if [ -n "${WLIB_GDRIVE_CLIENT_SECRET:-}" ]; then
    if [[ ! "$WLIB_GDRIVE_CLIENT_SECRET" =~ ^[A-Za-z0-9_-]+$ ]]; then
        echo "WLIB_GDRIVE_CLIENT_SECRET contains unexpected characters." >&2
        exit 1
    fi
    trap 'rm -f "$GDRIVE_SECRET_MODULE"' EXIT
    printf 'CLIENT_SECRET = "%s"\n' "$WLIB_GDRIVE_CLIENT_SECRET" > "$GDRIVE_SECRET_MODULE"
fi

# ── Build Python Backend with PyInstaller ──
echo "🐍 Building Python binary with PyInstaller..."
export QT_API="${QT_API:-pyqt6}"
# We use pywebview, which requires its own assets depending on the engine.
# We explicitly bundle core module and ui/dist.
pyinstaller --noconfirm --onedir \
    --name "wlib-bin" \
    --add-data "core:core" \
    --add-data "ui/dist:ui/dist" \
    --add-data "$STAGED_EXTENSION_DIR:extension" \
    --add-data "locales:locales" \
    --add-data "wlib.png:." \
    --add-data "wlib-tray.png:." \
    --collect-data "certifi" \
    --hidden-import "core" \
    --hidden-import "certifi" \
    --collect-all "cryptography" \
    --collect-all "libtorrent" \
    --collect-submodules "lz4" \
    --hidden-import "PyQt6" \
    --hidden-import "PyQt6.QtDBus" \
    --hidden-import "webview.platforms.qt" \
    --exclude-module "gi" \
    --exclude-module "webview.platforms.gtk" \
    --exclude-module "webview.platforms.gtkwebkit2" \
    main.py
[ -z "${WLIB_GDRIVE_CLIENT_SECRET:-}" ] || rm -f "$GDRIVE_SECRET_MODULE"

# Clean up system libraries bundled by PyInstaller that break host graphics drivers (e.g. Vulkan/OpenGL)
# These MUST use the host's native versions to work with the host's GPU drivers.
echo "🧹 Removing conflicting bundled system libraries..."
find dist/wlib-bin -name "libstdc++.so.6" -exec rm -f {} + || true
find dist/wlib-bin -name "libgcc_s.so.1" -exec rm -f {} + || true
# Keep the xcb-util family Qt's xcb plugin needs: unrelated to GPU drivers and missing on many distros.
# libxcb-xkb is absent on the AppImage catalog's test runner; without it Qt aborts at startup.
find dist/wlib-bin -name "libxcb*" \
    ! -name "libxcb-xkb.so*" ! -name "libxcb-shape.so*" \
    ! -name "libxcb-cursor.so*" ! -name "libxcb-icccm.so*" ! -name "libxcb-image.so*" \
    ! -name "libxcb-keysyms.so*" ! -name "libxcb-render-util.so*" ! -name "libxcb-util.so*" \
    -exec rm -f {} + || true
find dist/wlib-bin -name "libEGL*" -exec rm -f {} + || true
find dist/wlib-bin -name "libGLESv2*" -exec rm -f {} + || true
find dist/wlib-bin -name "libvulkan*" -exec rm -f {} + || true
find dist/wlib-bin -name "libdrm*" -exec rm -f {} + || true
find dist/wlib-bin -name "libgbm*" -exec rm -f {} + || true

# Remove bundled GLib/GIO/GTK stack so the host runtime provides these libs.
# This avoids GLIBC version mismatches from host-built artifacts on older distros.
find dist/wlib-bin -name "libglib-2.0.so*" -exec rm -f {} + || true
find dist/wlib-bin -name "libgobject-2.0.so*" -exec rm -f {} + || true
find dist/wlib-bin -name "libgio-2.0.so*" -exec rm -f {} + || true
find dist/wlib-bin -name "libgthread-2.0.so*" -exec rm -f {} + || true
find dist/wlib-bin -name "libgmodule-2.0.so*" -exec rm -f {} + || true
find dist/wlib-bin -name "libgirepository-2.0.so*" -exec rm -f {} + || true
find dist/wlib-bin -name "libpcre2*.so*" -exec rm -f {} + || true
find dist/wlib-bin -name "libreadline*.so*" -exec rm -f {} + || true
find dist/wlib-bin -name "libhistory*.so*" -exec rm -f {} + || true
find dist/wlib-bin -name "libncurses*.so*" -exec rm -f {} + || true
find dist/wlib-bin -name "libtinfo*.so*" -exec rm -f {} + || true
find dist/wlib-bin -name "libedit*.so*" -exec rm -f {} + || true
find dist/wlib-bin -name "libgtk-3.so*" -exec rm -f {} + || true
find dist/wlib-bin -name "libgdk-3.so*" -exec rm -f {} + || true
find dist/wlib-bin -name "libgdk_pixbuf-2.0.so*" -exec rm -f {} + || true
rm -rf dist/wlib-bin/_internal/gi dist/wlib-bin/_internal/gi_typelibs dist/wlib-bin/_internal/gio_modules || true

# Move the built binary to the package folder
cp -a dist/wlib-bin/. "$BUILD_DIR/$PACKAGE_NAME/"

# ── Assemble Package ──
echo "📋 Assembling package..."

# Desktop file + icon. `install -m 644` sets the mode: `cp` would keep a
# checkout's file mode, and a 0700 file is unreadable for other users.
install -m 644 wlib.desktop "$BUILD_DIR/$PACKAGE_NAME/"
if [ -f "wlib.png" ]; then install -m 644 wlib.png "$BUILD_DIR/$PACKAGE_NAME/"; fi
if [ -f "icon.svg" ]; then install -m 644 icon.svg "$BUILD_DIR/$PACKAGE_NAME/"; fi
install -m 644 LICENSE "$BUILD_DIR/$PACKAGE_NAME/"
install -m 755 packaging/wlib-launcher "$BUILD_DIR/$PACKAGE_NAME/wlib"
# The app version without "v". A running deb/rpm install reads it to see that
# the package manager installed a newer version (in-app update).
printf '%s\n' "$PACKAGE_VERSION" > "$BUILD_DIR/$PACKAGE_NAME/VERSION"

# Every user must be able to read the package (system installs are owned by
# root, and appimagetool rejects files others cannot read). Wheels and
# checkouts can carry 0700 modes, for example PyQt6's
# Qt6/resources/locales folder. X keeps data files non-executable.
chmod -R u+rwX,go+rX,go-w "$BUILD_DIR/$PACKAGE_NAME"

# Clean up pyinstaller temp files
rm -rf build/wlib-bin dist/wlib-bin wlib-bin.spec

# ── Create tar.gz ──
echo "📦 Creating tar.gz..."
cd "$BUILD_DIR"
tar -czf "$DIST_DIR/${PACKAGE_NAME}.tar.gz" "$PACKAGE_NAME"
echo "   ✅ $DIST_DIR/${PACKAGE_NAME}.tar.gz"

build_native_packages
generate_aur_metadata
build_flatpak

# ── Create AppImage ──
echo "🖼  Creating AppImage..."

APPDIR="$BUILD_DIR/${APP_NAME}.AppDir"
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/bin" "$APPDIR/usr/share/applications"

# Copy the full app into the AppDir
cp -a "$BUILD_DIR/$PACKAGE_NAME"/. "$APPDIR/usr/bin/"

# Desktop file + icon
install -m 644 "$PROJECT_DIR/wlib.desktop" "$APPDIR/usr/share/applications/"
install -m 644 "$PROJECT_DIR/wlib.desktop" "$APPDIR/"

# Install both PNG and SVG icons for desktop integration. AppImage thumbnailers
# expect .DirIcon to be a PNG even when the desktop icon also has an SVG source.
if [ -f "$PROJECT_DIR/wlib.png" ]; then
    mkdir -p "$APPDIR/usr/share/icons/hicolor/256x256/apps"
    install -m 644 "$PROJECT_DIR/wlib.png" "$APPDIR/usr/share/icons/hicolor/256x256/apps/wlib.png"
    install -m 644 "$PROJECT_DIR/wlib.png" "$APPDIR/wlib.png"
    install -m 644 "$PROJECT_DIR/wlib.png" "$APPDIR/.DirIcon"
fi

if [ -f "$PROJECT_DIR/icon.svg" ]; then
    mkdir -p "$APPDIR/usr/share/icons/hicolor/scalable/apps"
    install -m 644 "$PROJECT_DIR/icon.svg" "$APPDIR/usr/share/icons/hicolor/scalable/apps/wlib.svg"
    install -m 644 "$PROJECT_DIR/icon.svg" "$APPDIR/wlib.svg"
fi

# AppRun — the entry point for the AppImage
cat > "$APPDIR/AppRun" << 'APPRUN_EOF'
#!/usr/bin/env bash
SELF_DIR="$(dirname "$(readlink -f "$0")")"
export PATH="$SELF_DIR/usr/bin:$PATH"
export WLIB_APP_DIR="$SELF_DIR/usr/bin"
export WLIB_LAUNCHER_NAME="AppImage"
exec "$SELF_DIR/usr/bin/wlib" "$@"
APPRUN_EOF
chmod +x "$APPDIR/AppRun"
# appimagetool refuses files and folders that other users cannot read.
chmod -R u+rwX,go+rX,go-w "$APPDIR"

# Download appimagetool if not present
APPIMAGETOOL="$BUILD_DIR/appimagetool"
if [ ! -f "$APPIMAGETOOL" ]; then
    echo "   Downloading appimagetool..."
    ARCH=$(uname -m)
    curl -sSL --fail "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-${ARCH}.AppImage" -o "$APPIMAGETOOL"
    chmod +x "$APPIMAGETOOL"
fi

# Build the AppImage
cd "$DIST_DIR"
ARCH=$(uname -m) "$APPIMAGETOOL" "$APPDIR" "${APPIMAGE_NAME}" 2>/dev/null || {
    # If FUSE is not available (common in CI), extract and run
    echo "   FUSE not available, extracting appimagetool..."
    cd "$BUILD_DIR"
    "$APPIMAGETOOL" --appimage-extract >/dev/null 2>&1
    cd "$DIST_DIR"
    ARCH=$(uname -m) "$BUILD_DIR/squashfs-root/AppRun" "$APPDIR" "${APPIMAGE_NAME}"
}
echo "   ✅ $DIST_DIR/${APPIMAGE_NAME}"

echo ""
echo "🎉 Build complete! Artifacts in $DIST_DIR/"
ls -lh "$DIST_DIR/"
