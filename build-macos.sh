#!/usr/bin/env bash
set -euo pipefail

APP_NAME="WISP"
VENV_DIR=".venv"
BLINDBOX_INSTALL_SRC="i2pchat/blindbox/daemon/install/install.sh"
cd "$(dirname "${BASH_SOURCE[0]}")"

VERSION_FILE="VERSION"
if [ ! -f "${VERSION_FILE}" ]; then
  echo "ERROR: VERSION file not found: ${VERSION_FILE}" >&2
  exit 1
fi
RELEASE_VERSION="$(tr -d '\r\n' < "${VERSION_FILE}")"
if [ -z "${RELEASE_VERSION}" ]; then
  echo "ERROR: VERSION file is empty: ${VERSION_FILE}" >&2
  exit 1
fi

# Определяем архитектуру (i2pd кладём в vendor/i2pd/darwin-x64 или darwin-arm64)
ARCH=$(uname -m)
I2PD_DARWIN_VENDOR_SUB="darwin-arm64"
case "$ARCH" in
  x86_64) ARCH_SUFFIX="x64" ; I2PD_DARWIN_VENDOR_SUB="darwin-x64" ;;
  arm64)  ARCH_SUFFIX="arm64" ;;
  *)      ARCH_SUFFIX="$ARCH" ;;
esac

echo "==> Building for architecture: ${ARCH_SUFFIX}"
if ! command -v uv >/dev/null 2>&1; then
  echo "ERROR: установите uv: https://docs.astral.sh/uv/getting-started/installation/ (macOS: brew install uv)" >&2
  exit 1
fi

echo "==> Checking optional bundled i2pd source"
"$(pwd)/scripts/ensure_bundled_i2pd.sh"
if [ -f "vendor/i2pd/${I2PD_DARWIN_VENDOR_SUB}/i2pd" ]; then
  # Static payload needs nothing else. Homebrew-linked builds need staged *.dylib.
  if otool -L "vendor/i2pd/${I2PD_DARWIN_VENDOR_SUB}/i2pd" 2>/dev/null \
    | awk 'NR>1 {print $1}' \
    | grep -Eq 'homebrew|/opt/|@rpath/lib(ssl|crypto|boost)|@loader_path/lib(ssl|crypto|boost)'; then
    "$(pwd)/scripts/stage_i2pd_darwin_dylibs.sh" || {
      echo "WARN: could not stage Darwin i2pd dylibs — bundled router may fail to start." >&2
    }
  fi
else
  echo "WARN: нет vendor/i2pd/${I2PD_DARWIN_VENDOR_SUB}/i2pd — .app будет без встроенного i2pd (см. build-linux.sh / docs/BUILD.md)." >&2
fi

# На Apple Silicon при сборке x64 через Rosetta Homebrew может подставить arm64 Python 3.14 —
# тогда PyInstaller соберёт не тот Mach-O. Задайте I2PCHAT_PYTHON=/usr/local/bin/python3 (Intel).
# Не падать на голый python3 (часто Homebrew 3.15): PyInstaller в lockfile (6.19)
# ещё не знает bytecode 3.15 (KeyError: LOAD_CONST_IMMORTAL). CI/релиз — 3.14.
if [[ -n "${I2PCHAT_PYTHON:-}" ]]; then
  PYTHON_BIN="${I2PCHAT_PYTHON}"
elif command -v python3.14 >/dev/null 2>&1; then
  PYTHON_BIN="python3.14"
elif command -v python3.13 >/dev/null 2>&1; then
  PYTHON_BIN="python3.13"
elif command -v python3.12 >/dev/null 2>&1; then
  PYTHON_BIN="python3.12"
else
  PYTHON_BIN="python3"
fi

echo "==> Синхронизирую зависимости (uv → ${VENV_DIR}, группа build; python=${PYTHON_BIN})"
export UV_PROJECT_ENVIRONMENT="$(pwd)/${VENV_DIR}"
uv sync --frozen --python "${PYTHON_BIN}" --group build --no-dev

if [ -x "${VENV_DIR}/bin/python" ]; then
  PYTHON_CMD="${VENV_DIR}/bin/python"
elif [ -x "${VENV_DIR}/bin/python3" ]; then
  PYTHON_CMD="${VENV_DIR}/bin/python3"
else
  echo "ERROR: после uv sync не найден интерпретатор в ${VENV_DIR}/bin" >&2
  exit 1
fi

# PyInstaller 6.19 (uv.lock) не поддерживает CPython 3.15+; 6.21+ — да.
if ! "${PYTHON_CMD}" -c 'import sys; raise SystemExit(0 if sys.version_info < (3, 15) else 1)'; then
  echo "ERROR: venv Python $("${PYTHON_CMD}" -c 'import sys; print("%d.%d"%sys.version_info[:2])') несовместим с PyInstaller 6.19 (KeyError: LOAD_CONST_IMMORTAL)." >&2
  echo "  Поставьте python3.14 (рекомендуется) или 3.12/3.13, либо I2PCHAT_PYTHON=... с этим бинарником." >&2
  echo "  Пример: brew install python@3.14 && ./build-macos.sh" >&2
  exit 1
fi

echo "==> Проверяю PyNaCl (обязателен для secure protocol)"
"${PYTHON_CMD}" - <<'PY'
import sys
try:
    import nacl
    from nacl.secret import SecretBox  # noqa: F401
except Exception as exc:
    print(f"ERROR: PyNaCl is required for secure protocol build: {exc}", file=sys.stderr)
    raise SystemExit(1)
print(f"PyNaCl OK: {getattr(nacl, '__version__', 'unknown')}")
PY

echo "==> Проверяю синтаксис пакетов и вспомогательных скриптов"
"${PYTHON_CMD}" -m compileall i2pchat scripts make_icon.py

echo "==> Building bundled libopus"
"${PYTHON_CMD}" scripts/stage_bundled_opus.py
"${PYTHON_CMD}" -m pip install -q av 2>/dev/null || true

echo "==> Собираю GUI (PyInstaller WISP.spec)"
rm -rf "dist/${APP_NAME}" "build/${APP_NAME}"
"${PYTHON_CMD}" -m PyInstaller --clean -y WISP.spec

echo "==> Собираю WISP.app"
rm -rf "dist/${APP_NAME}.app"
mkdir -p \
  "dist/${APP_NAME}.app/Contents/MacOS" \
  "dist/${APP_NAME}.app/Contents/Frameworks" \
  "dist/${APP_NAME}.app/Contents/Resources"
# PyInstaller onedir inside a .app must follow Apple/PyInstaller layout:
#   Contents/MacOS/<exe>          — real Mach-O (required for TCC Camera/Mic)
#   Contents/Frameworks/…         — former _internal/ (bootloader looks here, NOT MacOS/_internal)
#   Contents/Resources/WISP.icns
#
# A shell wrapper in MacOS/ that exec's Resources/... never registers under
# System Settings → Privacy → Camera. Dumping the whole onedir into MacOS/
# makes the bootloader look for Contents/Frameworks/Python and fail to start.
cp "dist/${APP_NAME}/${APP_NAME}" "dist/${APP_NAME}.app/Contents/MacOS/${APP_NAME}"
chmod +x "dist/${APP_NAME}.app/Contents/MacOS/${APP_NAME}"
if [ -f "dist/${APP_NAME}/${APP_NAME}-tui" ]; then
  cp "dist/${APP_NAME}/${APP_NAME}-tui" "dist/${APP_NAME}.app/Contents/MacOS/${APP_NAME}-tui"
  chmod +x "dist/${APP_NAME}.app/Contents/MacOS/${APP_NAME}-tui"
fi
rsync -a --delete "dist/${APP_NAME}/_internal/" "dist/${APP_NAME}.app/Contents/Frameworks/"
# Keep vendor next to the Mach-O for frozen path helpers (codecs / i2pd).
if [ -d "dist/${APP_NAME}/vendor" ]; then
  rsync -a "dist/${APP_NAME}/vendor/" "dist/${APP_NAME}.app/Contents/MacOS/vendor/"
fi
if [ -f "vendor/i2pd/${I2PD_DARWIN_VENDOR_SUB}/i2pd" ]; then
  I2PD_APP_VENDOR="dist/${APP_NAME}.app/Contents/MacOS/vendor/i2pd/${I2PD_DARWIN_VENDOR_SUB}"
  mkdir -p "${I2PD_APP_VENDOR}"
  cp "vendor/i2pd/${I2PD_DARWIN_VENDOR_SUB}/i2pd" "${I2PD_APP_VENDOR}/i2pd"
  chmod +x "${I2PD_APP_VENDOR}/i2pd"
  # Keep Boost/OpenSSL next to i2pd in the non-_internal copy as well.
  shopt -s nullglob
  for dy in "vendor/i2pd/${I2PD_DARWIN_VENDOR_SUB}"/*.dylib; do
    cp "$dy" "${I2PD_APP_VENDOR}/"
  done
  shopt -u nullglob
  if [ -f "vendor/i2pd/i2pd.sha256" ]; then
    cp "vendor/i2pd/i2pd.sha256" "dist/${APP_NAME}.app/Contents/MacOS/vendor/i2pd/i2pd.sha256"
  fi
else
  echo "==> No local bundled macOS i2pd found (ensure_bundled_i2pd clones https://github.com/MetanoicArmor/i2pchat-bundled-i2pd by default, or run ./scripts/fetch_bundled_i2pd.sh --from …)"
fi
if [ -f "WISP.icns" ]; then
  cp "WISP.icns" "dist/${APP_NAME}.app/Contents/Resources/WISP.icns"
else
  echo "WARNING: WISP.icns not found, fallback to icon.png"
  cp "icon.png" "dist/${APP_NAME}.app/Contents/Resources/WISP.icns"
fi

# Info.plist
cat > "dist/${APP_NAME}.app/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>CFBundleExecutable</key>
	<string>WISP</string>
	<key>CFBundleIconFile</key>
	<string>WISP.icns</string>
	<key>CFBundleIdentifier</key>
	<string>org.wisp.messenger</string>
	<key>CFBundleName</key>
	<string>WISP</string>
	<key>CFBundlePackageType</key>
	<string>APPL</string>
	<key>CFBundleShortVersionString</key>
	<string>${RELEASE_VERSION}</string>
	<key>LSMinimumSystemVersion</key>
	<string>10.13</string>
	<key>NSMicrophoneUsageDescription</key>
	<string>WISP uses the microphone for audio and video calls with your contacts.</string>
	<key>NSCameraUsageDescription</key>
	<string>WISP uses the camera for video calls with your contacts.</string>
</dict>
</plist>
PLIST

# Ad-hoc sign so TCC associates Camera/Microphone with CFBundleIdentifier.
# Must bind Info.plist + seal Resources; a bare `codesign -s - App.app` leaves
# Info.plist unbound and Privacy → Camera never lists WISP. Nested
# Frameworks data dirs (PIL/.dylibs, *.dist-info, …) need stub Info.plist —
# see scripts/codesign_macos_app.sh.
if command -v codesign >/dev/null 2>&1; then
  bash "$(pwd)/scripts/codesign_macos_app.sh" \
    "dist/${APP_NAME}.app" \
    "org.wisp.messenger" || \
    echo "WARNING: codesign of .app failed (launch may still work; Camera TCC may not)"
fi

echo
echo "✔ GUI собран: dist/${APP_NAME}.app (${ARCH_SUFFIX})"

ZIP_FILE="WISP-macOS-${ARCH_SUFFIX}-v${RELEASE_VERSION}.zip"
rm -f "${ZIP_FILE}"
ZIP_STAGE="dist/${APP_NAME}-macOS-${ARCH_SUFFIX}-bundle"
rm -rf "${ZIP_STAGE}"
mkdir -p "${ZIP_STAGE}"
cp -R "dist/${APP_NAME}.app" "${ZIP_STAGE}/"
if [ -f "${BLINDBOX_INSTALL_SRC}" ]; then
  cp "${BLINDBOX_INSTALL_SRC}" "${ZIP_STAGE}/install.sh"
fi
ditto -c -k --sequesterRsrc --keepParent "${ZIP_STAGE}" "${ZIP_FILE}"
rm -rf "${ZIP_STAGE}"
echo "✔ Packed ${ZIP_FILE}"

echo "==> Собираю slim TUI-only onedir (WISP-tui.spec, без PyQt6)"
"${PYTHON_CMD}" -m PyInstaller --clean -y WISP-tui.spec

# TUI-only zip: отдельный slim onedir из dist/WISP-tui (не копия GUI-бандла из .app)
TUI_ZIP="WISP-macOS-${ARCH_SUFFIX}-tui-v${RELEASE_VERSION}.zip"
TUI_STAGE="dist/${APP_NAME}-macOS-${ARCH_SUFFIX}-tui-stage"
rm -rf "${TUI_STAGE}"
mkdir -p "${TUI_STAGE}/WISP"
cp "dist/${APP_NAME}-tui/${APP_NAME}-tui" "${TUI_STAGE}/WISP/"
cp -R "dist/${APP_NAME}-tui/_internal" "${TUI_STAGE}/WISP/_internal"
if [ -d "dist/${APP_NAME}-tui/vendor" ]; then
  cp -R "dist/${APP_NAME}-tui/vendor" "${TUI_STAGE}/WISP/vendor"
fi
cat > "${TUI_STAGE}/i2pchat-tui" <<'EOF'
#!/bin/sh
# Resolve symlinks (e.g. Homebrew copies this to bin while WISP/ lives under opt).
SCRIPT="$0"
while [ -h "$SCRIPT" ]; do
  LINK="$(readlink "$SCRIPT" 2>/dev/null || true)"
  case "$LINK" in
    /*) SCRIPT="$LINK" ;;
    *) SCRIPT="$(dirname "$SCRIPT")/$LINK" ;;
  esac
done
HERE="$(cd "$(dirname "$SCRIPT")" && pwd)"
if [ ! -x "$HERE/WISP/WISP-tui" ]; then
  for P in "/opt/homebrew/opt/i2pchat-tui" "/usr/local/opt/i2pchat-tui"; do
    if [ -x "$P/WISP/WISP-tui" ]; then
      HERE="$P"
      break
    fi
  done
fi
exec "$HERE/WISP/WISP-tui" "$@"
EOF
chmod +x "${TUI_STAGE}/i2pchat-tui"
rm -f "${TUI_ZIP}"
TUI_ZIP_ABS="$(pwd)/${TUI_ZIP}"
# -y: keep symlinks as links (PyInstaller _internal uses many); plain -r follows links
# and duplicates Qt/Python payloads → ~2× zip size vs GUI .app (ditto preserves links).
( cd "${TUI_STAGE}" && zip -qry "${TUI_ZIP_ABS}" . )
rm -rf "${TUI_STAGE}"
echo "✔ Packed ${TUI_ZIP}"

# Release integrity artifacts: SHA256SUMS + detached GPG signature (SHA256SUMS.asc)
SHA256_FILE="SHA256SUMS"
"${PYTHON_CMD}" - "${ZIP_FILE}" "${TUI_ZIP}" "${SHA256_FILE}" <<'PY'
import hashlib
import os
import sys

zip_gui, zip_tui, checksums = sys.argv[1], sys.argv[2], sys.argv[3]
with open(checksums, "w", encoding="utf-8") as out:
    for path in (zip_gui, zip_tui):
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        out.write(f"{h.hexdigest()}  {os.path.basename(path)}\n")
PY
echo "✔ Generated ${SHA256_FILE} (GUI + TUI zips)"

if [ "${I2PCHAT_SKIP_GPG_SIGN:-0}" = "1" ]; then
  echo "⚠ Skipping GPG detached signature (I2PCHAT_SKIP_GPG_SIGN=1)"
elif ! command -v gpg >/dev/null 2>&1; then
  if [ "${I2PCHAT_REQUIRE_GPG:-0}" = "1" ]; then
    echo "ERROR: gpg is required to create detached release signature" >&2
    exit 1
  fi
  echo "⚠ gpg not found; skipping detached signature (set I2PCHAT_REQUIRE_GPG=1 to enforce)"
else
  use_gpg_batch=1
  if [ -t 0 ] || [ -t 1 ]; then
    use_gpg_batch=0
  fi
  case "${I2PCHAT_GPG_BATCH:-}" in
    0) use_gpg_batch=0 ;;
    1) use_gpg_batch=1 ;;
  esac
  GPG_ARGS=()
  if [ "$use_gpg_batch" = 1 ]; then
    GPG_ARGS+=(--batch --yes)
  fi
  GPG_ARGS+=(--armor --detach-sign --output "${SHA256_FILE}.asc")
  if [ -n "${I2PCHAT_GPG_KEY_ID:-}" ]; then
    GPG_ARGS+=(--local-user "${I2PCHAT_GPG_KEY_ID}")
  fi
  if gpg "${GPG_ARGS[@]}" "${SHA256_FILE}"; then
    echo "✔ Generated ${SHA256_FILE}.asc"
  else
    if [ "${I2PCHAT_REQUIRE_GPG:-0}" = "1" ]; then
      echo "ERROR: gpg signing failed in required mode" >&2
      exit 1
    fi
    echo "⚠ gpg signing failed; continuing without detached signature"
    echo "   Hint: gpg --list-secret-keys --keyid-format=long; set I2PCHAT_GPG_KEY_ID or default-key in gpg.conf." >&2
  fi
fi
echo "  Можно перенести dist/${APP_NAME}.app в /Applications и запускать двойным кликом."
echo "  TUI: в Terminal: dist/${APP_NAME}.app/Contents/MacOS/${APP_NAME}-tui [профиль]"
