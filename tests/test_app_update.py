"""Automatic app updates: parsing, verification, unpacking, the file swap and
the greyed-out button. Offline."""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_home = tempfile.mkdtemp()
os.environ["HOME"] = os.environ["USERPROFILE"] = _home
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PyQt6.QtWidgets import QApplication

import about
import app_update as au
import celebrate
from update_ui import UpdateDialog

app = QApplication.instance() or QApplication([])
tmp = Path(tempfile.mkdtemp())


def raises(fn):
    try:
        fn()
    except (au.UpdateError, OSError):
        return True
    return False


def release_json(url_prefix=au._DOWNLOAD_PREFIX):
    return json.dumps({"tag_name": "v9.0.0", "body": "Notes", "assets": [
        {"name": n, "browser_download_url": url_prefix + "v9.0.0/" + n, "size": 1}
        for n in ("Vodou-v9.0.0-windows-x64.zip", "SHA256SUMS.txt")]})


rel = au.parse_release(release_json())
assert rel.version == "9.0.0" and rel.notes == "Notes"
assert raises(lambda: au.parse_release(release_json("https://evil.example/")))
assert raises(lambda: au.parse_release("{}"))


def make_zip(names):
    path = tmp / "r.zip"
    with zipfile.ZipFile(path, "w") as z:
        for n in names:
            z.writestr(n, "new")
    return path


z = make_zip(["Vodou\\Vodou.exe", "Vodou\\_internal\\a.dll"])
good = hashlib.sha256(z.read_bytes()).hexdigest()
au.verify(z, rel, f"{good}  {rel.zip_name}\n")
assert raises(lambda: au.verify(z, rel, f"{'0'*64}  {rel.zip_name}\n"))
new = au.extract(z, tmp / "x")
assert (new / "_internal" / "a.dll").read_text() == "new"
for bad in ("Vodou\\..\\..\\evil", "/etc/evil", "Other/evil", "Vodou/C:/evil"):
    assert raises(lambda: au.extract(make_zip([bad]), tmp / "y")), bad


def install_dir():
    d = tmp / "install"
    shutil.rmtree(d, ignore_errors=True)
    (d / "_internal").mkdir(parents=True)
    (d / "_internal" / "a.dll").write_text("old")
    (d / "Vodou.exe").write_text("old")
    (d / "mine.txt").write_text("keep")
    return d


d = install_dir()
au.swap_in(new, d)
assert (d / "Vodou.exe").read_text() == "new"
assert (d / "mine.txt").read_text() == "keep"
au.cleanup(d)
assert not (d / "Vodou.exe.old").exists() and not (d / "_internal.old").exists()

d = install_dir()                       # a half-finished copy rolls back
broken = tmp / "broken"
(broken / "_internal").mkdir(parents=True)
assert raises(lambda: au.swap_in(broken, d))
assert (d / "Vodou.exe").read_text() == "old"
assert (d / "_internal" / "a.dll").read_text() == "old"

au.save_summary("9.0.0", "<script>x</script> __VERSION__")
assert au.take_summary("8.0.0") == ""
notes = au.take_summary("9.0.0")
assert notes and au.take_summary("9.0.0") == ""
page = celebrate.html("9.0.0", notes)
assert "&lt;script&gt;x" in page and "&gt; __VERSION__" in page
assert "What changed" not in celebrate.html("9.0.0")

about.UpdateChecker.start = lambda self: None     # no network
dlg = about.AboutDialog()
assert not dlg.update_btn.isEnabled()
dlg._set_available(None, None)
assert not dlg.update_btn.isEnabled()
dlg._checker.failed = True
dlg._set_available(None, None)
assert not dlg.update_btn.isEnabled() and "Couldn't" in dlg.status.text()
dlg._set_available("9.0.0", None)
assert dlg.update_btn.isEnabled() and not dlg.qt_update_btn.isEnabled()
dlg._set_available(None, "9.9.9")
assert dlg.qt_update_btn.isEnabled()
from updater import UpdateManager
for phase, want in (("done", False), ("rolled_back", False),
                    ("staged", True), ("installing", True)):
    UpdateManager()._write_status(phase)
    assert about._engine_pending() is want, phase
UpdateManager().discard()
about._engine_pending = lambda: True      # a staged update can be finished
dlg._set_available(None, None)
assert dlg.qt_update_btn.isEnabled()

updater = au.AutoUpdater()
asked = []
window = UpdateDialog(updater, lambda: asked.append(1))
assert window.restart_btn.isHidden()
updater._report(40, "Downloading")
assert window.bar.value() == 40
updater.version = "9.0.0"
updater._done("Notes")
assert not window.restart_btn.isHidden() and window.later_btn.isDefault()
assert not asked                          # nothing restarts unasked
print("ok")
