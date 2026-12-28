#!/usr/bin/env python3
"""LongCall 98 — установщик для Linux (пакет .deb).

Скрипт упакован в маленький AppImage (~1 МБ): сам находит свежий релиз на
GitHub, скачивает официальный `longcall98-<версия>-amd64.deb` и ставит его
через pkexec/apt-get. Ничего не собирает на месте и не тянет зависимостей,
кроме python3 и пакетного менеджера, которые в Debian/Ubuntu уже есть.

Интерфейс: мастер на GTK3, если он есть; иначе zenity; иначе консоль.

  --cli              только консоль, без диалогов
  --auto             не спрашивать подтверждения (для скриптов)
  --tag v1.2.4       поставить конкретный релиз вместо последнего
  --deb ПУТЬ.deb     поставить уже скачанный файл, без сети
  --no-relaunch      не запускать приложение после установки
  --lang ru|en       язык интерфейса (по умолчанию — из LANG)
  --version          версия установщика
  --help             эта справка
"""

from __future__ import annotations

import json
import os
import platform
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

APP_NAME = "LongCall 98"
SLUG = "longcall98"
DEFAULT_REPO = "123asxcqasdc/longcall"
REPO = os.environ.get("LONGCALL_REPO", DEFAULT_REPO)
SITE = "https://longcall.c6t.ru/"
RELEASES_URL = f"https://github.com/{REPO}/releases"
BUILT_VERSION = "__LONGCALL_VERSION__"
if BUILT_VERSION.startswith("__"):
    # запуск из репозитория, без подстановки на сборке
    BUILT_VERSION = "0.0.0"

USER_AGENT = f"{APP_NAME.replace(' ', '')}-Linux-Installer/{BUILT_VERSION}"
CHUNK = 256 * 1024

# longcall98-1.2.4-amd64.deb
ASSET_RE = re.compile(r"^longcall98-(?P<version>\d[^/]*)-(?P<arch>amd64|arm64)\.deb$", re.IGNORECASE)


class InstallerError(Exception):
    """Ошибка, текст которой можно показать пользователю как есть."""


class Cancelled(InstallerError):
    """Пользователь нажал «Отмена»."""


# --------------------------------------------------------------------------- i18n

STRINGS = {
    "ru": {
        "title": "Установщик LongCall 98",
        "subtitle": "Аудиозвонки до 4 человек в стиле Windows 9x",
        "searching": "Ищу свежий релиз…",
        "found": "Версия {version} · пакет .deb ({size})",
        "installed": "Уже установлено: {version}",
        "not_installed": "Приложение ещё не установлено",
        "deb_only": (
            "Этот установщик ставит только пакеты .deb — Debian, Ubuntu, Mint, "
            "Pop!_OS и их производные.\n"
            "В вашей системе нет dpkg/apt. Скачайте AppImage: {site} — "
            "он работает без установки."
        ),
        "arch_unsupported": (
            "Для архитектуры {arch} готовой сборки .deb пока нет.\n"
            "Скачайте AppImage: {site}"
        ),
        "no_package": (
            "Не удалось найти пакет .deb в релизах {repo}.\n"
            "Проверьте подключение к интернету или скачайте файл вручную: {releases}"
        ),
        "download": "Скачиваю {name}",
        "downloading": "Скачано {done} из {total}",
        "installing": "Устанавливаю пакет…",
        "installed_ok": "Готово: {APP} {version} установлен",
        "menu_hint": "Приложение появилось в меню «Интернет» и запускается командой longcall98.",
        "already_newer": "Установлена версия {installed}, в релизе — {version}.",
        "auth": "Понадобится пароль администратора — его спросит система.",
        "ask": "Установить {APP} {version}?",
        "closed": "Закрыть",
        "cancel": "Отмена",
        "install": "Установить",
        "launch": "Запустить",
        "cancelled": "Установка отменена.",
        "no_sudo": "Не найдены pkexec и sudo — установить пакет нельзя.",
        "bad_package": "Скачанный файл повреждён или это не .deb.",
        "no_file": "Файл не найден: {path}",
        "need_auto": "Для установки без вопросов нужен флаг --auto.",
        "exit_code": "apt/dpkg завершился с кодом {code}. Подробности — в журнале.",
        "failed": "Ошибка: {message}",
        "press_enter": "Нажмите Enter, чтобы закрыть окно…",
        "manual_install": "Поставить пакет можно вручную: sudo apt install {path}",
        "log": "Журнал",
        "receipt": "Установщик LongCall 98 · {version}",
        "yes": "Установить",
        "no": "Отмена",
    },
    "en": {
        "title": f"{APP_NAME} Installer",
        "subtitle": "Audio calls for up to 4 people, Windows 9x style",
        "searching": "Looking for the latest release…",
        "found": "Version {version} · .deb package ({size})",
        "installed": "Already installed: {version}",
        "not_installed": "Not installed yet",
        "deb_only": (
            "This installer only installs .deb packages — Debian, Ubuntu, Mint, "
            "Pop!_OS and derivatives.\n"
            "Your system has no dpkg/apt. Download the AppImage instead: {site} — "
            "it runs without installation."
        ),
        "arch_unsupported": (
            "There is no .deb build for {arch} yet.\n"
            "Download the AppImage: {site}"
        ),
        "no_package": (
            "No .deb package found in the releases of {repo}.\n"
            "Check your connection or download it manually: {releases}"
        ),
        "download": "Downloading {name}",
        "downloading": "{done} of {total}",
        "installing": "Installing the package…",
        "installed_ok": "Done: {APP} {version} installed",
        "menu_hint": "The app is now in the «Internet» menu and starts with the longcall98 command.",
        "already_newer": "Installed {installed}, the release has {version}.",
        "auth": "You will be asked for the administrator password.",
        "ask": "Install {APP} {version}?",
        "closed": "Close",
        "cancel": "Cancel",
        "install": "Install",
        "launch": "Launch",
        "cancelled": "Installation cancelled.",
        "no_sudo": "Neither pkexec nor sudo found — cannot install the package.",
        "bad_package": "The downloaded file is broken or is not a .deb.",
        "no_file": "File not found: {path}",
        "need_auto": "Use --auto to install without questions.",
        "exit_code": "apt/dpkg exited with code {code}. See the log for details.",
        "failed": "Error: {message}",
        "press_enter": "Press Enter to close this window…",
        "manual_install": "You can install it manually: sudo apt install {path}",
        "log": "Log",
        "receipt": f"{APP_NAME} installer · {{version}}",
        "yes": "Install",
        "no": "Cancel",
    },
}

_lang = "ru"


def tr(key, **kwargs):
    table = STRINGS.get(_lang) or STRINGS["ru"]
    text = table.get(key) or STRINGS["ru"].get(key, key)
    text = text.replace("{site}", SITE).replace("{releases}", RELEASES_URL)
    text = text.replace("{repo}", REPO).replace("{APP}", APP_NAME)
    if kwargs:
        text = text.format(**kwargs)
    return text


def pick_language(forced=None):
    global _lang
    if forced in ("ru", "en"):
        _lang = forced
        return
    env = (os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES")
           or os.environ.get("LANG") or "")
    _lang = "ru" if env.lower().startswith("ru") else "en"


# ------------------------------------------------------------------- system info

def read_os_release():
    info = {}
    try:
        with open("/etc/os-release", "r", encoding="utf-8", errors="ignore") as fp:
            for line in fp:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                info[key.strip()] = value.strip().strip("\"'")
    except OSError:
        pass
    return info


def os_pretty_name():
    info = read_os_release()
    return info.get("PRETTY_NAME") or info.get("NAME") or platform.system()


def has_deb_tools():
    return bool(shutil.which("dpkg") or shutil.which("apt-get"))


def detect_arch():
    """Возвращает имя архитектуры для имени файла .deb: amd64 / arm64."""
    machine = platform.machine().lower()
    if machine in ("x86_64", "amd64", "x64"):
        return "amd64"
    if machine in ("aarch64", "arm64"):
        return "arm64"
    raise InstallerError(tr("arch_unsupported", arch=machine))


def installed_version():
    if not shutil.which("dpkg-query"):
        return None
    try:
        out = subprocess.check_output(
            ["dpkg-query", "-W", "-f=${Status}\t${Version}", SLUG],
            stderr=subprocess.DEVNULL,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    if "install ok installed" not in out:
        return None
    parts = out.split("\t")
    return parts[1].split("-")[0] if len(parts) > 1 else None


# --------------------------------------------------------------------- release

def http_json(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                               "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def http_size(url, timeout=20):
    """Размер файла по HEAD, с запасным вариантом через первый байт."""
    try:
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return int(resp.headers.get("Content-Length") or 0), resp.geturl()
    except Exception:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                                   "Range": "bytes=0-0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            total = 0
            content_range = resp.headers.get("Content-Range") or ""
            match = re.search(r"/(\d+)$", content_range)
            if match:
                total = int(match.group(1))
            return total, resp.geturl()


def asset_for(release, arch):
    for asset in release.get("assets") or []:
        name = asset.get("name") or ""
        match = ASSET_RE.match(name)
        if match and match.group("arch").lower() == arch:
            return {
                "tag": release.get("tag_name") or "",
                "version": match.group("version"),
                "name": name,
                "url": asset.get("browser_download_url") or "",
                "size": int(asset.get("size") or 0),
                "page": release.get("html_url") or RELEASES_URL,
            }
    return None


def resolve_package(tag=None):
    """Ищет .deb последнего релиза. Возвращает словарь с url/size/version."""
    arch = detect_arch()

    endpoints = []
    if tag:
        wanted = tag if tag.startswith("v") else f"v{tag}"
        endpoints.append(f"https://api.github.com/repos/{REPO}/releases/tags/{wanted}")
    endpoints.append(f"https://api.github.com/repos/{REPO}/releases?per_page=30")

    for url in endpoints:
        try:
            payload = http_json(url)
        except Exception:
            continue
        releases = payload if isinstance(payload, list) else [payload]
        for release in releases:
            if release.get("draft") or release.get("prerelease"):
                continue
            found = asset_for(release, arch)
            if found:
                return found

    # GitHub API мог упереться в лимит запросов (60 в час на IP) — тогда
    # пробуем прямую ссылку на релиз той версии, с которой собран установщик.
    for version in (tag.lstrip("v") if tag else BUILT_VERSION,):
        name = f"{SLUG}-{version}-{arch}.deb"
        url = f"https://github.com/{REPO}/releases/download/v{version}/{name}"
        try:
            size, _ = http_size(url)
        except Exception:
            continue
        if size:
            return {"tag": f"v{version}", "version": version, "name": name,
                    "url": url, "size": size, "page": RELEASES_URL}

    raise InstallerError(tr("no_package"))


# -------------------------------------------------------------------- download

def human_size(num):
    if not num:
        return "?"
    units = ["Б", "КБ", "МБ", "ГБ"]
    value = float(num)
    for unit in units:
        if value < 1024 or unit == units[-1]:
            return f"{value:.0f} {unit}" if unit == "Б" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{num} Б"


def download(url, dest, expected_size=0, progress=None, cancel=None):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    done = 0
    started = time.monotonic()
    with urllib.request.urlopen(req, timeout=60) as resp, open(dest, "wb") as fp:
        total = int(resp.headers.get("Content-Length") or expected_size or 0)
        if progress:
            progress(0, total, 0.0)
        while True:
            if cancel is not None and cancel.is_set():
                raise Cancelled(tr("cancelled"))
            chunk = resp.read(CHUNK)
            if not chunk:
                break
            fp.write(chunk)
            done += len(chunk)
            if progress:
                elapsed = max(0.001, time.monotonic() - started)
                progress(done, total, done / elapsed)
    if expected_size and done != expected_size:
        raise InstallerError(tr("bad_package"))
    check_deb(dest)
    return dest


def check_deb(path):
    """deb — это ar-архив, поэтому файл обязан начинаться с «!<arch>»."""
    try:
        with open(path, "rb") as fp:
            head = fp.read(8)
        size = os.path.getsize(path)
    except OSError as exc:
        raise InstallerError(tr("no_file", path=path)) from exc
    if not head.startswith(b"!<arch>") or size == 0:
        raise InstallerError(tr("bad_package"))


# --------------------------------------------------------------------- install

def install_command(pkg_path):
    script = (
        'pkg="$1"; '
        'if command -v apt-get >/dev/null 2>&1; then '
        '  apt-get install -y --allow-downgrades "$pkg" '
        '  || { dpkg -i "$pkg" && apt-get install -f -y; }; '
        'elif command -v dpkg >/dev/null 2>&1; then '
        '  dpkg -i "$pkg"; '
        'else echo "dpkg/apt не найдены" >&2; exit 1; fi'
    )
    if shutil.which("pkexec"):
        return ["pkexec", "sh", "-c", script, "longcall-installer", pkg_path]
    if shutil.which("sudo"):
        return ["sudo", "sh", "-c", script, "longcall-installer", pkg_path]
    raise InstallerError(tr("no_sudo"))


def install_package(pkg_path, log=None, cancel=None):
    cmd = install_command(pkg_path)
    if log:
        log(f"$ {' '.join(cmd[:3])} …")
    process = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )

    # apt пишет построчно, но ждать readline в основном потоке нельзя: тогда
    # кнопка «Отмена» не сработает, пока apt/пользователь не ответит.
    lines = queue.Queue()

    def pump():
        for line in process.stdout or []:
            lines.put(line.rstrip())
        lines.put(None)

    threading.Thread(target=pump, daemon=True).start()

    while True:
        if cancel is not None and cancel.is_set():
            process.terminate()
            raise Cancelled(tr("cancelled"))
        try:
            item = lines.get(timeout=0.15)
        except queue.Empty:
            if process.poll() is not None:
                break
            continue
        if item is None:
            break
        if log and item:
            log(item)
    process.wait()
    if process.returncode != 0:
        raise InstallerError(tr("exit_code", code=process.returncode))


def launch_app():
    exe = shutil.which(SLUG)
    if not exe:
        return False
    try:
        subprocess.Popen([exe], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
        return True
    except OSError:
        return False


# ------------------------------------------------------------------------- GUI

class Job:
    """Что делает установщик: находит релиз, скачивает, ставит."""

    def __init__(self):
        self.cancel = threading.Event()
        self.package = None
        self.version = None
        self.path = None

    def find(self):
        if not has_deb_tools():
            raise InstallerError(tr("deb_only"))
        self.package = resolve_package()
        self.version = self.package["version"]
        return self.package

    def run(self, progress=None, log=None):
        if not self.package:
            self.find()
        workdir = tempfile.mkdtemp(prefix="longcall-installer-")
        self.path = os.path.join(workdir, self.package["name"])
        try:
            download(self.package["url"], self.path, self.package.get("size") or 0,
                     progress=progress, cancel=self.cancel)
            if log:
                log(tr("installing"))
            install_package(self.path, log=log, cancel=self.cancel)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
        return self.version


def gtk_wizard(job):
    try:
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import GLib, Gtk
    except Exception:
        return False

    window = Gtk.Window(title=tr("title"))
    window.set_default_size(560, 440)
    window.set_border_width(16)
    window.set_position(Gtk.WindowPosition.CENTER)

    outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
    window.add(outer)

    head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)

    # Значок в шапке — ровно 48×48. В AppDir иконка лежит в 512×512, и если
    # отдать её Gtk.Image как есть, она растягивается на пол-окна.
    icon_path = os.path.realpath(os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "..", "share", "icons", "hicolor", "512x512", "apps", f"{SLUG}.png"))
    icon = None
    if os.path.isfile(icon_path):
        try:
            from gi.repository import GdkPixbuf
            pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(icon_path, 48, 48, True)
            icon = Gtk.Image.new_from_pixbuf(pixbuf)
        except Exception:
            icon = None
    if icon is not None:
        icon.set_valign(Gtk.Align.START)
        head.pack_start(icon, False, False, 0)

    titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    name_label = Gtk.Label(xalign=0)
    name_label.set_markup(f"<b><span size='x-large'>{APP_NAME}</span></b>")
    titles.pack_start(name_label, False, False, 0)
    titles.pack_start(Gtk.Label(label=tr("subtitle"), xalign=0), False, False, 0)
    status = Gtk.Label(label=tr("searching"), xalign=0)
    status.set_line_wrap(True)
    titles.pack_start(status, False, False, 0)
    head.pack_start(titles, True, True, 0)
    outer.pack_start(head, False, False, 0)

    try:
        machine = detect_arch()
    except InstallerError:
        machine = platform.machine()

    system = Gtk.Label(xalign=0)
    system.set_markup(f"<small>{os_pretty_name()} · {machine}</small>")
    outer.pack_start(system, False, False, 0)

    bar = Gtk.ProgressBar()
    bar.set_show_text(True)
    outer.pack_start(bar, False, False, 0)

    log_view = Gtk.TextView()
    log_view.set_editable(False)
    log_view.set_cursor_visible(False)
    log_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
    log_scroll = Gtk.ScrolledWindow()
    log_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
    log_scroll.set_min_content_height(110)
    log_scroll.add(log_view)
    outer.pack_start(log_scroll, True, True, 0)

    footnote = Gtk.Label(xalign=0)
    footnote.set_markup(f"<small>{tr('receipt', version=BUILT_VERSION)}</small>")
    outer.pack_start(footnote, False, False, 0)

    buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
    buttons.set_halign(Gtk.Align.END)
    close_button = Gtk.Button(label=tr("cancel"))
    action_button = Gtk.Button(label=tr("install"))
    buttons.pack_start(close_button, False, False, 0)
    buttons.pack_start(action_button, False, False, 0)
    outer.pack_start(buttons, False, False, 0)

    state = {"ready": False, "busy": False, "done": False, "presented": False}

    def ui(func):
        GLib.idle_add(func)

    def log(text):
        def apply():
            buffer = log_view.get_buffer()
            buffer.insert(buffer.get_end_iter(), text + "\n")
            mark = buffer.create_mark(None, buffer.get_end_iter(), False)
            log_view.scroll_mark_onscreen(mark)
            return False
        ui(apply)

    def show_package(package, installed):
        def apply():
            state["ready"] = True
            status.set_text(tr("found", version=package["version"],
                               size=human_size(package.get("size"))))
            if installed:
                log(tr("installed", version=installed))
                log(tr("already_newer", installed=installed, version=package["version"]))
            log(tr("auth"))
            action_button.set_sensitive(True)
            return False
        ui(apply)

    def show_error(message):
        def apply():
            state["busy"] = False
            state["done"] = True
            status.set_text(tr("failed", message=message))
            bar.set_fraction(0.0)
            action_button.set_label(tr("closed"))
            action_button.set_sensitive(True)
            close_button.set_sensitive(False)
            return False
        ui(apply)

    def show_done():
        def apply():
            state["busy"] = False
            state["done"] = True
            status.set_text(tr("installed_ok", version=job.version))
            bar.set_fraction(1.0)
            action_button.set_label(tr("launch"))
            action_button.set_sensitive(True)
            close_button.set_label(tr("closed"))
            return False
        ui(apply)

    def progress(done, total, speed):
        def apply():
            if total:
                bar.set_fraction(min(1.0, done / total))
                bar.set_text(f"{human_size(done)} / {human_size(total)}")
            else:
                bar.pulse()
                bar.set_text(human_size(done))
            return False
        ui(apply)

    def resolve_worker():
        try:
            package = job.find()
            show_package(package, installed_version())
        except Cancelled:
            ui(window.destroy)
        except InstallerError as exc:
            log(str(exc))
            show_error(str(exc))
        except Exception as exc:
            log(f"{type(exc).__name__}: {exc}")
            show_error(str(exc))

    def ask_on_main(package):
        """Диалог подтверждения — обязательно в главном потоке GTK."""
        answer = {"ok": False, "shown": False}
        event = threading.Event()

        def run_dialog():
            if not window.get_visible():
                event.set()
                return False
            dialog = Gtk.MessageDialog(
                transient_for=window,
                flags=0,
                message_type=Gtk.MessageType.QUESTION,
                buttons=Gtk.ButtonsType.NONE,
                text=tr("ask", version=package["version"]),
            )
            dialog.format_secondary_text(
                f"{package['name']} · {human_size(package.get('size'))}")
            dialog.add_button(tr("no"), Gtk.ResponseType.CANCEL)
            dialog.add_button(tr("yes"), Gtk.ResponseType.OK)
            answer["shown"] = True
            answer["ok"] = dialog.run() == Gtk.ResponseType.OK
            dialog.destroy()
            event.set()
            return False

        ui(run_dialog)
        event.wait(600)
        return answer["ok"]

    def install_worker():
        job.cancel.clear()
        try:
            package = job.package
            if not ask_on_main(package):
                ui(window.destroy)
                return
            log(tr("download", name=package["name"]))
            job.run(progress=progress, log=log)
            log(tr("menu_hint"))
            show_done()
        except Cancelled:
            def apply():
                state["busy"] = False
                state["done"] = False
                status.set_text(tr("cancelled"))
                bar.set_fraction(0.0)
                action_button.set_label(tr("install"))
                action_button.set_sensitive(True)
                return False
            ui(apply)
        except InstallerError as exc:
            log(str(exc))
            show_error(str(exc))
        except Exception as exc:
            log(f"{type(exc).__name__}: {exc}")
            show_error(str(exc))

    def on_action(_widget):
        if state["done"]:
            launch_app()
            window.destroy()
            return
        if not state["ready"] or state["busy"]:
            return
        state["busy"] = True
        action_button.set_sensitive(False)
        action_button.set_label(tr("install"))
        threading.Thread(target=install_worker, daemon=True).start()

    def on_close(_widget):
        if state["busy"]:
            job.cancel.set()
            status.set_text(tr("cancelled"))
            return
        window.destroy()

    action_button.set_sensitive(False)
    action_button.connect("clicked", on_action)
    close_button.connect("clicked", on_close)
    window.connect("destroy", Gtk.main_quit)
    window.show_all()
    threading.Thread(target=resolve_worker, daemon=True).start()
    Gtk.main()
    return True


# ----------------------------------------------------------------- zenity / CLI

def zenity():
    return shutil.which("zenity")


def zenity_error(message):
    tool = zenity()
    if tool:
        subprocess.call([tool, "--error", f"--title={tr('title')}",
                         f"--text={message}", "--width=460"])
        return
    print(message, file=sys.stderr)


class ZenityProgress:
    def __init__(self, text):
        self.process = None
        tool = zenity()
        if not tool:
            return
        try:
            self.process = subprocess.Popen(
                [tool, "--progress", f"--title={tr('title')}", "--auto-close",
                 "--width=460", f"--text={text}", "--percentage=0"],
                stdin=subprocess.PIPE,
                text=True,
            )
        except OSError:
            self.process = None

    def update(self, percent, text=None):
        if not self.process or not self.process.stdin:
            return
        line = f"{max(0, min(100, int(percent)))}\n"
        if text:
            line = f"# {text}\n{line}"
        try:
            self.process.stdin.write(line)
            self.process.stdin.flush()
        except OSError:
            self.process = None

    def close(self):
        if self.process and self.process.poll() is None:
            try:
                self.process.stdin.close()
            except OSError:
                pass
            self.process.wait()


def zenity_flow(job):
    tool = zenity()
    if not tool:
        return False
    try:
        package = job.find()
    except InstallerError as exc:
        zenity_error(str(exc))
        return True
    installed = installed_version()
    text = tr("found", version=package["version"], size=human_size(package.get("size")))
    if installed:
        text += f"\n{tr('installed', version=installed)}"
    text += f"\n\n{tr('auth')}"
    answer = subprocess.call([tool, "--question", f"--title={tr('title')}",
                              f"--text={text}", "--width=460",
                              f"--ok-label={tr('yes')}", f"--cancel-label={tr('no')}"])
    if answer != 0:
        return True

    bar = ZenityProgress(tr("download", name=package["name"]))
    try:
        def progress(done, total, speed):
            if total:
                bar.update(100 * done / total,
                           f"{human_size(done)} / {human_size(total)} · {human_size(int(speed))}/с")
            else:
                bar.update(0, human_size(done))

        job.run(progress=progress)
        bar.close()
        subprocess.call([tool, "--info", f"--title={tr('title')}",
                         f"--text={tr('installed_ok', version=job.version)}\n\n{tr('menu_hint')}",
                         "--width=460"])
        launch_app()
    except InstallerError as exc:
        bar.close()
        zenity_error(str(exc))
    return True


def cli_flow(job, auto=False, relaunch=True):
    if not has_deb_tools():
        print(tr("deb_only"), file=sys.stderr)
        return 1
    package = job.find()
    installed = installed_version()
    print(f"{APP_NAME} {package['version']} · {package['name']} · {human_size(package.get('size'))}")
    if installed:
        print(tr("installed", version=installed))
    if not auto:
        if not sys.stdin.isatty():
            print(tr("need_auto"), file=sys.stderr)
            return 1
        answer = input(f"{tr('ask', version=package['version'])} [y/N] ").strip().lower()
        if answer not in ("y", "yes", "д", "да"):
            print(tr("cancelled"))
            return 1
    print(tr("auth"))
    last = [0.0]

    def progress(done, total, speed):
        now = time.monotonic()
        if now - last[0] < 0.2 and done != total:
            return
        last[0] = now
        if total:
            percent = 100 * done / total
            print(f"\r{percent:5.1f}%  {human_size(done)} / {human_size(total)}  "
                  f"{human_size(int(speed))}/с", end="", flush=True)
        else:
            print(f"\r{human_size(done)}", end="", flush=True)

    job.run(progress=progress, log=lambda line: print(f"  {line}"))
    print()
    print(tr("installed_ok", version=job.version))
    print(tr("menu_hint"))
    if relaunch:
        launch_app()
    return 0


# ------------------------------------------------------------------------ main

def parse_args(argv):
    options = {"cli": False, "auto": False, "tag": None, "deb": None,
               "relaunch": True, "lang": None, "version": False, "help": False}
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg in ("--cli", "-c"):
            options["cli"] = True
        elif arg in ("--auto", "--yes", "-y", "--autoupdate", "--auto-update"):
            options["auto"] = True
        elif arg in ("--no-relaunch",):
            options["relaunch"] = False
        elif arg in ("--version", "-v"):
            options["version"] = True
        elif arg in ("--help", "-h"):
            options["help"] = True
        elif arg == "--tag" and index + 1 < len(argv):
            index += 1
            options["tag"] = argv[index]
        elif arg.startswith("--tag="):
            options["tag"] = arg.split("=", 1)[1]
        elif arg == "--deb" and index + 1 < len(argv):
            index += 1
            options["deb"] = argv[index]
        elif arg.startswith("--deb="):
            options["deb"] = arg.split("=", 1)[1]
        elif arg == "--lang" and index + 1 < len(argv):
            index += 1
            options["lang"] = argv[index]
        elif arg.startswith("--lang="):
            options["lang"] = arg.split("=", 1)[1]
        index += 1
    return options


def main(argv=None):
    options = parse_args(argv if argv is not None else sys.argv[1:])
    pick_language(options["lang"])

    if options["help"]:
        print(__doc__.strip())
        return 0
    if options["version"]:
        print(f"{APP_NAME} Linux Installer {BUILT_VERSION} (deb, {platform.machine()})")
        return 0

    try:
        if options["deb"]:
            path = os.path.abspath(options["deb"])
            check_deb(path)
            job = Job()
            job.path = path
            job.version = "?"
            job.package = {"name": os.path.basename(path), "size": os.path.getsize(path),
                           "version": "?", "url": ""}
            install_package(path, log=print)
            print(tr("installed_ok", version=installed_version() or "?"))
            return 0

        job = Job()
        if options["cli"] or not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            return cli_flow(job, auto=options["auto"], relaunch=options["relaunch"])
        if gtk_wizard(job):
            return 0
        if zenity_flow(job):
            return 0
        return cli_flow(job, auto=options["auto"], relaunch=options["relaunch"])
    except Cancelled:
        print(tr("cancelled"), file=sys.stderr)
        return 1
    except InstallerError as exc:
        message = tr("failed", message=str(exc))
        print(message, file=sys.stderr)
        if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
            zenity_error(message)
        return 1


if __name__ == "__main__":
    sys.exit(main())
