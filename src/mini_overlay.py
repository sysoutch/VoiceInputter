"""Floating mini recorder shown while the main window is minimized.

The widget never takes keyboard focus (WindowDoesNotAcceptFocus), so clicking
it leaves the window you are dictating into active and "<Active Window>"
targeting keeps working. Every option in it is a live mirror of the matching
control in the main window: changing it here changes it there and vice versa.
"""
import time

from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
                             QCheckBox, QComboBox, QFrame, QGridLayout, QApplication)
from PyQt6.QtCore import Qt, QTimer, QPoint, QSettings
from PyQt6.QtGui import QFont


class FloatingRecorder(QWidget):
    def __init__(self, main_window):
        super().__init__(None)
        self.main = main_window
        self.state = "READY"
        self.is_processing = False
        self.error_text = ""
        self.last_text = ""
        self.rec_started_at = None
        self._drag_offset = None
        self._mirrors = []  # (main_widget, mini_widget) pairs

        self.setObjectName("FloatingRecorder")
        self.setWindowTitle("VoiceInputter Mini")
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint
                            | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool
                            | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

        self.settings = QSettings("VoiceInputter", "VoiceInputter")

        self._build_ui()
        self._wire_mirrors()
        self.refresh_hotkeys()

        self.tick = QTimer(self)
        self.tick.timeout.connect(self._on_tick)
        self.tick.start(250)

        self._refresh()

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self.frame = QFrame()
        self.frame.setObjectName("MiniFrame")
        self.frame.setStyleSheet("""
            QFrame#MiniFrame { background: rgba(32, 32, 32, 240); border: 1px solid #555; border-radius: 12px; }
            QLabel { color: white; font-family: 'Segoe UI'; background: transparent; }
            QCheckBox { color: white; font-family: 'Segoe UI'; background: transparent; }
            QCheckBox::indicator { width: 12px; height: 12px; border: 1px solid #888; border-radius: 3px; background: #1e1e1e; }
            QCheckBox::indicator:hover { border-color: #bbb; }
            QCheckBox::indicator:checked { background: #2e7d32; border-color: #66bb6a; }
            QPushButton#MiniIcon { background: transparent; color: #ccc; border: none; font-size: 13px; padding: 2px 4px; }
            QPushButton#MiniIcon:hover { color: white; background: #444; border-radius: 4px; }
            QPushButton#MiniIcon:checked { color: white; background: #505050; border-radius: 4px; }
            QPushButton#MiniAction { background-color: #3c3c3c; color: white; border: 1px solid #555; padding: 3px 6px; border-radius: 4px; }
            QPushButton#MiniAction:hover { background-color: #505050; }
            QComboBox { background-color: #3c3c3c; color: white; border: 1px solid #555; border-radius: 3px; padding: 1px 4px; }
        """)
        outer.addWidget(self.frame)
        self.setFixedWidth(300)

        lay = QVBoxLayout(self.frame)
        lay.setContentsMargins(8, 6, 8, 8)
        lay.setSpacing(6)

        # --- Bar: grip | record | status | icons
        bar = QHBoxLayout()
        bar.setSpacing(6)

        self.grip = QLabel("⋮⋮")
        self.grip.setToolTip("Drag to move")
        self.grip.setStyleSheet("color: #888; font-size: 14px;")
        self.grip.setCursor(Qt.CursorShape.SizeAllCursor)
        bar.addWidget(self.grip)

        self.btn_record = QPushButton("●")
        self.btn_record.setFixedSize(44, 44)
        self.btn_record.setFont(QFont("Segoe UI", 16, QFont.Weight.Bold))
        self.btn_record.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_record.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_record.clicked.connect(self.main.manual_toggle)
        bar.addWidget(self.btn_record)

        self.btn_send = QPushButton("➤")
        self.btn_send.setFixedSize(34, 34)
        self.btn_send.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
        self.btn_send.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_send.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_send.setStyleSheet(
            "QPushButton { background-color: #1565c0; color: white; border: 2px solid #64b5f6; border-radius: 17px; }"
            " QPushButton:hover { background-color: #1976d2; }"
            " QPushButton:disabled { background-color: #444; border-color: #555; color: #888; }")
        self.btn_send.clicked.connect(self.main.manual_send)
        bar.addWidget(self.btn_send)

        text_col = QVBoxLayout()
        text_col.setSpacing(0)
        self.lbl_status = QLabel("Ready")
        self.lbl_status.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
        self.lbl_sub = QLabel("")
        self.lbl_sub.setStyleSheet("color: #aaa; font-size: 9pt;")
        self.lbl_sub.setFixedWidth(108)
        text_col.addWidget(self.lbl_status)
        text_col.addWidget(self.lbl_sub)
        bar.addLayout(text_col, 1)

        self.btn_options = self._icon_btn("⚙", "Quick options")
        self.btn_options.setCheckable(True)
        self.btn_options.toggled.connect(self._toggle_options)
        bar.addWidget(self.btn_options)

        btn_restore = self._icon_btn("⤢", "Open main window")
        btn_restore.clicked.connect(self.restore_main)
        bar.addWidget(btn_restore)

        btn_hide = self._icon_btn("✕", "Hide until next minimize")
        btn_hide.clicked.connect(self.hide)
        bar.addWidget(btn_hide)

        lay.addLayout(bar)

        # --- Options panel
        self.options = QWidget()
        opt = QVBoxLayout(self.options)
        opt.setContentsMargins(0, 2, 0, 0)
        opt.setSpacing(4)

        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet("color: #444;")
        opt.addWidget(sep)

        m = self.main
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(2)
        checks = [
            ("Auto-Process", m.auto_process_var),
            ("Auto-Send", m.auto_send_var),
            ("Auto-Stop", m.vad_auto_stop_var),
            ("Record on Voice", m.vad_trigger_var),
            ("Enter", m.auto_enter_var),
            ("Focus Target", m.focus_target_var),
            ("Prefix", m.prefix_var),
            ("Postfix", m.postfix_var),
        ]
        self.mini_checks = {}
        for i, (label, var) in enumerate(checks):
            cb = QCheckBox(label)
            cb.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            grid.addWidget(cb, i // 2, i % 2)
            self.mini_checks[label] = cb
            self._mirrors.append((var.widget, cb))
        opt.addLayout(grid)

        def combo_row(label, main_combo, refresh=None):
            row = QHBoxLayout()
            lbl = QLabel(label)
            lbl.setFixedWidth(62)
            row.addWidget(lbl)
            cb = QComboBox()
            cb.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            cb.setModel(main_combo.model())  # same items as the main window
            # Long device/window names must not widen the floater.
            cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(12)
            cb.view().setMinimumWidth(260)
            row.addWidget(cb, 1)
            if refresh:
                b = self._icon_btn("↻", "Refresh list")
                b.clicked.connect(refresh)
                row.addWidget(b)
            opt.addLayout(row)
            self._mirrors.append((main_combo, cb))
            return cb

        self.cmb_backend = combo_row("Engine:", m.cmb_backend)
        self.cmb_lang = combo_row("Language:", m.cmb_lang)
        self.cmb_mic = combo_row("Mic:", m.cmb_mic, m.manual_scan_mics)
        self.cmb_target = combo_row("Target:", m.cmb_target, m.manual_scan_windows)

        actions = QHBoxLayout()
        for text, slot, tip in (("Process All", m.manual_process, "Transcribe all recordings"),
                                ("Clear", m.clear_all_recs, "Delete all recordings")):
            b = QPushButton(text)
            b.setObjectName("MiniAction")
            b.setToolTip(tip)
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.clicked.connect(slot)
            actions.addWidget(b)
        opt.addLayout(actions)

        self.options.setVisible(False)
        lay.addWidget(self.options)

    def refresh_hotkeys(self):
        self.btn_send.setToolTip(f"Send the transcribed text ({self.main.hotkey_text('send')})")
        self._refresh()

    def _icon_btn(self, text, tip):
        b = QPushButton(text)
        b.setObjectName("MiniIcon")
        b.setToolTip(tip)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        return b

    # ------------------------------------------------------------ mirroring
    def _wire_mirrors(self):
        for main_w, mini_w in self._mirrors:
            if isinstance(main_w, QCheckBox):
                main_w.toggled.connect(lambda v, w=mini_w: self._set_quiet(w, v))
                # user click here -> main checkbox (fires its normal handlers)
                mini_w.clicked.connect(lambda v, w=main_w: w.setChecked(v))
            else:
                main_w.currentIndexChanged.connect(lambda i, w=mini_w: self._set_quiet(w, i))
                mini_w.activated.connect(lambda i, w=main_w: w.setCurrentIndex(i))
        self.sync_from_main()

    @staticmethod
    def _set_quiet(widget, value):
        widget.blockSignals(True)
        if isinstance(widget, QCheckBox):
            widget.setChecked(bool(value))
        else:
            widget.setCurrentIndex(value)
        widget.blockSignals(False)

    def sync_from_main(self):
        """Main-window lists are sometimes rebuilt with signals blocked
        (e.g. the mic list), so re-read every mirrored value."""
        for main_w, mini_w in self._mirrors:
            if isinstance(main_w, QCheckBox):
                if mini_w.isChecked() != main_w.isChecked():
                    self._set_quiet(mini_w, main_w.isChecked())
            else:
                if mini_w.view().isVisible():
                    continue  # don't fight an open dropdown
                if mini_w.currentIndex() != main_w.currentIndex():
                    self._set_quiet(mini_w, main_w.currentIndex())

    # ---------------------------------------------------------------- state
    def set_state(self, state, is_processing):
        if state == "RECORDING" and self.state != "RECORDING":
            self.rec_started_at = time.time()
        elif state != "RECORDING":
            self.rec_started_at = None
        self.state = state
        self.is_processing = is_processing
        self._refresh()

    def set_error(self, text):
        self.error_text = text or ""
        self._refresh()

    def set_last_text(self, text):
        lines = [l for l in (text or "").strip().splitlines() if l.strip()]
        self.last_text = lines[-1].strip() if lines else ""
        self._refresh()

    def _refresh(self):
        rec_style = ("QPushButton {{ background-color: {bg}; color: white; border: 2px solid {border};"
                     " border-radius: 22px; }} QPushButton:hover {{ background-color: {hover}; }}")
        if self.state == "RECORDING":
            self.btn_record.setText("■")
            self.btn_record.setToolTip(f"Stop recording ({self.main.hotkey_text('toggle')})")
            self.btn_record.setStyleSheet(rec_style.format(bg="#d32f2f", border="#ff8a80", hover="#e53935"))
            self.btn_record.setEnabled(True)
            self.lbl_status.setText("Recording " + self._elapsed())
            self.lbl_status.setStyleSheet("color: #ff5252;")
        elif self.state == "PROCESSING":
            self.btn_record.setText("…")
            self.btn_record.setEnabled(False)
            self.btn_record.setStyleSheet(rec_style.format(bg="#555", border="#666", hover="#555"))
            self.lbl_status.setText("Processing…")
            self.lbl_status.setStyleSheet("color: #448aff;")
        else:
            self.btn_record.setText("●")
            self.btn_record.setToolTip(f"Start recording ({self.main.hotkey_text('toggle')})")
            self.btn_record.setEnabled(True)
            self.btn_record.setStyleSheet(rec_style.format(bg="#2e7d32", border="#66bb6a", hover="#388e3c"))
            if self.is_processing:
                self.lbl_status.setText("Processing…")
                self.lbl_status.setStyleSheet("color: #448aff;")
            elif self.error_text:
                self.lbl_status.setText("Error")
                self.lbl_status.setStyleSheet("color: #ff8a80;")
            else:
                self.lbl_status.setText("Ready")
                self.lbl_status.setStyleSheet("color: white;")

        if self.error_text and self.state != "RECORDING":
            sub, tip = self.error_text, self.error_text
        else:
            m = self.main
            sub = self.last_text or f"● {m.hotkey_text('toggle')}  ➤ {m.hotkey_text('send')}"
            tip = self.last_text
        metrics = self.lbl_sub.fontMetrics()
        self.lbl_sub.setText(metrics.elidedText(sub, Qt.TextElideMode.ElideRight, self.lbl_sub.width()))
        self.lbl_sub.setToolTip(tip)

    def _elapsed(self):
        if not self.rec_started_at:
            return ""
        s = int(time.time() - self.rec_started_at)
        return f"{s // 60}:{s % 60:02d}"

    def _on_tick(self):
        if not self.isVisible():
            return
        if self.state == "RECORDING":
            self.lbl_status.setText("Recording " + self._elapsed())
        self.btn_send.setEnabled(bool(self.main.txt_output.toPlainText().strip()))
        self.sync_from_main()

    # ------------------------------------------------------- show / position
    def show_floating(self):
        self.sync_from_main()
        self._refresh()
        self.adjustSize()
        pos = self.settings.value("mini_overlay/pos")
        if isinstance(pos, QPoint):
            self.move(pos)
        else:
            geo = QApplication.primaryScreen().availableGeometry()
            self.move(geo.right() - self.width() - 24, geo.bottom() - self.height() - 24)
        self.show()
        self._keep_on_screen()

    def restore_main(self):
        self.hide()
        self.main.showNormal()
        self.main.raise_()
        self.main.activateWindow()

    def _toggle_options(self, on):
        self.options.setVisible(on)
        self.adjustSize()
        self._keep_on_screen()

    def _keep_on_screen(self):
        screen = QApplication.screenAt(self.frameGeometry().center()) or QApplication.primaryScreen()
        geo = screen.availableGeometry()
        x = min(max(self.x(), geo.left()), geo.right() - self.width())
        y = min(max(self.y(), geo.top()), geo.bottom() - self.height())
        if (x, y) != (self.x(), self.y()):
            self.move(x, y)

    # ------------------------------------------------------------- dragging
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event):
        if self._drag_offset is not None:
            self._drag_offset = None
            self._keep_on_screen()
            self.settings.setValue("mini_overlay/pos", self.pos())

    def mouseDoubleClickEvent(self, event):
        self.restore_main()
