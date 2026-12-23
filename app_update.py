"""Automatic updates for Vodou itself (the engine has its own updater/).

A newer version is downloaded in the background with a progress bar. Nothing is
applied until the user says to restart.

  git checkout     download = `git fetch`; apply = `git merge --ff-only` just
                   before restarting.
  packaged build   download = the Windows ZIP from the latest GitHub release,
                   checked against its SHA-256; apply = the *new* Vodou.exe,
                   started after the old one exits, swaps the program files
                   (Vodou.exe and _internal) and relaunches.

The SHA-256 check catches a damaged or swapped download. It comes from the same
GitHub release as the ZIP, so it cannot protect against a compromised GitHub
account; that needs a signature made with a key kept off GitHub.

The first half of this module is Qt-free so it can be tested on its own.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from PyQt6.QtCore import QObject, QProcess, QUrl, pyqtSignal
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from i18n import tr

RELEASE_API = ("https://api.github.com/repos/MSteier/Vodou-Web-Browser/"
               "releases/latest")
_DOWNLOAD_PREFIX = ("https://github.com/MSteier/Vodou-Web-Browser/"
                    "releases/download/")
_REPO_DIR = Path(__file__).resolve().parent
STATE_DIR = Path.home() / ".vodou" / "app_update"
SUMMARY_FILE = STATE_DIR / "summary.json"
_PARTS = ("_internal", "Vodou.exe")   # all an update is allowed to replace
_MAX_ZIP = 2 * 1024 ** 3


class UpdateError(Exception):
    pass


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


@dataclass
class Release:
    version: str
    notes: str
    zip_url: str
    zip_name: str
    size: int
    digest: str          # sha256 hex from the API, '' if GitHub gave none
    sums_url: str


def parse_release(text: str) -> Release:
    try:
        data = json.loads(text)
        version = str(data["tag_name"]).lstrip("v")
        assets = {a["name"]: a for a in data["assets"]}
        name = f"Vodou-v{version}-windows-x64.zip"
        asset, sums = assets[name], assets["SHA256SUMS.txt"]
        for item in (asset, sums):
            if not item["browser_download_url"].startswith(_DOWNLOAD_PREFIX):
                raise UpdateError("The release points somewhere unexpected.")
        digest = str(asset.get("digest") or "")
        return Release(
            version=version, notes=str(data.get("body") or "").strip(),
            zip_url=asset["browser_download_url"], zip_name=name,
            size=int(asset.get("size") or 0),
            digest=digest[7:].lower() if digest.startswith("sha256:") else "",
            sums_url=sums["browser_download_url"])
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise UpdateError("The latest release is missing its Windows download "
                          "or checksum.") from exc


def expected_sha256(sums_text: str, name: str) -> str:
    for line in sums_text.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == name:
            return parts[0].lower()
    raise UpdateError("SHA256SUMS.txt has no entry for this download.")


def verify(path: Path, release: Release, sums_text: str) -> None:
    hasher = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            hasher.update(chunk)
    actual = hasher.hexdigest()
    wanted = {expected_sha256(sums_text, release.zip_name)}
    if release.digest:
        wanted.add(release.digest)
    if wanted != {actual}:
        raise UpdateError("The download failed its integrity check and was "
                          "discarded.")


def extract(zip_path: Path, dest: Path) -> Path:
    """Unpack the release into `dest`; return the new Vodou folder. Every
    member must sit under Vodou/ -- anything that could escape is refused."""
    shutil.rmtree(dest, ignore_errors=True)
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            # The release ZIPs use backslashes as separators.
            name = info.filename.replace("\\", "/")
            parts = PurePosixPath(name).parts
            if (name.startswith("/") or not parts or parts[0] != "Vodou"
                    or ".." in parts or any(":" in p for p in parts)):
                raise UpdateError("The download contains an unsafe file path.")
            target = dest.joinpath(*parts)
            if name.endswith("/"):
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
    new = dest / "Vodou"
    if not (new / "Vodou.exe").is_file() or not (new / "_internal").is_dir():
        raise UpdateError("The download is not a complete Vodou build.")
    return new


def _retry(action, seconds: float = 30.0):
    """Windows keeps files locked briefly after a process (or a
    QtWebEngineProcess child, or a virus scanner) lets go of them."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            return action()
        except PermissionError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.5)


def swap_in(new: Path, install: Path, *, retry_seconds: float = 30.0) -> None:
    """Replace the program files in `install` with those in `new`, putting the
    old ones back if anything fails. Other files in the folder are untouched."""
    moved: list[tuple[Path, Path]] = []
    try:
        for part in _PARTS:
            current, old = install / part, install / (part + ".old")
            if old.is_dir():
                shutil.rmtree(old)
            elif old.exists():
                old.unlink()
            _retry(lambda: current.rename(old), retry_seconds)
            moved.append((current, old))
        for part in _PARTS:
            src = new / part
            if src.is_dir():
                shutil.copytree(src, install / part)
            else:
                shutil.copy2(src, install / part)
    except OSError:
        for current, old in reversed(moved):
            if current.is_dir():
                shutil.rmtree(current, ignore_errors=True)
            elif current.exists():
                current.unlink()
            old.rename(current)
        raise


def run_apply_helper(argv: list[str]) -> int:
    """`Vodou.exe --apply-update <install dir> <old pid>`, run from the freshly
    downloaded copy after the old Vodou has quit."""
    from updater.apply import _wait_for_parent

    install, pid = Path(argv[0]), int(argv[1])
    new = Path(sys.executable).resolve().parent
    _wait_for_parent(pid)
    code = 0
    try:
        swap_in(new, install)
    except OSError as exc:
        code = 1
        SUMMARY_FILE.unlink(missing_ok=True)
        try:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            (STATE_DIR / "error.txt").write_text(str(exc), encoding="utf-8")
        except OSError:
            pass
    exe = install / "Vodou.exe"
    subprocess.Popen([str(exe)], cwd=str(install), close_fds=True,
                     creationflags=(0x00000008 | 0x00000200)
                     if os.name == "nt" else 0)
    return code


def take_error() -> str:
    """The message from a failed swap, once."""
    path = STATE_DIR / "error.txt"
    try:
        text = path.read_text(encoding="utf-8")
        path.unlink()
        return text
    except OSError:
        return ""


def cleanup(install: Path | None = None) -> None:
    """Remove what a finished update left behind. Best-effort."""
    if install is None:
        if not is_frozen():
            return
        install = Path(sys.executable).resolve().parent
    for part in _PARTS:
        old = install / (part + ".old")
        if old.is_dir():
            shutil.rmtree(old, ignore_errors=True)
        else:
            try:
                old.unlink(missing_ok=True)
            except OSError:
                pass
    shutil.rmtree(STATE_DIR / "download", ignore_errors=True)


def save_summary(version: str, notes: str) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        SUMMARY_FILE.write_text(
            json.dumps({"version": version, "notes": notes}), encoding="utf-8")
    except OSError:
        pass


def take_summary(version: str) -> str:
    """The notes saved for `version` before the restart, once."""
    try:
        data = json.loads(SUMMARY_FILE.read_text(encoding="utf-8"))
        if data.get("version") != version:
            return ""
        SUMMARY_FILE.unlink()
        return str(data.get("notes", ""))
    except (OSError, ValueError, AttributeError):
        return ""


class AutoUpdater(QObject):
    """Downloads a newer Vodou. `progress` percent is -1 when unknown."""

    progress = pyqtSignal(int, str)
    ready = pyqtSignal(str, str)      # version, summary
    failed = pyqtSignal(str)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.busy = False
        self.is_ready = False
        self.version = ""
        self.notes = ""
        self.percent = -1
        self.message = ""
        self._nam = QNetworkAccessManager(self)
        self._proc: QProcess | None = None
        self._release: Release | None = None
        self._new_dir: Path | None = None
        self._file = None

    def start(self, version: str) -> None:
        if self.busy or (self.is_ready and self.version == version):
            return
        self.busy, self.is_ready, self.version = True, False, version
        self._report(-1, tr("Preparing download…"))
        if is_frozen():
            install = Path(sys.executable).resolve().parent
            if not os.access(install, os.W_OK):
                self._fail(tr("Vodou's folder is read-only, so it can't update "
                              "itself there."))
                return
            self._get(RELEASE_API, self._got_release)
        elif (_REPO_DIR / ".git").exists():
            self._git(["fetch", "--progress"], self._fetched)
        else:
            self._fail(tr("This copy can't update itself. Download the new "
                          "version from GitHub."))

    def _report(self, percent: int, message: str) -> None:
        self.percent, self.message = percent, message
        self.progress.emit(percent, message)

    def _fail(self, message: str) -> None:
        self.busy = False
        if self._file is not None:
            self._file.close()
            self._file = None
        self.message = message
        self.failed.emit(message)

    def _done(self, notes: str) -> None:
        self.busy, self.is_ready, self.notes = False, True, notes
        self._report(100, tr("Download complete."))
        self.ready.emit(self.version, notes)

    # -- packaged build ----------------------------------------------------

    def _request(self, url: str) -> QNetworkReply:
        request = QNetworkRequest(QUrl(url))
        request.setTransferTimeout(60_000)
        return self._nam.get(request)

    def _get(self, url: str, then) -> None:
        reply = self._request(url)

        def finished() -> None:
            reply.deleteLater()
            if reply.error() != QNetworkReply.NetworkError.NoError:
                self._fail(tr("Download failed. Check your connection."))
                return
            try:
                then(bytes(reply.readAll()).decode("utf-8", "replace"))
            except (UpdateError, OSError, zipfile.BadZipFile) as exc:
                self._fail(str(exc))

        reply.finished.connect(finished)

    def _got_release(self, text: str) -> None:
        release = parse_release(text)
        if release.size > _MAX_ZIP:
            raise UpdateError("The download is unexpectedly large.")
        self._release, self.version = release, release.version
        folder = STATE_DIR / "download"
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        path = folder / release.zip_name
        self._file = open(path, "wb")
        reply = self._request(release.zip_url)

        def chunk() -> None:
            if self._file is not None:
                self._file.write(bytes(reply.readAll()))

        def advanced(got: int, total: int) -> None:
            total = total if total > 0 else release.size
            percent = min(99, got * 100 // total) if total > 0 else -1
            self._report(percent, tr("Downloading Vodou {v} — {mb} MB").format(
                v=release.version, mb=got // (1 << 20)))

        def finished() -> None:
            reply.deleteLater()
            if reply.error() != QNetworkReply.NetworkError.NoError:
                self._fail(tr("Download failed. Check your connection."))
                return
            try:
                chunk()
                self._file.close()
                self._file = None
                self._get(release.sums_url, lambda t: self._unpack(path, t))
            except OSError as exc:
                self._fail(str(exc))

        reply.readyRead.connect(chunk)
        reply.downloadProgress.connect(advanced)
        reply.finished.connect(finished)

    def _unpack(self, path: Path, sums: str) -> None:
        self._report(-1, tr("Verifying and unpacking…"))
        verify(path, self._release, sums)
        self._new_dir = extract(path, path.parent / "new")
        path.unlink(missing_ok=True)
        self._done(self._release.notes)

    # -- git checkout ------------------------------------------------------

    def _git(self, args: list[str], then) -> None:
        self._proc = proc = QProcess(self)
        proc.setWorkingDirectory(str(_REPO_DIR))
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        output: list[str] = []

        def read() -> None:
            text = bytes(proc.readAllStandardOutput()).decode("utf-8", "replace")
            output.append(text)
            percents = [p for p in text.replace("\r", "\n").split("\n")
                        if "Receiving objects:" in p and "%" in p]
            if percents:
                number = percents[-1].split(":")[1].split("%")[0].strip()
                if number.isdigit():
                    self._report(int(number), tr("Downloading update…"))

        def finished(code: int, _status) -> None:
            read()
            if code != 0:
                lines = "".join(output).strip().splitlines()
                self._fail(lines[-1] if lines else tr("git failed"))
                return
            then("".join(output))

        def errored(error) -> None:
            if error == QProcess.ProcessError.FailedToStart:
                self._fail(tr("Could not run git."))

        proc.readyReadStandardOutput.connect(read)
        proc.finished.connect(finished)
        proc.errorOccurred.connect(errored)
        proc.start("git", args)

    def _fetched(self, _out: str) -> None:
        self._git(["log", "--no-merges", "--pretty=format:• %s",
                   "HEAD..@{u}"], self._logged)

    def _logged(self, out: str) -> None:
        if not out.strip():
            self._fail(tr("There is nothing new on this branch yet."))
            return
        self._done(out.strip())

    # -- apply -------------------------------------------------------------

    def apply(self) -> tuple[str, list[str], str] | None:
        """Call once the user agrees to restart. Returns the command to start
        after Vodou exits (packaged build), or None when a plain restart does
        it (git checkout). Raises UpdateError, changing nothing."""
        if not self.is_ready:
            raise UpdateError("No update is ready.")
        if is_frozen():
            exe = self._new_dir / "Vodou.exe"
            if not exe.is_file():
                self.is_ready = False
                raise UpdateError("The downloaded update is gone.")
            save_summary(self.version, self.notes)
            install = Path(sys.executable).resolve().parent
            return (str(exe), ["--apply-update", str(install), str(os.getpid())],
                    str(self._new_dir))
        try:
            done = subprocess.run(
                ["git", "merge", "--ff-only", "@{u}"], cwd=str(_REPO_DIR),
                capture_output=True, text=True, timeout=60,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError) as exc:
            raise UpdateError(str(exc)) from exc
        if done.returncode != 0:
            raise UpdateError((done.stderr or done.stdout).strip())
        from about import _read_local_app_version
        save_summary(_read_local_app_version() or self.version, self.notes)
        return None
