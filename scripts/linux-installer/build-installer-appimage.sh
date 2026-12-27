#!/usr/bin/env bash
# Собирает маленький AppImage-установщик LongCall 98 (около 1 МБ).
#
# Внутри — python-скрипт, который находит свежий релиз на GitHub, скачивает
# официальный .deb и ставит его через pkexec/apt-get. Сам пакет в установщик
# не входит, поэтому файл получается крошечным и не устаревает: он всегда
# берёт последнюю версию из Releases.
#
# Использование:
#   bash scripts/linux-installer/build-installer-appimage.sh [x64]
#
# Нужны: node (чтобы прочитать версию), curl, python3 для проверки синтаксиса.
# appimagetool и runtime скачиваются в .cache-tools/ (в git не попадают).

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/../.." && pwd)"
VERSION="$(node -p "require('${ROOT_DIR}/package.json').version")"

ARCH_ARG="${1:-x64}"
case "${ARCH_ARG}" in
  x64|x86_64|amd64)
    APPIMAGE_ARCH="x86_64"
    DEB_ARCH="amd64"
    ;;
  *)
    echo "Установщик собирается только для x64: пакет .deb есть лишь для amd64." >&2
    echo "Для других архитектур используйте AppImage самой программы." >&2
    exit 1
    ;;
esac

python3 -m py_compile "${SCRIPT_DIR}/longcall-installer.py"

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "${WORK_DIR}"' EXIT

APPDIR="${WORK_DIR}/LongCall98-Installer.AppDir"
mkdir -p \
  "${APPDIR}/usr/bin" \
  "${APPDIR}/usr/share/applications" \
  "${APPDIR}/usr/share/icons/hicolor/512x512/apps" \
  "${APPDIR}/usr/share/icons/hicolor/256x256/apps"

sed "s/__LONGCALL_VERSION__/${VERSION}/g" \
  "${SCRIPT_DIR}/longcall-installer.py" > "${APPDIR}/usr/bin/longcall98-installer"
chmod 0755 "${APPDIR}/usr/bin/longcall98-installer"

cat > "${APPDIR}/AppRun" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
HERE="$(dirname "$(readlink -f "${0}")")"
if ! command -v python3 >/dev/null 2>&1; then
  MESSAGE="Для установщика нужен python3 (пакет python3) — в Debian и Ubuntu он уже есть."
  if command -v zenity >/dev/null 2>&1; then
    zenity --error --title="LongCall 98" --width=440 --text="${MESSAGE}" || true
  fi
  echo "${MESSAGE}" >&2
  exit 1
fi
exec python3 "${HERE}/usr/bin/longcall98-installer" "$@"
EOF
chmod 0755 "${APPDIR}/AppRun"

cat > "${APPDIR}/longcall98-installer.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=LongCall 98 Installer
Name[ru]=Установщик LongCall 98
Comment=Download and install LongCall 98 (.deb) from GitHub Releases
Comment[ru]=Скачивает и ставит пакет .deb LongCall 98 с GitHub Releases
Exec=longcall98-installer
Icon=longcall98
Terminal=false
Categories=System;Utility;
StartupNotify=true
EOF
cp "${APPDIR}/longcall98-installer.desktop" "${APPDIR}/usr/share/applications/"

cp "${ROOT_DIR}/electron/icons/512x512.png" "${APPDIR}/longcall98.png"
cp "${ROOT_DIR}/electron/icons/512x512.png" \
  "${APPDIR}/usr/share/icons/hicolor/512x512/apps/longcall98.png"
cp "${ROOT_DIR}/electron/icons/256x256.png" \
  "${APPDIR}/usr/share/icons/hicolor/256x256/apps/longcall98.png"
ln -s "longcall98.png" "${APPDIR}/.DirIcon"

cp "${ROOT_DIR}/LICENSE" "${APPDIR}/LICENSE"

# Удобно для проверки без сети: собрать только дерево AppDir и остановиться.
if [[ -n "${LONGCALL_INSTALLER_NO_PACK:-}" ]]; then
  KEEP_DIR="${LONGCALL_INSTALLER_NO_PACK}"
  mkdir -p "${KEEP_DIR}"
  cp -a "${APPDIR}/." "${KEEP_DIR}/"
  trap - EXIT
  rm -rf "${WORK_DIR}"
  echo "AppDir собран без упаковки: ${KEEP_DIR}"
  exit 0
fi

TOOL_CACHE="${ROOT_DIR}/.cache-tools"
mkdir -p "${TOOL_CACHE}"

APPIMAGETOOL="${APPIMAGETOOL:-}"
if [[ -z "${APPIMAGETOOL}" ]]; then
  if command -v appimagetool >/dev/null 2>&1; then
    APPIMAGETOOL="$(command -v appimagetool)"
  else
    HOST_ARCH="$(uname -m)"
    case "${HOST_ARCH}" in
      x86_64|aarch64|armhf|i686) ;;
      *) echo "Неизвестная архитектура хоста: ${HOST_ARCH}" >&2; exit 1 ;;
    esac
    APPIMAGETOOL="${TOOL_CACHE}/appimagetool-${HOST_ARCH}.AppImage"
    if [[ ! -x "${APPIMAGETOOL}" ]]; then
      echo "Скачиваю appimagetool для ${HOST_ARCH}…"
      curl -fL --retry 3 \
        "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-${HOST_ARCH}.AppImage" \
        -o "${APPIMAGETOOL}"
      chmod +x "${APPIMAGETOOL}"
    fi
  fi
fi

RUNTIME_FILE="${TOOL_CACHE}/runtime-${APPIMAGE_ARCH}"
if [[ ! -s "${RUNTIME_FILE}" ]]; then
  echo "Скачиваю runtime AppImage для ${APPIMAGE_ARCH}…"
  curl -fL --retry 3 \
    "https://github.com/AppImage/type2-runtime/releases/download/continuous/runtime-${APPIMAGE_ARCH}" \
    -o "${RUNTIME_FILE}"
fi

mkdir -p "${ROOT_DIR}/release"
OUT_FILE="${ROOT_DIR}/release/longcall98-installer-${VERSION}-${APPIMAGE_ARCH}.AppImage"

ARCH="${APPIMAGE_ARCH}" APPIMAGE_EXTRACT_AND_RUN=1 "${APPIMAGETOOL}" \
  --no-appstream --runtime-file "${RUNTIME_FILE}" "${APPDIR}" "${OUT_FILE}"
chmod +x "${OUT_FILE}"

echo "Проверяю установщик…"
APPIMAGE_EXTRACT_AND_RUN=1 "${OUT_FILE}" --version

echo "Готово: ${OUT_FILE} ($(du -h "${OUT_FILE}" | awk '{print $1}'), .deb ${DEB_ARCH})"
