#!/bin/sh -e
# Builds dist/flatcam_<version>_<arch>.deb. Needs internet, no sudo.
# The package brings its own Python and libraries in /opt/flatcam.
cd "$(dirname "$(readlink -f "$0")")"
VERSION=8.5
ARCH=$(dpkg --print-architecture)
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
PKG="$WORK/pkg"
export UV_CACHE_DIR="$WORK/cache" UV_PYTHON_INSTALL_DIR="$WORK/python" UV_PYTHON_PREFERENCE=only-managed
umask 022

# Private, relocatable Python with all dependencies
python3 -m venv "$WORK/tools"
"$WORK/tools/bin/pip" install --quiet uv
"$WORK/tools/bin/uv" python install --no-bin 3.10
PYDIR=$(dirname "$(dirname "$(readlink -f "$("$WORK/tools/bin/uv" python find 3.10)")")")
mkdir -p "$PKG/opt/flatcam/app"
cp -a "$PYDIR" "$PKG/opt/flatcam/python"
PY="$PKG/opt/flatcam/python/bin/python3.10"
"$WORK/tools/bin/uv" pip install --python "$PY" --break-system-packages --link-mode copy -r requirements.txt

# Application
cp -r ./*.py flatcam share tclCommands descartes LICENSE "$PKG/opt/flatcam/app/"
"$PY" -m compileall -q "$PKG/opt/flatcam" >/dev/null 2>&1 || true

# Command line, start menu, icon
mkdir -p "$PKG/usr/bin" "$PKG/usr/share/applications" "$PKG/usr/share/icons/hicolor/256x256/apps" "$PKG/DEBIAN"
cat > "$PKG/usr/bin/flatcam" <<'END'
#!/bin/sh
export PYTHONDONTWRITEBYTECODE=1
exec /opt/flatcam/python/bin/python3.10 -E -s /opt/flatcam/app/flatcam "$@"
END
chmod 755 "$PKG/usr/bin/flatcam"
cp share/flatcam_icon256.png "$PKG/usr/share/icons/hicolor/256x256/apps/flatcam.png"
{ cat flatcam.desktop; printf '\nCategories=Engineering;Electronics;\n'; } > "$PKG/usr/share/applications/flatcam.desktop"

chmod -R u+w,go-w,a+rX "$PKG"
cat > "$PKG/DEBIAN/control" <<END
Package: flatcam
Version: $VERSION
Architecture: $ARCH
Maintainer: local build <root@localhost>
Installed-Size: $(du -sk "$PKG/opt" | cut -f1)
Depends: libc6, libgl1, libfontconfig1, libfreetype6, libglib2.0-0 | libglib2.0-0t64, libdbus-1-3, libx11-xcb1, libxext6, libxkbcommon0, libxkbcommon-x11-0, libxcb-icccm4, libxcb-image0, libxcb-keysyms1, libxcb-randr0, libxcb-render-util0, libxcb-shape0, libxcb-shm0, libxcb-sync1, libxcb-util1, libxcb-xfixes0, libxcb-xinerama0, libxcb-xkb1
Section: electronics
Priority: optional
Description: 2D computer-aided PCB manufacturing
 Creates CNC jobs (G-code) for PCBs from Gerber and Excellon files.
END

mkdir -p dist
dpkg-deb --root-owner-group --build "$PKG" "dist/flatcam_${VERSION}_${ARCH}.deb"
