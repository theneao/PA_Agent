"""Telegram Bot 通知设置对话框.

提供 GUI 界面填写并保存到 config/settings.json 的 telegram 段。
包含：Bot Token、Chat ID，以及启用/禁用开关，并带有一键发送测试消息功能。
"""
from __future__ import annotations

import logging

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from pa_agent.config.paths import SETTINGS_JSON_PATH
from pa_agent.config.settings import Settings, save_settings

logger = logging.getLogger(__name__)


class TelegramSettingsDialog(QDialog):
    """填写 Telegram Bot Token 和 Chat ID 的模态对话框."""

    def __init__(self, settings: Settings, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings = settings
        self.setWindowTitle("Telegram 通知设置")
        self.setMinimumWidth(520)
        self._setup_ui()
        self._load_values()

    # ── UI 搭建 ───────────────────────────────────────────────────────────────

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setSpacing(12)

        # ── 状态开关 ───────────────────────────────────────────────────────────
        self._enabled_check = QCheckBox("启用 Telegram 通知（下单信号推送到 Telegram）")
        self._enabled_check.setToolTip(
            "关闭后即使有下单决策也不发送 Telegram 消息，其余配置保留。"
        )
        root.addWidget(self._enabled_check)

        # ── 基础配置 ───────────────────────────────────────────────────────────
        help_text = QLabel(
            "1. 在 Telegram 中搜索 @BotFather，发送 /newbot 创建 Bot，获取 Token\n"
            "2. 将 Bot 添加到群组或直接给 Bot 发消息\n"
            "3. 给 Bot 发一条消息后访问下方链接获取 Chat ID：\n"
            "   https://api.telegram.org/bot&lt;你的Token&gt;/getUpdates"
        )
        help_text.setWordWrap(True)
        help_text.setStyleSheet("color: #8b949e; font-size: 11px; padding: 8px; "
                                "background: #161b22; border-radius: 4px;")
        root.addWidget(help_text)

        basic_group = QGroupBox("Bot 配置（必填）")
        basic_form = QFormLayout(basic_group)
        basic_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        token_row = QHBoxLayout()
        self._token_edit = QLineEdit()
        self._token_edit.setPlaceholderText("1234567890:ABCdefGHIjklmNOPqrstUVwxyz-123456")
        self._token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._token_edit.setToolTip(
            "在 Telegram 中 @BotFather → /newbot → 获取的 HTTP API Token"
        )
        token_row.addWidget(self._token_edit)
        self._show_token_btn = QPushButton("显示")
        self._show_token_btn.setCheckable(True)
        self._show_token_btn.setFixedWidth(52)
        self._show_token_btn.toggled.connect(self._toggle_token_visibility)
        token_row.addWidget(self._show_token_btn)
        basic_form.addRow("Bot Token:", token_row)

        self._chat_id_edit = QLineEdit()
        self._chat_id_edit.setPlaceholderText("123456789 或 -1001234567890（群组用负数）")
        self._chat_id_edit.setToolTip(
            "给 Bot 发消息后访问 getUpdates 接口查看 chat.id 字段"
        )
        basic_form.addRow("Chat ID:", self._chat_id_edit)

        root.addWidget(basic_group)

        # ── 测试按钮 ──────────────────────────────────────────────────────────
        test_row = QHBoxLayout()
        self._test_btn = QPushButton("发送测试消息")
        self._test_btn.setToolTip(
            "使用当前填写的配置向 Telegram 发送一条测试消息，验证配置是否正常。"
        )
        self._test_btn.clicked.connect(self._on_test)
        test_row.addWidget(self._test_btn)
        test_row.addStretch()
        root.addLayout(test_row)

        # ── 确认 / 取消 ────────────────────────────────────────────────────────
        btn_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        save_btn = btn_box.button(QDialogButtonBox.StandardButton.Save)
        if save_btn is not None:
            save_btn.setText("保存")
        cancel_btn = btn_box.button(QDialogButtonBox.StandardButton.Cancel)
        if cancel_btn is not None:
            cancel_btn.setText("取消")
        btn_box.accepted.connect(self._on_save)
        btn_box.rejected.connect(self.reject)
        root.addWidget(btn_box)

    # ── 加载 / 保存 ────────────────────────────────────────────────────────────

    def _load_values(self) -> None:
        cfg = self._settings.telegram
        self._enabled_check.setChecked(cfg.enabled)
        self._token_edit.setText(cfg.bot_token)
        self._chat_id_edit.setText(cfg.chat_id)

    def _apply_values_to_settings(self) -> None:
        tg = self._settings.telegram
        tg.enabled = self._enabled_check.isChecked()
        tg.bot_token = self._token_edit.text().strip()
        tg.chat_id = self._chat_id_edit.text().strip()

    def _on_save(self) -> None:
        self._apply_values_to_settings()
        tg = self._settings.telegram
        if tg.enabled and (not tg.bot_token or not tg.chat_id):
            QMessageBox.warning(
                self,
                "配置不完整",
                "已启用 Telegram 通知，但 Bot Token 或 Chat ID 为空。\n"
                "请填写完整配置或关闭启用开关。",
            )
            return
        try:
            save_settings(self._settings, SETTINGS_JSON_PATH)
            self.accept()
        except Exception as exc:
            QMessageBox.critical(
                self,
                "保存失败",
                f"写入 config/settings.json 失败：\n{exc}",
            )

    # ── 显示 / 隐藏 ────────────────────────────────────────────────────────────

    def _toggle_token_visibility(self, checked: bool) -> None:
        if checked:
            self._token_edit.setEchoMode(QLineEdit.EchoMode.Normal)
            self._show_token_btn.setText("隐藏")
        else:
            self._token_edit.setEchoMode(QLineEdit.EchoMode.Password)
            self._show_token_btn.setText("显示")

    # ── 测试发送 ──────────────────────────────────────────────────────────────

    def _on_test(self) -> None:
        """用当前表单填写的值向 Telegram 发送测试消息."""
        token = self._token_edit.text().strip()
        chat_id = self._chat_id_edit.text().strip()
        if not token or not chat_id:
            QMessageBox.warning(self, "缺少配置", "请先填写 Bot Token 和 Chat ID 再测试。")
            return

        try:
            import requests  # type: ignore[import]
        except ImportError:
            QMessageBox.critical(
                self,
                "缺少依赖",
                "未安装 requests 库，请在终端运行：\npip install requests",
            )
            return

        text = "✅ PA Agent Telegram 通知测试消息，配置正常！"
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        payload = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
        }

        try:
            resp = requests.post(url, json=payload, timeout=10)
            result = resp.json()
        except Exception as exc:
            QMessageBox.critical(self, "发送失败", f"HTTP 请求失败：\n{exc}")
            return

        if result.get("ok"):
            QMessageBox.information(
                self,
                "发送成功",
                "测试消息已成功发送到 Telegram，请查收！",
            )
        else:
            desc = result.get("description", "未知错误")
            hint = ""
            if "chat not found" in desc.lower():
                hint = "\n\n原因：Chat ID 不正确或 Bot 未添加到该聊天。"
            elif "forbidden" in desc.lower():
                hint = "\n\n原因：Bot 被阻止，请先将 Bot 添加到群组或发送一条消息。"
            elif "unauthorized" in desc.lower():
                hint = "\n\n原因：Bot Token 无效，请检查是否从 @BotFather 获取。"
            QMessageBox.warning(
                self,
                "发送失败",
                f"Telegram 返回错误：{desc}{hint}",
            )
