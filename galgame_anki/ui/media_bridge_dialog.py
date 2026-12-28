"""🎬 mpv 本地动画／视频字幕连线与 AJATT 进阶沉浸窗口（相容 Flatpak io.mpv.Mpv 与系统原生 mpv）。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from galgame_anki.adapters.mpv_bridge import (
    MpvSubtitleBridge,
    detect_mpv_backend,
    install_mpv_ipc_config,
    launch_mpv_video,
)
from galgame_anki.config import AppConfig


class MediaBridgeDialog(QDialog):
    """控制 Flatpak / 原生 mpv 字幕连线、原生字幕隐藏、无字幕倍速快进（sub-transition）与句尾自动暂停。"""

    mpv_launched = Signal()
    immersion_settings_changed = Signal()

    def __init__(
        self,
        config: AppConfig,
        mpv_bridge: MpvSubtitleBridge,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("🎬 mpv 本地动画／视频字幕与进阶沉浸设置")
        self.resize(710, 500)
        self.config = config
        self.mpv_bridge = mpv_bridge
        self._mpv_sub_hidden = self.mpv_bridge.native_subtitle_visible is False
        self._backend = detect_mpv_backend()

        self._build_ui()
        self.mpv_bridge.connection_changed.connect(self._on_mpv_connection_changed)
        self.mpv_bridge.native_sub_visibility_changed.connect(self._on_native_sub_visibility_changed)
        self._refresh_connection_ui(self.mpv_bridge.is_connected)

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)

        intro = QLabel(
            "除了 Galgame 之外，GalAnki 的置顶覆盖层也能直接读取 <span style='font-weight:500;'>mpv 本地动画／英文视频（支援 Flatpak io.mpv.Mpv）</span> "
            "的日语与英语字幕（自动识别语言并开启 <span style='font-weight:500;'>EN ⇄ JA 英日联动学习</span>），并结合 "
            "<span style='font-weight:500;'>AJATT sub-transition（无字幕片段自动倍速）</span> 与 <span style='font-weight:500;'>多行合并制卡</span>！"
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        # === 区块 1：mpv 连线与设置 ===
        mpv_box = QFrame()
        mpv_box.setObjectName("CardPanel")
        ml = QVBoxLayout(mpv_box)
        ml.setSpacing(9)

        mpv_title = QLabel("1️⃣ mpv 本地动画／视频字幕连线（无损抽帧＋精准时间轴原声）")
        mpv_title.setStyleSheet("font-weight: 500; font-size: 14px; background: transparent;")
        ml.addWidget(mpv_title)

        backend = self._backend
        mpv_ok = bool(backend["installed"])
        self.mpv_status = QLabel("")
        self.mpv_status.setObjectName("MutedLabel")
        self.mpv_status.setWordWrap(True)
        ml.addWidget(self.mpv_status)

        self.hide_mpv_sub_chk = QCheckBox(
            "覆盖层打开时自动隐藏 mpv 原字幕（关闭覆盖层或退出 GalAnki 时自动恢复，不写入 mpv.conf）"
        )
        self.hide_mpv_sub_chk.setChecked(self.config.mpv_hide_native_sub_with_overlay)
        self.hide_mpv_sub_chk.toggled.connect(self._apply_immersion_opts)
        ml.addWidget(self.hide_mpv_sub_chk)

        m_btns = QHBoxLayout()
        cfg_mpv_btn = QPushButton("⚡ 一键写入 mpv.conf（相容 Flatpak）")
        cfg_mpv_btn.setObjectName("PrimaryBtn")
        cfg_mpv_btn.clicked.connect(self._setup_mpv_conf)
        m_btns.addWidget(cfg_mpv_btn)

        open_vid_btn = QPushButton("📂 用 mpv 打开日语 / 英文视频...")
        open_vid_btn.setObjectName("MineBtn")
        open_vid_btn.setEnabled(mpv_ok)
        open_vid_btn.clicked.connect(self._open_video_in_mpv)
        m_btns.addWidget(open_vid_btn)

        self.toggle_live_sub_btn = QPushButton("🙈 隐藏进行中 mpv 原字幕")
        self.toggle_live_sub_btn.setEnabled(self.mpv_bridge.is_connected)
        self.toggle_live_sub_btn.clicked.connect(self._toggle_live_mpv_sub)
        m_btns.addWidget(self.toggle_live_sub_btn)

        m_btns.addStretch()
        ml.addLayout(m_btns)
        layout.addWidget(mpv_box)

        # === 区块 2：AJATT sub-transition & 精读控制 ===
        imm_box = QFrame()
        imm_box.setObjectName("CardPanel")
        il = QVBoxLayout(imm_box)
        il.setSpacing(8)

        imm_title = QLabel("2️⃣ AJATT 主动浓缩沉浸（无字幕自动快进 · 句尾自动暂停 · 单键重播）")
        imm_title.setStyleSheet("font-weight: 500; font-size: 13.5px; background: transparent;")
        il.addWidget(imm_title)

        spd_row = QHBoxLayout()
        self.auto_speedup_chk = QCheckBox("⚡ 无字幕空白片段自动倍速略过（sub-transition，字幕出现瞬间切回 1.0x）")
        self.auto_speedup_chk.setChecked(self.config.mpv_auto_speedup)
        self.auto_speedup_chk.toggled.connect(self._apply_immersion_opts)
        spd_row.addWidget(self.auto_speedup_chk, 1)

        spd_row.addWidget(QLabel("快进倍率："))
        self.fast_speed_spin = QDoubleSpinBox()
        self.fast_speed_spin.setRange(1.2, 4.0)
        self.fast_speed_spin.setSingleStep(0.25)
        self.fast_speed_spin.setValue(self.config.mpv_fast_speed)
        self.fast_speed_spin.setSuffix("x")
        self.fast_speed_spin.valueChanged.connect(self._apply_immersion_opts)
        spd_row.addWidget(self.fast_speed_spin)
        il.addLayout(spd_row)

        self.auto_pause_chk = QCheckBox("⏸ 每句字幕结束自动暂停（精读查词模式；适合逐句吃透生词）")
        self.auto_pause_chk.setChecked(self.config.mpv_auto_pause_sub_end)
        self.auto_pause_chk.toggled.connect(self._apply_immersion_opts)
        il.addWidget(self.auto_pause_chk)

        ctrl_row = QHBoxLayout()
        self.replay_btn = QPushButton("🔁 重播当前台词")
        self.replay_btn.setEnabled(self.mpv_bridge.is_connected)
        self.replay_btn.clicked.connect(self._replay_current)
        ctrl_row.addWidget(self.replay_btn)

        self.pause_btn = QPushButton("⏯ 暂停／继续播放")
        self.pause_btn.setEnabled(self.mpv_bridge.is_connected)
        self.pause_btn.clicked.connect(self._toggle_pause)
        ctrl_row.addWidget(self.pause_btn)
        ctrl_row.addStretch()
        il.addLayout(ctrl_row)

        ml_note = QLabel(
            "💡 <span style='font-weight:500;'>多句字幕合并：</span>当动画把一句完整台词拆成两条字幕时，点主窗口「➕ 合并上句」或覆盖层「➕」（快捷键 <code>Ctrl+J</code>），"
            "就会把前后两句文字与视频原声时间轴一次合并，切出完整不断尾的 Anki 原声！"
        )
        ml_note.setObjectName("MutedLabel")
        ml_note.setWordWrap(True)
        il.addWidget(ml_note)
        layout.addWidget(imm_box)

        bottom = QHBoxLayout()
        bottom.addStretch()
        close_btn = QPushButton("关闭")
        close_btn.clicked.connect(self.accept)
        bottom.addWidget(close_btn)
        layout.addLayout(bottom)

    def _apply_immersion_opts(self) -> None:
        self.config.mpv_auto_speedup = self.auto_speedup_chk.isChecked()
        self.config.mpv_fast_speed = float(self.fast_speed_spin.value())
        self.config.mpv_auto_pause_sub_end = self.auto_pause_chk.isChecked()
        self.config.mpv_hide_native_sub_with_overlay = self.hide_mpv_sub_chk.isChecked()
        self.config.save()
        self.mpv_bridge.configure_immersion(
            auto_speedup=self.config.mpv_auto_speedup,
            fast_speed=self.config.mpv_fast_speed,
            auto_pause_sub_end=self.config.mpv_auto_pause_sub_end,
        )
        self.immersion_settings_changed.emit()

    def _replay_current(self) -> None:
        if not self.mpv_bridge.replay_current_subtitle():
            self.mpv_status.setText("⚠ 尚未收到字幕时间轴，请等下一句字幕出现后再试。")

    def _toggle_pause(self) -> None:
        self.mpv_bridge.toggle_pause()

    def _setup_mpv_conf(self) -> None:
        try:
            # 仅写入 input-ipc-server 并清理旧版残留的 sub-visibility=no，确保单独开 mpv 永远正常显示字幕
            paths = install_mpv_ipc_config(hide_native_sub=False)
            joined = "、".join(str(p) for p in paths)
            self.mpv_status.setText(f"✓ 已写入 mpv IPC 与 GPU 硬解省电设置（保留原字幕显示）：{joined}")
        except Exception as exc:
            QMessageBox.warning(self, "写入 mpv.conf 失败", str(exc))

    def _open_video_in_mpv(self) -> None:
        vid, _ = QFileDialog.getOpenFileName(
            self,
            "选择日语动画或英文视频档",
            str(Path.home()),
            "Video Files (*.mkv *.mp4 *.webm *.avi *.mov);;All Files (*)",
        )
        if not vid:
            return
        try:
            # 启动 mpv 时不写死 --sub-visibility=no，改由覆盖层打开后通过 IPC 动态隐藏并在关闭时恢复
            pid = launch_mpv_video(Path(vid), hide_native_sub=False)
            self.mpv_status.setText(f"✓ 已启动 mpv (PID {pid})，字幕出现后将自动同步进覆盖层！")
            self.mpv_launched.emit()
        except Exception as exc:
            QMessageBox.warning(self, "启动 mpv 失败", str(exc))

    def _sync_live_sub_btn_label(self) -> None:
        self.toggle_live_sub_btn.setText(
            "👁 恢复显示 mpv 原字幕" if self._mpv_sub_hidden else "🙈 隐藏进行中 mpv 原字幕"
        )

    def _on_native_sub_visibility_changed(self, visible: bool) -> None:
        self._mpv_sub_hidden = not bool(visible)
        self._sync_live_sub_btn_label()

    def _refresh_connection_ui(self, connected: bool, detail: str = "") -> None:
        mpv_ok = bool(self._backend["installed"])
        inst_txt = (
            f"已检测到 {self._backend['label']}"
            if mpv_ok
            else "尚未安装 mpv（Flatpak io.mpv.Mpv 或系统 mpv）"
        )
        conn_txt = detail or ("目前已连线至 mpv" if connected else "等待 mpv 打开视频")
        self.mpv_status.setText(f"状态：{inst_txt}　｜　{conn_txt}")
        self.toggle_live_sub_btn.setEnabled(connected)
        self.replay_btn.setEnabled(connected)
        self.pause_btn.setEnabled(connected)
        if connected and self.mpv_bridge.native_subtitle_visible is not None:
            self._mpv_sub_hidden = not self.mpv_bridge.native_subtitle_visible
        elif not connected:
            self._mpv_sub_hidden = False
        self._sync_live_sub_btn_label()

    def _on_mpv_connection_changed(self, connected: bool, msg: str) -> None:
        self._refresh_connection_ui(connected, msg)

    def _disconnect_bridge_signals(self) -> None:
        try:
            self.mpv_bridge.connection_changed.disconnect(self._on_mpv_connection_changed)
        except (RuntimeError, TypeError):
            pass
        try:
            self.mpv_bridge.native_sub_visibility_changed.disconnect(self._on_native_sub_visibility_changed)
        except (RuntimeError, TypeError):
            pass

    def done(self, result: int) -> None:  # noqa: N802
        self._disconnect_bridge_signals()
        super().done(result)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._disconnect_bridge_signals()
        super().closeEvent(event)

    def _toggle_live_mpv_sub(self) -> None:
        want_hidden = not self._mpv_sub_hidden
        ok = self.mpv_bridge.set_native_subtitle_visible(not want_hidden)
        if ok:
            self._mpv_sub_hidden = want_hidden
            self._sync_live_sub_btn_label()
            self.mpv_status.setText(
                "✓ 已隐藏 mpv 原生字幕，现在只看 GalAnki 互动覆盖层！"
                if self._mpv_sub_hidden
                else "✓ 已恢复显示 mpv 原生字幕。"
            )
