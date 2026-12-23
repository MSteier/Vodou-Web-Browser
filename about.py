"""About dialog: version info, update check, and a one-click updater.

Vodou has three independently updatable parts:
  * the app itself — this git checkout; updated with `git pull`
  * the engine — the Chromium/Qt build bundled in the PyQt6-WebEngine
    package; staged and installed after exit by the coordinated updater
  * the malicious-site definitions — the local Safe Browsing host lists,
    refreshed straight from their public feeds (see safebrowsing.py)

UpdateChecker discovers newer versions of the first two (GitHub raw for the
app's APP_VERSION, PyPI's JSON API for the engine) without blocking the UI, and
AboutDialog's single button checks all three in sequence. Git runs through
QProcess; the engine uses updater_ui's backup, verification and restart flow.
"""

from __future__ import annotations

import json
import os
import re
import socket
import sys
import time
from importlib import metadata
from pathlib import Path

from PyQt6.QtCore import (
    PYQT_VERSION_STR,
    QT_VERSION_STR,
    QObject,
    QProcess,
    QSize,
    Qt,
    QTimer,
    QUrl,
    pyqtSignal,
)
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

import app_update
from i18n import tr
from theme import make_app_icon

APP_VERSION = "1.54.18"
REPO_URL = "https://github.com/MSteier/Vodou-Web-Browser"

# The Docker image updates by pulling a newer image -- never by git or pip from
# inside the container, where Vodou can't write its own files anyway.
DOCKER_PULL_CMD = "docker pull msteier/vodou:latest"


# What a fresh `docker run` from the Docker Hub quick start looks like. Shown as
# the last update step; users with their own options are told to reuse theirs.
DOCKER_RUN_CMD = ("docker run -d -p 127.0.0.1:8080:8080 "
                  "-v vodou-data:/home/vodou/.vodou msteier/vodou:latest")


def docker_update_commands() -> str:
    """The full, copy-pasteable update sequence for THIS container: pull the
    new image, remove this container, start a fresh one. Docker's default
    hostname is the container's 12-character ID, so `docker rm -f` can name
    the exact container; anything else (a custom --hostname) falls back to a
    placeholder rather than a guess that would remove the wrong thing."""
    host = socket.gethostname()
    cid = host if re.fullmatch(r"[0-9a-f]{12}", host or "") else "<container>"
    return f"{DOCKER_PULL_CMD}\ndocker rm -f {cid}\n{DOCKER_RUN_CMD}"


def in_docker_image() -> bool:
    """True inside the Vodou Docker image. Same test as
    updater.manager.in_docker_image, kept here so the About box and the
    footer never depend on the updater package importing cleanly."""
    return (bool(os.environ.get("VODOU_DOCKER_IMAGE"))
            or Path("/.dockerenv").exists())

_REPO_DIR = Path(__file__).resolve().parent
# {branch} is filled in per-checkout (see _git_branch) so the version check
# reads the same ref that "git pull" will actually fetch. Hardcoding "master"
# here would silently check a different branch than the one being pulled --
# it stayed unnoticed while this checkout tracked master, but a "master"-only
# check is wrong on a checkout that tracks any other branch (e.g. this one
# once tracked linux-support): it can miss real updates on that branch, or
# flag one that a --ff-only pull from the tracked branch would never bring in.
_RAW_ABOUT_URL_TEMPLATE = ("https://raw.githubusercontent.com/MSteier/"
                           "Vodou-Web-Browser/{branch}/about.py")
_PYPI_JSON_URL = "https://pypi.org/pypi/PyQt6-WebEngine/json"


def _git_head() -> str:
    """Short hash of the checked-out commit, read straight from .git files
    (no git subprocess — works under pythonw without a console flash, and
    even when git isn't installed). Empty string when unavailable."""
    git = _REPO_DIR / ".git"
    try:
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        if head.startswith("ref: "):
            ref = head[5:]
            ref_file = git.joinpath(*ref.split("/"))
            if ref_file.exists():
                head = ref_file.read_text(encoding="utf-8").strip()
            else:  # ref may live in packed-refs instead
                head = ""
                for line in (git / "packed-refs").read_text(
                        encoding="utf-8").splitlines():
                    if line.endswith(" " + ref):
                        head = line.split(" ", 1)[0]
                        break
    except OSError:
        return ""
    head = head[:7]
    return head if all(c in "0123456789abcdef" for c in head) else ""


def _git_branch() -> str:
    """Name of the currently checked-out branch, read the same way as
    _git_head (no git subprocess). Empty string for a detached HEAD or when
    unavailable -- callers fall back to "master" in that case."""
    git = _REPO_DIR / ".git"
    try:
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    if head.startswith("ref: refs/heads/"):
        return head[len("ref: refs/heads/"):]
    return ""


GIT_COMMIT = _git_head()
# Version as shown to the user, e.g. "1.4.0 (28fae28)" — the commit hash pins
# the exact code an issue report is about.
VERSION_DISPLAY = APP_VERSION + (f" ({GIT_COMMIT})" if GIT_COMMIT else "")


def _version_tuple(version: str) -> tuple[int, ...]:
    # Only each segment's LEADING number counts. Collecting every digit read
    # "10-r1" (a Docker image revision) and "10rc1" (a release candidate) as
    # 101, making them look newer than 11. A suffix like that is not a newer
    # version of the app, so it compares equal to the plain number.
    parts = []
    for piece in version.split("."):
        digits = re.match(r"\d*", piece.strip()).group()
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def is_newer(remote: str, local: str) -> bool:
    return _version_tuple(remote) > _version_tuple(local)


def _read_local_app_version() -> str:
    """APP_VERSION as it stands in about.py *on disk*. After a git pull this is
    the newly pulled value, while the APP_VERSION constant above is still the
    version the running process started with. Empty string when unreadable."""
    try:
        text = (_REPO_DIR / "about.py").read_text(encoding="utf-8")
    except OSError:
        return ""
    match = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', text)
    return match.group(1) if match else ""


def installed_engine_version() -> str:
    """The bundled Chromium/Qt engine package version, or 'unknown'."""
    try:
        return metadata.version("PyQt6-WebEngine")
    except Exception:
        return "unknown"


# The engine is the security-critical part of the browser and Vodou's engine
# updates less often than Chrome's, so an outdated engine is nudged harder than
# an outdated app: a distinct footer state, and a startup reminder throttled to
# at most once a day. Staleness is tracked by when the newer engine was FIRST
# seen available, an honest time-based "how far behind".
UPDATE_STATE_FILE = Path.home() / ".vodou" / "update_state.json"
_ENGINE_NAG_INTERVAL_S = 24 * 3600  # at most one engine reminder dialog per day


def _load_update_state() -> dict:
    try:
        data = json.loads(UPDATE_STATE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_update_state(data: dict) -> None:
    try:
        UPDATE_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = UPDATE_STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(UPDATE_STATE_FILE)
    except OSError:
        pass


def note_engine_outdated(latest: str) -> int:
    """Record that engine `latest` is available; return whole days the engine
    has been out of date (0 the first time this version is seen)."""
    st = _load_update_state()
    if st.get("engine_latest") != latest:
        st = {"engine_latest": latest, "first_seen": time.time(),
              "last_nagged": 0.0}
        _save_update_state(st)
    first = float(st.get("first_seen") or time.time())
    return max(0, int((time.time() - first) // 86400))


def clear_engine_outdated() -> None:
    """The engine is current — forget any staleness/reminder tracking."""
    try:
        UPDATE_STATE_FILE.unlink()
    except OSError:
        pass


def engine_nag_due() -> bool:
    """Whether enough time has passed to show the engine reminder again."""
    last = float(_load_update_state().get("last_nagged") or 0.0)
    return (time.time() - last) >= _ENGINE_NAG_INTERVAL_S


def mark_engine_nagged() -> None:
    st = _load_update_state()
    st["last_nagged"] = time.time()
    _save_update_state(st)


class UpdateChecker(QObject):
    """Async check for newer versions of the app (GitHub) and engine (PyPI).

    Emits finished(vodou, engine) where each is the newer version string or
    None. Both requests are plain anonymous HTTPS GETs of public files — no
    identifiers are sent, and any network failure is silently treated as
    "no update".
    """

    finished = pyqtSignal(object, object)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._nam = QNetworkAccessManager(self)
        self._vodou: str | None = None
        self._engine: str | None = None
        self._pending = 0
        self.failed = False   # true when Vodou's own check didn't get through

    def start(self) -> None:
        if self._pending:
            return  # a check is already in flight; don't stack another
        self._vodou = None
        self._engine = None
        self.failed = False
        if getattr(sys, "frozen", False):
            # A packaged build can only install a published release, and its
            # engine ships inside that release.
            checks = ((app_update.RELEASE_API, self._parse_release),)
        else:
            raw_about_url = _RAW_ABOUT_URL_TEMPLATE.format(
                branch=_git_branch() or "master")
            checks = ((raw_about_url, self._parse_vodou),
                      (_PYPI_JSON_URL, self._parse_engine))
        for url, handler in checks:
            reply = self._nam.get(QNetworkRequest(QUrl(url)))
            self._pending += 1
            reply.finished.connect(
                lambda r=reply, h=handler: self._on_reply(r, h))

    def _on_reply(self, reply, handler) -> None:
        try:
            if reply.error() == QNetworkReply.NetworkError.NoError:
                handler(bytes(reply.readAll()).decode("utf-8", "replace"))
            elif handler != self._parse_engine:
                self.failed = True
        except Exception:
            # a failed check must never disturb the browser
            if handler != self._parse_engine:
                self.failed = True
        finally:
            reply.deleteLater()
            self._pending -= 1
            if self._pending == 0:
                self.finished.emit(self._vodou, self._engine)

    def _parse_vodou(self, text: str) -> None:
        match = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', text)
        if match and is_newer(match.group(1), APP_VERSION):
            self._vodou = match.group(1)

    def _parse_release(self, text: str) -> None:
        latest = app_update.parse_release(text).version
        if is_newer(latest, APP_VERSION):
            self._vodou = latest

    def _parse_engine(self, text: str) -> None:
        latest = json.loads(text)["info"]["version"]
        installed = metadata.version("PyQt6-WebEngine")
        if is_newer(latest, installed):
            self._engine = latest

# Packages that carry the engine + toolkit. Upgrading PyQt6-WebEngine pulls the
# matching Qt/Chromium binaries; PyQt6 keeps the widget layer in step.

# How long the definitions step waits for the feeds before giving up on them.
# SafeBrowsing.refresh() is fire-and-forget and stays silent when every feed
# fails, so the wait must be bounded or the summary would never appear.
_DEFINITIONS_TIMEOUT_MS = 60_000


def engine_versions() -> dict[str, str]:
    """Best-effort version strings for the About screen."""
    py = f"{sys.version_info.major}.{sys.version_info.minor}." \
         f"{sys.version_info.micro}"
    info = {
        "Vodou": VERSION_DISPLAY,
        "Chromium engine": "unknown",
        # Qt stays on one Chromium base per release but backports security
        # fixes from newer Chrome, so the base version alone overstates how
        # far behind Chrome the engine is on security.
        "Security patches": "unknown",
        "Qt WebEngine": "unknown",
        "Qt": QT_VERSION_STR,
        "PyQt6": PYQT_VERSION_STR,
        "Python": py,
    }
    try:
        from PyQt6.QtWebEngineCore import (
            qWebEngineChromiumSecurityPatchVersion,
            qWebEngineChromiumVersion,
            qWebEngineVersion,
        )
        info["Chromium engine"] = qWebEngineChromiumVersion()
        info["Security patches"] = \
            f"Chrome {qWebEngineChromiumSecurityPatchVersion()}"
        info["Qt WebEngine"] = qWebEngineVersion()
    except Exception:
        pass
    return info


def _engine_pending() -> bool:
    """True when an engine update is staged or was interrupted: the Qt &
    WebEngine window is where it gets finished or discarded."""
    try:
        from updater import UpdateManager
        pending = UpdateManager().pending() or {}
        # A finished or rolled-back run leaves its status behind; ignore it.
        return (pending.get("phase") == "staged"
                or bool(pending.get("interrupted")))
    except Exception:
        return False


class AboutDialog(QDialog):
    # (app_or_engine_updated, had_problems) — lets the main window update
    # its footer version tag after a one-click update run.
    update_finished = pyqtSignal(bool, bool)

    def __init__(self, parent=None, safe_browsing=None):
        super().__init__(parent)
        self.setWindowTitle(tr("About Vodou"))
        self.setMinimumWidth(420)
        self._proc: QProcess | None = None
        self._output = ""
        # The live SafeBrowsing instance, so the update run can refresh the
        # malicious-site definitions too. None when the caller has none, in
        # which case that step is simply skipped.
        self._safe_browsing = safe_browsing
        self._defs_timer: QTimer | None = None
        self._defs_done = True
        self._defs_before = 0

        outer = QVBoxLayout(self)

        header = QHBoxLayout()
        icon = QLabel()
        icon.setPixmap(make_app_icon().pixmap(QSize(72, 72)))
        header.addWidget(icon)

        title_box = QVBoxLayout()
        name = QLabel("Vodou")
        name.setStyleSheet("font-size: 22pt; font-weight: 700;")
        company = QLabel(tr("by Mist Technologies"))
        company.setTextFormat(Qt.TextFormat.PlainText)
        company.setStyleSheet("font-size: 11pt; font-weight: 600;")
        tagline = QLabel(tr("A privacy-first browser with a built-in vault."))
        tagline.setTextFormat(Qt.TextFormat.PlainText)
        tagline.setStyleSheet("color: gray;")
        credit = QLabel(tr("Co-authored by Claude Fable 5"))
        credit.setTextFormat(Qt.TextFormat.PlainText)
        credit.setStyleSheet("color: gray;")
        title_box.addWidget(name)
        title_box.addWidget(company)
        title_box.addWidget(tagline)
        title_box.addWidget(credit)
        header.addLayout(title_box)
        header.addStretch()
        outer.addLayout(header)

        versions = engine_versions()
        rows = QLabel("\n".join(f"{tr(k)}:  {v}" for k, v in versions.items()))
        rows.setTextFormat(Qt.TextFormat.PlainText)
        rows.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        rows.setStyleSheet("font-family: Consolas, 'JetBrains Mono', "
                           "'Ubuntu Mono', 'DejaVu Sans Mono', monospace; "
                           "padding: 12px 4px;")
        outer.addWidget(rows)

        self.status = QLabel("")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setStyleSheet("color: gray;")
        self.status.setWordWrap(True)
        self.status.hide()
        outer.addWidget(self.status)

        buttons = QHBoxLayout()
        self.update_btn = QPushButton(tr("Update Vodou && engine…"))
        self.update_btn.setToolTip(tr(
            "One click updates every part: pulls the latest Vodou from "
            "GitHub, offers a verified engine update on restart, then "
            "re-downloads the malicious-site definitions"))
        self.update_btn.clicked.connect(self._on_update_clicked)
        self.update_btn.setEnabled(False)
        buttons.addWidget(self.update_btn)

        # The coordinated Qt/PyQt6/WebEngine updater: resolves a compatible
        # set, backs the current one up, stages + verifies the download, and
        # finishes on restart with automatic rollback. Kept as its own dialog
        # (updater_ui.py) -- see updater/ for the guarantees.
        self.qt_update_btn = QPushButton(tr("Qt & WebEngine…").replace("&", "&&"))
        self.qt_update_btn.setToolTip(tr(
            "Check for a compatible Qt / PyQt6 / Qt WebEngine update, with "
            "backup and rollback. Shows current vs. available versions and a "
            "full diagnostics report."))
        self.qt_update_btn.clicked.connect(self._open_qt_updater)
        self.qt_update_btn.setEnabled(False)
        buttons.addWidget(self.qt_update_btn)

        buttons.addStretch()
        self.close_btn = QPushButton(tr("Close"))
        self.close_btn.setDefault(True)
        self.close_btn.clicked.connect(self.accept)
        buttons.addWidget(self.close_btn)

        if in_docker_image():
            # Neither update button can work in the container: Vodou and its
            # engine are baked into the image. Show the real update path, as
            # exact commands a Docker beginner can paste: pull, remove this
            # container, start a new one.
            self.update_btn.hide()
            self.qt_update_btn.hide()
            commands = docker_update_commands()
            note = QLabel(tr(
                "Running in Docker: updates come as a new image. Click Copy, "
                "then paste these commands into a terminal on your computer "
                "(PowerShell on Windows) and run them. This page disconnects "
                "when the old container is removed; that's expected. If "
                "pasting doesn't work, open the noVNC panel on the left edge "
                "of this page: the commands are in its clipboard box."))
            note.setTextFormat(Qt.TextFormat.PlainText)
            note.setWordWrap(True)
            outer.addWidget(note)
            cmd = QLabel(commands)
            cmd.setTextFormat(Qt.TextFormat.PlainText)
            cmd.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse)
            cmd.setStyleSheet("font-family: Consolas, 'DejaVu Sans Mono', "
                              "monospace; padding: 6px 4px;")
            outer.addWidget(cmd)
            own = QLabel(tr(
                "Started Vodou with your own docker run options? Use that "
                "command for the last line instead, keeping the same -v "
                "volume so your bookmarks and vault carry over."))
            own.setTextFormat(Qt.TextFormat.PlainText)
            own.setWordWrap(True)
            own.setStyleSheet("color: gray;")
            outer.addWidget(own)
            copy_btn = QPushButton(tr("Copy"))
            copy_btn.clicked.connect(
                lambda: QApplication.clipboard().setText(commands))
            buttons.insertWidget(0, copy_btn)
        outer.addLayout(buttons)
        self._new_version: str | None = None
        self._checker: UpdateChecker | None = None
        if not in_docker_image():
            self._check_for_updates()

    def _check_for_updates(self) -> None:
        self._show_status(tr("Checking for updates…"))
        self._checker = UpdateChecker(self)
        self._checker.finished.connect(self._set_available)
        self._checker.start()

    def _show_status(self, text: str) -> None:
        self.status.setText(text)
        self.status.show()

    def _set_available(self, vodou_ver, engine_ver) -> None:
        """Enable the update button only when there is something to install."""
        self._new_version = vodou_ver
        self.update_btn.setEnabled(bool(vodou_ver or engine_ver))
        self.qt_update_btn.setEnabled(bool(engine_ver) or _engine_pending())
        if vodou_ver:
            self._show_status(tr("Vodou {v} is available.").format(v=vodou_ver))
        elif engine_ver:
            self._show_status(
                tr("Engine {v} is available.").format(v=engine_ver))
        elif self._checker is not None and self._checker.failed:
            self._show_status(tr("Couldn't check for updates."))
        else:
            self._show_status(tr("Vodou is up to date."))

    def _on_update_clicked(self) -> None:
        show = getattr(self.parent(), "show_app_update", None)
        if self._new_version and show is not None:
            version = self._new_version
            self.accept()   # the progress window must not sit under this one
            show(version)
        else:
            self._update_all()

    def _open_qt_updater(self):
        """Open the coordinated Qt/PyQt6/WebEngine updater dialog. Imported
        lazily so About stays cheap to open and a problem in the updater UI
        can never stop the About box itself from showing."""
        try:
            from updater_ui import UpdatesDialog
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(
                self, tr("Updater unavailable"),
                tr("The Qt/WebEngine updater could not be loaded: {exc}").format(exc=exc))
            return
        dialog = UpdatesDialog(self)
        dialog.exec()
        return dialog

    # -- app update, staged engine update, then definitions ----------------

    def _update_all(self) -> None:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(tr("Update Vodou & engine"))
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setText(tr(
            "This checks each part of the browser for updates:\n\n"
            "1. Vodou itself — pulls the latest version from GitHub\n"
            "2. The engine — opens the compatible-update dialog to back up "
            "and verify the download, then install it after Vodou exits\n"
            "3. Malicious-site definitions — re-downloads the phishing and "
            "malware lists\n\n"
            "An engine update can download a few hundred MB. Vodou stays "
            "usable while it runs; you'll get a summary when it finishes.\n\n"
            "Update now?"))
        box.setStandardButtons(QMessageBox.StandardButton.Yes
                               | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        if box.exec() != QMessageBox.StandardButton.Yes:
            return

        self.update_btn.setEnabled(False)
        self.update_btn.setText(tr("Updating…"))
        self.status.show()
        # (line, is_already_current, is_trouble) — is_already_current lets
        # _finish drop "nothing to do here" notes once some other part did
        # update; is_trouble is how _finish detects a failure without
        # scanning the (now translatable) text for an English marker word.
        self._results: list[tuple[str, bool, bool]] = []
        # Real flags, so "was something applied?" never depends on matching the
        # wording of a status string.
        self._app_updated = False
        self._engine_status = "not_checked"
        # Definitions are data, not code: they count as "something updated"
        # for the wording, but they never call for a restart.
        self._defs_updated = False
        # Commit the running process started on — compared against HEAD after
        # the pull to tell an actual update apart from "already current".
        self._git_old_head = _git_head()
        self._start_git()

    def _note(self, text: str, *, trouble: bool = False) -> None:
        """Record a summary line about something that happened. `trouble`
        is tracked as an explicit flag rather than scanning the (now
        translatable) text for an English marker word."""
        self._results.append((text, False, trouble))

    def _note_already_current(self, text: str) -> None:
        """Record a 'this part needed nothing' line. Shown only when no part
        updated at all — after a real update, telling the user they already
        have the current version reads as a contradiction of the headline."""
        self._results.append((text, True, False))

    def _start_proc(self, on_finished, on_error, program: str,
                    args: list[str], workdir: str | None = None) -> None:
        self._output = ""
        self._proc = QProcess(self)
        if workdir:
            self._proc.setWorkingDirectory(workdir)
        self._proc.setProcessChannelMode(
            QProcess.ProcessChannelMode.MergedChannels)
        self._proc.readyReadStandardOutput.connect(self._read_output)
        self._proc.finished.connect(on_finished)
        self._proc.errorOccurred.connect(on_error)
        self._proc.start(program, args)

    def _read_output(self) -> None:
        if self._proc is not None:
            chunk = bytes(self._proc.readAllStandardOutput()).decode(
                "utf-8", "replace")
            self._output += chunk

    # step 1: the app itself
    def _start_git(self) -> None:
        if not (_REPO_DIR / ".git").exists():
            self._note(tr(
                "Vodou app: skipped — this copy is not a git checkout. "
                "Get updates from {repo}").format(repo=REPO_URL))
            self._start_engine()
            return
        self.status.setText(tr("Step 1/3: updating Vodou from GitHub…"))
        # --ff-only so a locally modified checkout is never merged or
        # rebased behind the user's back — it fails loudly instead.
        self._start_proc(self._git_finished, self._git_error,
                         "git", ["pull", "--ff-only"], str(_REPO_DIR))

    def _git_error(self, _error) -> None:
        if self._proc is None:
            return
        self._proc = None
        self._note(tr(
            "Vodou app: could not run git — update manually from "
            "{repo}").format(repo=REPO_URL), trouble=True)
        self._start_engine()

    def _git_finished(self, exit_code: int, _status) -> None:
        self._read_output()
        out, self._proc = self._output, None
        if exit_code != 0:
            tail = (out.strip().splitlines() or [tr("unknown git error")])[-1]
            self._note(tr("Vodou app: update FAILED — {tail}").format(tail=tail),
                      trouble=True)
            self._start_engine()
            return
        new_head = _git_head()
        already = "Already up to date" in out or (
            self._git_old_head and new_head == self._git_old_head)
        if already:
            self._note_already_current(
                tr("Vodou app: already the current version."))
            self._start_engine()
            return
        # A real update landed. Report the version change, then fetch the list
        # of commits that came in so the summary can say what actually changed.
        self._app_updated = True
        new_version = _read_local_app_version()
        if new_version and new_version != APP_VERSION:
            self._note(tr(
                "Vodou app: UPDATED {old} → {new} "
                "(restart to apply).").format(old=APP_VERSION, new=new_version))
        else:
            self._note(tr("Vodou app: UPDATED (restart to apply)."))
        if self._git_old_head and new_head:
            self._start_git_log(self._git_old_head, new_head)
        else:
            self._start_engine()

    # step 1b: list the commits the pull brought in ("what changed")
    def _start_git_log(self, old_head: str, new_head: str) -> None:
        self.status.setText(tr("Reading what changed…"))
        self._start_proc(
            self._git_log_finished, self._git_log_error, "git",
            ["log", "--no-merges", "--pretty=format:%s",
             f"{old_head}..{new_head}"], str(_REPO_DIR))

    def _git_log_error(self, _error) -> None:
        if self._proc is None:
            return
        self._proc = None  # a missing changelog must not stop the engine step
        self._start_engine()

    def _git_log_finished(self, _exit_code: int, _status) -> None:
        self._read_output()
        out, self._proc = self._output, None
        # Raw commit subjects are external content (whatever the git history
        # actually says) and stay untranslated, same as any other backend-
        # sourced text -- only the header and "more changes" suffix below
        # are this feature's own translatable strings.
        subjects = [s.strip() for s in out.splitlines() if s.strip()]
        if subjects:
            shown = subjects[:8]
            lines = "\n".join(f"   • {s}" for s in shown)
            extra = len(subjects) - len(shown)
            if extra > 0:
                lines += "\n   • " + tr("…and {extra} more change(s)").format(extra=extra)
            self._note(tr("What changed:") + "\n" + lines)
        self._start_engine()

    # step 2: the engine -- never install into the running Qt process
    def _start_engine(self) -> None:
        self.status.setText(tr("Step 2/3: checking compatible engine updates…"))
        dialog = self._open_qt_updater()
        if dialog is None:
            self._engine_status = "unavailable"
            self._note(tr("Engine: could not open the coordinated updater."),
                      trouble=True)
        else:
            self._engine_status = dialog.outcome
            if self._engine_status == "applying":
                return  # the helper owns the update; the application is quitting
            if self._engine_status == "current":
                self._note_already_current(tr("Engine: already the current compatible version."))
            elif self._engine_status == "staged":
                self._note(tr("Engine: download verified and staged. Use Qt & WebEngine → "
                              "Restart & finish to install it after Vodou closes."))
            else:
                self._note(tr("Engine: no update applied; see Qt & WebEngine for details."))
        self._start_definitions()

    # step 3: the malicious-site definitions
    def _start_definitions(self) -> None:
        """Re-download the Safe Browsing host lists as part of the run.

        These go stale far faster than the app or the engine — phishing
        domains live hours — so a user who updates everything else and is
        still checking against week-old lists has the weakest part left
        untouched.
        """
        sb = self._safe_browsing
        if sb is None:
            self._finish()
            return
        if not sb.enabled:
            self._note(tr("Malicious-site definitions: skipped — Safe Browsing "
                         "is turned off."))
            self._finish()
            return
        self.status.setText(
            tr("Step 3/3: refreshing the malicious-site definitions…"))
        self._defs_before = sb.count()
        self._defs_done = False
        sb.updated.connect(self._on_definitions_updated)
        self._defs_timer = QTimer(self)
        self._defs_timer.setSingleShot(True)
        self._defs_timer.timeout.connect(
            lambda: self._definitions_done(False))
        self._defs_timer.start(_DEFINITIONS_TIMEOUT_MS)
        sb.refresh()

    def _on_definitions_updated(self, _count: int) -> None:
        self._definitions_done(True)

    def _definitions_done(self, refreshed: bool) -> None:
        # The signal and the timeout race; whichever lands first wins.
        if self._defs_done:
            return
        self._defs_done = True
        if self._defs_timer is not None:
            self._defs_timer.stop()
            self._defs_timer = None
        sb = self._safe_browsing
        try:
            sb.updated.disconnect(self._on_definitions_updated)
        except TypeError:
            pass
        if refreshed:
            now = sb.count()
            delta = now - self._defs_before
            if delta:
                self._defs_updated = True
                self._note(tr(
                    "Malicious-site definitions: UPDATED — "
                    "{now:,} sites known ({delta:+,}).").format(now=now, delta=delta))
            else:
                self._note_already_current(tr(
                    "Malicious-site definitions: already current — "
                    "{now:,} sites known.").format(now=now))
        else:
            # Deliberately worded without a trouble=True flag. safebrowsing.py's
            # whole design is that a bad feed keeps the existing cache rather
            # than dropping protection, so a transient feed outage must not
            # turn a clean app + engine update into "Update failed".
            self._note(tr(
                "Malicious-site definitions: not refreshed this time — the "
                "lists were unreachable. The {before:,} sites "
                "already downloaded stay in effect, and Vodou retries every "
                "12 hours.").format(before=self._defs_before))
        self._finish()

    def _finish(self) -> None:
        self.update_btn.setText(tr("Update Vodou && engine…"))
        self.status.hide()
        # Only new code needs a restart; refreshed definitions take effect at
        # once, so they must not raise the restart prompt.
        restart_needed = self._app_updated
        updated = restart_needed or self._defs_updated
        # Once anything did update, drop the "already the current version"
        # notes — they contradict the headline the user is reading.
        lines = [text for text, is_current, _trouble in self._results
                 if not (updated and is_current)]
        summary = "\n\n".join(lines)
        # Tracked as an explicit flag on each _note() call (see that method)
        # rather than scanning text for an English marker word, since the
        # text itself is translatable now.
        trouble = any(is_trouble for _, _, is_trouble in self._results)
        # Stays greyed out after a clean run; lit again only to retry.
        self.update_btn.setEnabled(trouble)

        # Only 2 parts can ever update (app, definitions), so there are only
        # 3 possible combinations once updated is True -- spelling each out
        # as its own full sentence sidesteps list-joining and verb agreement
        # ("was"/"were"), which don't translate the same way in every
        # language anyway.
        if self._app_updated and self._defs_updated:
            what_happened = tr("Vodou and the malicious-site definitions were updated")
        elif self._app_updated:
            what_happened = tr("Vodou was updated")
        else:
            what_happened = tr("The malicious-site definitions were updated")
        restart = (tr("\n\nClose and reopen Vodou to start using the new version.")
                   if restart_needed else "")

        if updated and trouble:
            icon, title = QMessageBox.Icon.Warning, tr("Update partly applied")
            text = tr(
                "Some parts updated, but not everything succeeded — "
                "{what_happened}.\n\n{summary}{restart}").format(
                    what_happened=what_happened, summary=summary, restart=restart)
        elif trouble:
            icon, title = QMessageBox.Icon.Warning, tr("Update failed")
            text = tr(
                "The update did not complete and nothing was changed.\n\n"
                "{summary}").format(summary=summary)
        elif updated:
            icon, title = (QMessageBox.Icon.Information,
                           tr("Update applied successfully"))
            text = tr(
                "Update applied successfully — {what_happened}.\n\n"
                "{summary}{restart}").format(
                    what_happened=what_happened, summary=summary, restart=restart)
        else:
            icon = QMessageBox.Icon.Information
            title = (tr("Engine update ready") if self._engine_status == "staged"
                     else tr("Update check finished"))
            text = summary
        box = QMessageBox(self)
        box.setIcon(icon)
        box.setWindowTitle(title)
        box.setText(text)
        # The summary quotes raw git/pip output (network-derived); never
        # let QMessageBox's rich-text auto-detection interpret it.
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.exec()
        # Deliberately restart_needed, not updated: the footer tag is about
        # the running code, which a definitions refresh does not change.
        self.update_finished.emit(restart_needed, trouble)
