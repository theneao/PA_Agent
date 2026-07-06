"""Telegram Bot 通知模块.

在下单决策触发时，通过 Bot API 向指定聊天发送消息，内容包含：
  - 品种 / 周期 / 方向 / 下单类型 / 入场价 / 止损 / TP1 / TP2
  - 交易置信度 / 预估胜率
  - 决策理由 (decision.reasoning)
  - 下一个市场周期预期及理由 (next_cycle_prediction)

使用方式
--------
1. 在 Telegram 中搜索 @BotFather，发送 /newbot 创建 Bot，获取 Bot Token。
2. 将 Bot 添加到你想要接收通知的群组或频道，或直接给 Bot 发消息。
3. 获取 Chat ID（可给 Bot 发一条消息后访问
   ``https://api.telegram.org/bot<你的Token>/getUpdates`` 查看）。
4. 在程序菜单「Telegram 通知设置」中配置 Bot Token 和 Chat ID。

Telegram Bot API 文档：https://core.telegram.org/bots/api
"""
from __future__ import annotations

import logging
from html import escape
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from pa_agent.config.settings import Settings

logger = logging.getLogger(__name__)

_TG_API_BASE = "https://api.telegram.org/bot"
_REQUEST_TIMEOUT_S = 15


def _telegram_config_dict(settings: "Settings | None" = None) -> dict[str, Any]:
    """Load Telegram settings from settings.json (or an in-memory Settings object)."""
    if settings is not None:
        return settings.telegram.model_dump()
    from pa_agent.config.paths import SETTINGS_JSON_PATH
    from pa_agent.config.settings import load_settings

    return load_settings(SETTINGS_JSON_PATH).telegram.model_dump()


def telegram_is_active(settings: "Settings | None" = None) -> bool:
    """True only when Telegram is enabled and both token and chat_id are configured."""
    cfg = _telegram_config_dict(settings)
    if not cfg.get("enabled", False):
        return False
    token = (cfg.get("bot_token") or "").strip()
    chat_id = (cfg.get("chat_id") or "").strip()
    if not token or not chat_id:
        return False
    return True


def send_telegram_raw(
    text: str,
    *,
    parse_mode: str = "HTML",
    settings: "Settings | None" = None,
) -> bool:
    """Send a raw text message to the configured Telegram chat.

    Args:
        text: The message text (HTML formatting allowed).
        parse_mode: ``"HTML"`` or ``"MarkdownV2"``.
        settings: Optional in-memory Settings; reads from file if omitted.

    Returns:
        True if the message was sent successfully.
    """
    cfg = _telegram_config_dict(settings)
    token = (cfg.get("bot_token") or "").strip()
    chat_id = (cfg.get("chat_id") or "").strip()

    if not token or not chat_id:
        logger.debug("Telegram 未配置 bot_token 或 chat_id，跳过推送")
        return False

    try:
        import requests  # type: ignore[import]
    except ImportError:
        logger.warning("Telegram：requests 库未安装，请运行 pip install requests")
        return False

    url = f"{_TG_API_BASE}{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": parse_mode,
        "disable_web_page_preview": True,
    }

    try:
        resp = requests.post(url, json=payload, timeout=_REQUEST_TIMEOUT_S)
        result = resp.json()
        if result.get("ok"):
            logger.info("Telegram 消息发送成功")
            return True
        else:
            logger.warning(
                "Telegram API 返回错误: %s",
                result.get("description", "未知错误"),
            )
            return False
    except Exception as exc:
        logger.warning("Telegram HTTP 请求失败: %s", exc)
        return False


# ── 辅助格式化 ────────────────────────────────────────────────────────────────


def _fmt(value: Any, default: str = "—") -> str:
    if value is None or value == "":
        return default
    return str(value)


def _truncate(text: str, max_len: int = 500) -> str:
    if len(text) <= max_len:
        return text
    return text[:max_len] + "…"


def _direction_emoji(order_dir: str) -> str:
    d = order_dir.lower()
    if any(k in d for k in ("bull", "多", "long", "buy")):
        return "🟢 做多"
    if any(k in d for k in ("bear", "空", "short", "sell")):
        return "🔴 做空"
    return f"📊 {order_dir}"


def _build_message(
    decision_inner: dict,
    stage2_full: dict,
    symbol: str,
    timeframe: str,
) -> str:
    """Build an HTML-formatted Telegram message."""
    dec = decision_inner or {}
    ncp: dict = stage2_full.get("next_cycle_prediction") or {}

    order_type = _fmt(dec.get("order_type"))
    order_dir = _fmt(dec.get("order_direction"))
    entry = _fmt(dec.get("entry_price"))
    stop = _fmt(dec.get("stop_loss_price"))
    tp = _fmt(dec.get("take_profit_price"))
    tp2 = _fmt(dec.get("take_profit_price_2"))
    reasoning = _truncate((dec.get("reasoning") or "").strip(), 600)
    trade_conf = _fmt(dec.get("trade_confidence"))
    win_rate = _fmt(dec.get("estimated_win_rate"))
    watch_points: list = dec.get("watch_points") or []

    dir_emoji = _direction_emoji(order_dir)

    # 下一个市场周期
    probs: dict = ncp.get("probabilities") or {}
    ncp_reasoning = _truncate((ncp.get("reasoning") or "").strip(), 400)
    if probs:
        best_key = max(probs, key=lambda k: probs[k])
        next_cycle_str = f"{escape(str(best_key))}（概率 {probs[best_key]}）"
    elif ncp.get("cycle"):
        next_cycle_str = escape(_fmt(ncp.get("cycle")))
    else:
        next_cycle_str = "—"

    lines: list[str] = [
        f"<b>🚨 PA Agent 下单信号 — {escape(symbol)} {escape(timeframe)}</b>",
        "",
        f"<b>下单类型</b>：{escape(order_type)}　<b>方向</b>：{dir_emoji}",
        f"<b>入场价</b>：{escape(entry)}　<b>止损</b>：{escape(stop)}",
        f"<b>TP1</b>：{escape(tp)}　<b>TP2</b>：{escape(tp2)}",
        f"<b>置信度</b>：{escape(trade_conf)}　<b>预估胜率</b>：{escape(win_rate)}",
    ]

    if reasoning:
        lines.extend([
            "",
            "<b>📝 决策理由</b>",
            reasoning.replace("\n", "<br>"),
        ])

    lines.extend([
        "",
        f"<b>🔮 下一个市场周期预期</b>：{next_cycle_str}",
    ])
    if ncp_reasoning:
        lines.append(ncp_reasoning.replace("\n", "<br>"))

    if watch_points:
        wp_lines = "\n".join(f"• {escape(_fmt(w))}" for w in watch_points[:5])
        lines.extend(["", f"<b>👁 关注点</b>", wp_lines])

    return "\n".join(lines)


# ── 主入口 ────────────────────────────────────────────────────────────────────


def send_order_signal(
    *,
    decision_inner: dict,
    stage2_full: dict,
    symbol: str,
    timeframe: str,
    settings: "Settings | None" = None,
) -> bool:
    """下单决策触发时向 Telegram 发送通知消息.

    Parameters
    ----------
    decision_inner:
        stage2_decision["decision"] 内层字典。
    stage2_full:
        完整的 stage2_decision 字典（含 next_cycle_prediction）。
    symbol:
        交易品种，如 "XAUUSDm"。
    timeframe:
        K 线周期，如 "15m"。
    settings:
        可选的内存 Settings；未传时从 config/settings.json 读取。

    Returns
    -------
    bool
        发送成功返回 True，失败或未启用返回 False。
    """
    if not telegram_is_active(settings):
        logger.debug("Telegram 通知未启用或未配置，跳过")
        return False

    text = _build_message(
        decision_inner=decision_inner,
        stage2_full=stage2_full,
        symbol=symbol,
        timeframe=timeframe,
    )

    return send_telegram_raw(text, settings=settings)
