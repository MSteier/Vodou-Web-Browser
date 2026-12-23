"""The download progress bar and the "restart now?" summary."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
)

from i18n import tr


class UpdateDialog(QDialog):
    """Non-modal, so browsing carries on during the download. It never
    restarts anything itself: it calls `on_restart` when the user says so."""

    def __init__(self, updater, on_restart, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Vodou update"))
        self.setMinimumWidth(460)
        self.setWindowModality(Qt.WindowModality.NonModal)
        self._updater = updater
        layout = QVBoxLayout(self)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.bar = QProgressBar()
        layout.addWidget(self.bar)
        # Release notes and commit subjects are external text: plain only.
        self.summary = QPlainTextEdit()
        self.summary.setReadOnly(True)
        layout.addWidget(self.summary)
        buttons = QHBoxLayout()
        buttons.addStretch()
        self.later_btn = QPushButton()
        self.later_btn.clicked.connect(self.hide)
        buttons.addWidget(self.later_btn)
        self.restart_btn = QPushButton(tr("Restart now"))
        self.restart_btn.clicked.connect(on_restart)
        buttons.addWidget(self.restart_btn)
        layout.addLayout(buttons)
        updater.progress.connect(self._progress)
        updater.ready.connect(lambda *_: self.refresh())
        updater.failed.connect(self._failed)
        self.refresh()

    def refresh(self) -> None:
        ready = self._updater.is_ready
        self.summary.setVisible(ready)
        self.restart_btn.setVisible(ready)
        self.bar.setVisible(ready or self._updater.busy)
        self.later_btn.setText(tr("Later") if ready else tr("Hide"))
        if ready:
            self.status.setText(tr(
                "Vodou {v} is ready. Restart now to apply it? Your open tabs "
                "will be reopened.").format(v=self._updater.version))
            self.summary.setPlainText(self._updater.notes)
            self.bar.setRange(0, 100)
            self.bar.setValue(100)
            self.restart_btn.setDefault(False)
            self.later_btn.setDefault(True)   # Enter must not restart
        else:
            self._progress(self._updater.percent, self._updater.message)
        self.adjustSize()

    def _progress(self, percent: int, message: str) -> None:
        self.status.setText(message)
        if percent < 0:
            self.bar.setRange(0, 0)      # busy indicator
        else:
            self.bar.setRange(0, 100)
            self.bar.setValue(percent)

    def _failed(self, message: str) -> None:
        self.refresh()
        self.status.setText(message)
