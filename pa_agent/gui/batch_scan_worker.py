"""Background worker for batch scanning A-share stocks from a board/sector."""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Any, Callable

from PyQt6.QtCore import QThread, pyqtSignal

from pa_agent.data.base import KlineBar
from pa_agent.util.threading import CancelToken

logger = logging.getLogger(__name__)


@dataclass
class BatchScanStockResult:
    """Result for a single stock in the batch scan."""

    code: str
    name: str
    error: str | None = None
    stage1_direction: str | None = None
    stage1_confidence: int | None = None
    stage1_cycle: str | None = None
    stage1_gate: str | None = None
    stage1_patterns: list[str] | None = None
    stage2_order_type: str | None = None
    stage2_order_direction: str | None = None
    stage2_trade_confidence: int | None = None
    stage2_diagnosis_confidence: int | None = None
    stage2_terminal: str | None = None
    stage2_reasoning: str | None = None
    stage2_entry_price: float | None = None
    stage2_tp: float | None = None
    stage2_sl: float | None = None
    stage2_estimated_win_rate: int | None = None
    # 未来走势预期（来自 stage2_decision.next_bar/cycle_prediction）
    next_bar_direction: str | None = None
    next_bar_unpredictable: bool | None = None
    next_bar_probabilities: dict | None = None
    next_bar_reasoning: str | None = None
    next_cycle_cycle: str | None = None
    next_cycle_direction: str | None = None
    next_cycle_unpredictable: bool | None = None
    next_cycle_probabilities: dict | None = None
    next_cycle_reasoning: str | None = None
    # K 线数据（用于点击查看图表）
    kline_bars: list | None = None
    # 完整记录
    record: Any = None  # full AnalysisRecord for debug


class BatchScanWorker(QThread):
    """Background thread for batch scanning stocks.

    Fetches stock list from a board/sector, then for each stock fetches daily
    K-line data and runs the two-stage AI analysis.  Results are emitted per
    stock and as a final summary.

    Supports parallel processing via a thread pool (controlled by ``max_workers``).
    When ``max_workers > 1``, each stock is processed in its own thread with its
    own orchestrator instance.  DataSource access is serialised via a class-level
    lock to ensure thread safety.
    """

    # Class-level lock for DataSource access (shared across instances)
    _ds_lock = threading.Lock()

    # Overall progress
    progress_changed = pyqtSignal(int, int)   # (current, total)
    status_message = pyqtSignal(str)
    # Per-stock result
    stock_done = pyqtSignal(object)           # BatchScanStockResult
    # Finished
    finished = pyqtSignal()                   # all stocks done / aborted
    # Live-stream events (for optional real-time panel)
    streaming_token = pyqtSignal(str, str, str)  # (symbol, stage, chunk)

    def __init__(
        self,
        stocks: list[dict[str, Any]],
        *,
        bar_count: int = 100,
        timeframe: str = "1d",
        orchestrator_factory: Callable[[], Any] | None = None,
        cancel_token: CancelToken | None = None,
        market_type: str = "ashare",
        data_source: Any = None,
        max_workers: int = 5,
        parent: Any = None,
    ) -> None:
        super().__init__(parent)
        self._stocks = list(stocks)  # list of {code, name, ...}
        self._bar_count = bar_count
        self._timeframe = timeframe
        self._orchestrator_factory = orchestrator_factory
        self._cancel_token = cancel_token or CancelToken()
        self._market_type = market_type  # "ashare", "crypto", "us", "cn_futures"
        self._data_source = data_source  # configured DataSource from ctx
        self._max_workers = max_workers  # 0 = serial, >0 = parallel
        self._results: list[BatchScanStockResult] = []

    @property
    def results(self) -> list[BatchScanStockResult]:
        return list(self._results)

    def cancel(self) -> None:
        """Request cancellation (checked before each stock and each Stage)."""
        self._cancel_token.set()

    def run(self) -> None:
        """Entry point — dispatches to serial or parallel processing."""
        total = len(self._stocks)
        self._results = []

        if total == 0:
            self.finished.emit()
            return

        n_workers = max(0, self._max_workers)
        # Clamp to at most the number of stocks
        n_workers = min(n_workers, total) if n_workers > 0 else 0

        if n_workers <= 1:
            self._run_serial(total)
        else:
            self._run_parallel(total, n_workers)

    def _run_serial(self, total: int) -> None:
        """Serial (legacy) processing — one stock at a time.

        Used when ``max_workers`` is 0 or 1 (or pools are unavailable).
        """
        # Build orchestrator once (reused across all stocks)
        orchestrator = (
            self._orchestrator_factory()
            if self._orchestrator_factory
            else None
        )
        if orchestrator is None:
            logger.error("BatchScanWorker: orchestrator_factory returned None")
            self.status_message.emit("AI 编排器未就绪")
            self.finished.emit()
            return

        for idx, stock_info in enumerate(self._stocks):
            if self._cancel_token.is_set():
                break

            code = stock_info.get("code", "")
            name = stock_info.get("name", code)
            self.progress_changed.emit(idx + 1, total)
            self.status_message.emit(f"[{idx + 1}/{total}] {name} ({code}) — 分析中…")

            result = self._analyze_one(
                code, name, orchestrator,
            )
            self._results.append(result)
            self.stock_done.emit(result)

            # Brief pause between stocks to avoid API rate limits
            if idx + 1 < total and not self._cancel_token.is_set():
                time.sleep(1.5)

        self.status_message.emit(
            f"批量扫描完成: {len(self._results)} 只股票"
        )
        self.finished.emit()

    def _run_parallel(self, total: int, max_workers: int) -> None:
        """Parallel processing via thread pool.

        Each stock gets its own orchestrator instance and runs independently.
        Results are collected as they complete via ``as_completed``.
        """
        def _process_one(stock_info: dict) -> BatchScanStockResult:
            """Process a single stock — runs in a worker thread."""
            code = stock_info.get("code", "")
            name = stock_info.get("name", code)

            # Each thread needs its own orchestrator instance (shared deps
            # like the LLM client are expected to be thread-safe).
            orchestrator = (
                self._orchestrator_factory()
                if self._orchestrator_factory
                else None
            )
            if orchestrator is None:
                return BatchScanStockResult(
                    code=code, name=name,
                    error="AI 编排器未就绪",
                )

            return self._analyze_one(code, name, orchestrator)

        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_stock = {
                executor.submit(_process_one, s): s
                for s in self._stocks
            }

            completed = 0
            for future in as_completed(future_to_stock):
                if self._cancel_token.is_set():
                    # Cancel remaining pending futures
                    for f in future_to_stock:
                        f.cancel()
                    break

                try:
                    result = future.result(timeout=300)
                except Exception as exc:  # noqa: BLE001
                    logger.error("Parallel worker failed: %s", exc)
                    stock = future_to_stock[future]
                    result = BatchScanStockResult(
                        code=stock.get("code", ""),
                        name=stock.get("name", ""),
                        error=f"线程异常: {exc}"[:200],
                    )

                self._results.append(result)
                self.stock_done.emit(result)

                completed += 1
                self.progress_changed.emit(completed, total)
                self.status_message.emit(
                    f"[{completed}/{total}] {result.name} ({result.code}) — 完成"
                )

        self.status_message.emit(
            f"批量扫描完成: {len(self._results)} 只股票 (并行 {max_workers} 线程)"
        )
        self.finished.emit()

    # ── Single-stock analysis ────────────────────────────────────────────────

    def _analyze_one(
        self,
        code: str,
        name: str,
        orchestrator: Any,
    ) -> BatchScanStockResult:
        """Analyse a single stock and return the result."""
        # Fetch kline bars first (will also use for chart viewing later)
        kline_bars = self._fetch_kline_bars(code)
        if kline_bars is None:
            return BatchScanStockResult(
                code=code, name=name,
                error=f"获取 {self._timeframe} K 线数据失败",
            )

        try:
            from pa_agent.data.snapshot import build_display_frame

            now_ms = int(time.time() * 1000)
            frame = build_display_frame(
                kline_bars,
                self._bar_count,
                code,
                self._timeframe,
                now_ms=now_ms,
            )
            if frame is None:
                return BatchScanStockResult(
                    code=code, name=name,
                    error=f"构建 K 线帧失败",
                    kline_bars=kline_bars,
                )

            # Create internal cancel token per stock so we can still cancel
            # mid-analysis but also isolate per-stock failures.
            from pa_agent.util.threading import CancelToken as _CT

            stock_ct = _CT()
            parent_ct = self._cancel_token

            # Proxy cancel check: if the parent is cancelled, cancel the child.
            def _check_parent() -> None:
                if parent_ct.is_set():
                    stock_ct.set()

            # ── Run orchestrator submit ─────────────────────────────────────
            record = orchestrator.submit(
                frame,
                stock_ct,
                on_event=lambda ev: _check_parent(),
            )
            # If cancelled mid-way, return partial / error result
            if parent_ct.is_set():
                return BatchScanStockResult(
                    code=code, name=name,
                    error="已取消",
                    kline_bars=kline_bars,
                )
            if record is None or getattr(record, "exception", None):
                exc_info = getattr(record, "exception", None) if record else {}
                exc_msg = (exc_info or {}).get("message", "未知错误") if isinstance(exc_info, dict) else str(exc_info or "未知错误")
                return BatchScanStockResult(
                    code=code, name=name, error=exc_msg,
                    record=record, kline_bars=kline_bars,
                )

            # ── Extract key fields ──────────────────────────────────────────
            s1 = getattr(record, "stage1_diagnosis", None) or {}
            s2_full = getattr(record, "stage2_decision", None) or {}
            s2 = s2_full.get("decision") or {} if isinstance(s2_full, dict) else {}
            term = s2_full.get("terminal") or {} if isinstance(s2_full, dict) else {}

            # 未来走势预期
            nbp = s2_full.get("next_bar_prediction") or {} if isinstance(s2_full, dict) else {}
            ncp = s2_full.get("next_cycle_prediction") or {} if isinstance(s2_full, dict) else {}

            d_conf_raw = s1.get("diagnosis_confidence")
            d_conf = int(d_conf_raw) if d_conf_raw is not None else None

            tc_raw = s2.get("trade_confidence")
            trade_conf = int(tc_raw) if tc_raw is not None else None

            dc_raw = s2.get("diagnosis_confidence")
            diag_conf = int(dc_raw) if dc_raw is not None else None

            ew_raw = s2.get("estimated_win_rate")
            ew = int(ew_raw) if ew_raw is not None else None

            return BatchScanStockResult(
                code=code,
                name=name,
                error=None,
                stage1_direction=s1.get("direction"),
                stage1_confidence=d_conf,
                stage1_cycle=s1.get("cycle_position"),
                stage1_gate=s1.get("gate_result"),
                stage1_patterns=s1.get("detected_patterns"),
                stage2_order_type=s2.get("order_type"),
                stage2_order_direction=s2.get("order_direction"),
                stage2_trade_confidence=trade_conf,
                stage2_diagnosis_confidence=diag_conf,
                stage2_terminal=term.get("outcome"),
                stage2_reasoning=s2.get("reasoning"),
                stage2_entry_price=s2.get("entry_price"),
                stage2_tp=s2.get("take_profit_price"),
                stage2_sl=s2.get("stop_loss_price"),
                stage2_estimated_win_rate=ew,
                # 未来走势预期
                next_bar_direction=nbp.get("direction"),
                next_bar_unpredictable=nbp.get("unpredictable"),
                next_bar_probabilities=nbp.get("probabilities"),
                next_bar_reasoning=nbp.get("reasoning"),
                next_cycle_cycle=ncp.get("cycle"),
                next_cycle_direction=ncp.get("direction"),
                next_cycle_unpredictable=ncp.get("unpredictable"),
                next_cycle_probabilities=ncp.get("probabilities"),
                next_cycle_reasoning=ncp.get("reasoning"),
                # K 线数据
                kline_bars=kline_bars,
                record=record,
            )

        except Exception as exc:  # noqa: BLE001
            logger.exception("Batch scan failed for %s: %s", code, exc)
            return BatchScanStockResult(
                code=code, name=name, error=str(exc)[:200],
                kline_bars=kline_bars,
            )

    def _fetch_kline_bars(self, code: str) -> list[KlineBar] | None:
        """Fetch K-line data using the project's configured DataSource.

        Uses ``data_source.subscribe(code, timeframe)`` + ``latest_snapshot(n)``
        which is the project's standard auto-select data fetching approach.
        Falls back to direct East Money (A-shares) or yfinance (others) if
        no DataSource is available.

        For crypto symbols, tries the ``.P`` suffix variant (e.g. BTCUSDT.P)
        via DataSource when the original format fails, before falling through
        to the yfinance multi-format fallback.
        """
        ds = self._data_source
        mt = self._market_type

        # Build list of symbol formats to try via DataSource
        codes_to_try = [code]
        if mt == "crypto" and not code.endswith(".P"):
            codes_to_try.append(f"{code}.P")

        if ds is not None:
            # Serialise DataSource access across threads — subscribe() and
            # latest_snapshot() likely share internal connection state.
            with self._ds_lock:
                for try_code in codes_to_try:
                    try:
                        ds.subscribe(try_code, self._timeframe)
                        # Fetch extra bars in case the newest bar is still forming.
                        # latest_snapshot returns up to n bars; a forming bar at index 0
                        # counts toward that limit but isn't usable as a closed bar, so
                        # build_display_frame would see avail_closed < bar_count and fail.
                        fetch_n = self._bar_count + 10
                        bars = ds.latest_snapshot(fetch_n)
                        if bars is not None and len(bars) >= self._bar_count:
                            # Must have enough *closed* bars — build_analysis_frame
                            # strips the forming bar at index 0, reducing avail_closed.
                            closed_count = sum(1 for b in bars if b.closed)
                            if closed_count >= self._bar_count:
                                return bars
                            logger.debug(
                                "DataSource returned %d bars but only %d closed "
                                "(need %d); falling through",
                                len(bars), closed_count, self._bar_count,
                            )
                    except Exception as exc:
                        logger.debug(
                            "DataSource fetch failed for %s (fmt=%s): %s",
                            code, try_code, exc,
                        )
                        # continue to next format or fallback

        # Fallback: market-based direct fetching when no DataSource
        if mt in ("crypto", "us", "cn_futures"):
            return self._fetch_kline_yfinance(code)
        return self._fetch_kline_eastmoney(code)

    def _fetch_kline_eastmoney(self, code: str) -> list[KlineBar] | None:
        """Fetch K-line via East Money (A-shares)."""
        from pa_agent.data.eastmoney_client import (
            fetch_stock_period_recent,
        )

        try:
            raw_rows = fetch_stock_period_recent(
                code, timeframe=self._timeframe, n=self._bar_count + 5
            )
        except Exception as exc:
            logger.debug("East Money fetch failed for %s: %s", code, exc)
            return None
        if not raw_rows:
            return None

        bars_dict: list[dict[str, Any]] = []
        for row in raw_rows:
            row_time = row.get("time")
            if hasattr(row_time, "timestamp"):
                ts_ms = int(row_time.timestamp() * 1000)
            else:
                try:
                    from pa_agent.data.ashare_common import row_time_to_ts_ms
                    ts_ms = row_time_to_ts_ms(row_time)
                except Exception:
                    ts_ms = 0
            try:
                bars_dict.append({
                    "ts_open": ts_ms,
                    "open": float(row["open"]),
                    "high": float(row["high"]),
                    "low": float(row["low"]),
                    "close": float(row["close"]),
                    "volume": float(row.get("volume", 0.0) or 0.0),
                    "amount": float(row.get("amount", 0.0) or 0.0),
                    "pct_chg": row.get("pct_chg"),
                    "closed": True,
                })
            except (TypeError, ValueError, KeyError):
                continue
        bars_dict = list(reversed(bars_dict))
        return self._bars_dict_to_kline(bars_dict)

    def _fetch_kline_yfinance(self, code: str) -> list[KlineBar] | None:
        """Fetch K-line via yfinance for non-A-share symbols.

        For crypto symbols, tries multiple symbol formats in order:
          1. Standard yfinance format (e.g. BTC-USD)
          2. Original TradingView format with .P suffix (e.g. BTCUSDT.P)
          3. Original symbol as-is (e.g. BTCUSDT)
          4. USDC variant (e.g. BTC-USDC)
        """
        try:
            import yfinance as yf
        except ImportError:
            logger.warning("yfinance not installed — run: pip install yfinance")
            return None

        # Map timeframe to yfinance interval
        tf = self._timeframe
        yf_interval = "1d"
        if tf == "1m":    yf_interval = "1m"
        elif tf == "5m":  yf_interval = "5m"
        elif tf == "15m": yf_interval = "15m"
        elif tf == "30m": yf_interval = "30m"
        elif tf in ("1h", "2h"): yf_interval = "1h"
        elif tf == "4h":  yf_interval = "1h"
        elif tf == "1d":  yf_interval = "1d"
        elif tf == "1w":  yf_interval = "1wk"
        elif tf == "1M":  yf_interval = "1mo"

        # yfinance intraday max period is ~7 days, daily is ~2 years
        bar_count = self._bar_count + 20
        if yf_interval in ("1m", "5m", "15m", "30m", "1h"):
            period_str = f"{max(7, bar_count // 60 + 2)}d"
        elif yf_interval == "1d":
            period_str = f"{max(30, bar_count)}d"
        elif yf_interval == "1wk":
            period_str = f"{max(52, bar_count)}w"
        else:
            period_str = f"{max(12, bar_count)}mo"

        # Build symbol candidate list
        symbols_to_try = [code]
        if self._market_type == "crypto":
            from pa_agent.data.crypto_provider import crypto_symbol_to_yfinance
            std = crypto_symbol_to_yfinance(code)
            if std != code:
                symbols_to_try.insert(0, std)  # standard "XXX-USD" first
            if not code.endswith(".P"):
                symbols_to_try.append(f"{code}.P")   # TradingView .P suffix
            if code.endswith("USDT"):
                base = code[:-4]
                symbols_to_try.append(f"{base}-USDC")  # USDC pair
        else:
            symbols_to_try = [code]

        last_exc: Exception | None = None
        for yf_symbol in symbols_to_try:
            try:
                tk = yf.Ticker(yf_symbol)
                hist = tk.history(period=period_str, interval=yf_interval)
                if hist.empty:
                    continue
            except Exception as exc:
                last_exc = exc
                logger.debug("yfinance fetch failed for %s: %s", yf_symbol, exc)
                continue

            # Got data — convert to bars
            bars_dict: list[dict[str, Any]] = []
            for idx in range(len(hist)):
                row = hist.iloc[idx]
                ts_ms = int(hist.index[idx].timestamp() * 1000)
                bars_dict.append({
                    "ts_open": ts_ms,
                    "open": float(row["Open"]),
                    "high": float(row["High"]),
                    "low": float(row["Low"]),
                    "close": float(row["Close"]),
                    "volume": float(row.get("Volume", 0.0) or 0.0),
                    "amount": 0.0,
                    "pct_chg": None,
                    "closed": True,
                })
            bars_dict = list(reversed(bars_dict))
            return self._bars_dict_to_kline(bars_dict)

        if last_exc is not None:
            logger.debug("All yfinance symbols failed for %s; last error: %s", code, last_exc)
        return None

    def _bars_dict_to_kline(self, bars_dict: list[dict[str, Any]]) -> list[KlineBar] | None:
        """Convert bar dicts to KlineBar list (newest-first)."""
        from pa_agent.data.base import normalize_kline_bar

        kline_bars: list[KlineBar] = []
        for i, b in enumerate(bars_dict[:self._bar_count]):
            kline_bars.append(
                normalize_kline_bar(
                    KlineBar(
                        seq=i + 1,
                        ts_open=float(b["ts_open"]),
                        open=b["open"],
                        high=b["high"],
                        low=b["low"],
                        close=b["close"],
                        volume=b["volume"],
                        amount=b.get("amount", 0),
                        pct_chg=b.get("pct_chg"),
                        closed=True,
                    )
                )
            )
        return kline_bars if kline_bars else None


