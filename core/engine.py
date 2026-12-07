"""
VORTEX — Main Engine (Full Implementation)
Главный цикл: сканирование, режим, стратегии, сигналы,
Higher TF confirmation, signal aggregation, execution, monitoring
"""

import time
import threading
import logging
import importlib
from typing import Optional
from concurrent.futures import ThreadPoolExecutor, as_completed

from exchanges.base import Exchange, Kline
from data.market_data import MarketData
from data.orderbook import OrderBookAnalyzer
from data.derivatives import DerivativesData
from core.regime import RegimeDetector
from core.position import PositionTracker
from core.risk import RiskManager
from core.logger import VortexLogger
from core.brain import AdaptiveBrain
from core.alerts import alert_manager
from core.ml_ensemble import ml_ensemble
from core.feature_store import FeatureStore
from core.dynamic_params import DynamicParams

log = logging.getLogger("vortex.engine")


class VortexEngine:
    """
    Главный движок VORTEX.

    Полный цикл:
    1. Получить свежие данные (свечи, цены, стакан, деривативы)
    2. Для каждой пары определить режим рынка (с orderbook + derivatives)
    3. Запустить активные стратегии
    4. Собрать сигналы, агрегировать (если несколько стратегий согласны)
    5. Higher TF confirmation — сигнал совпадает со старшим TF?
    6. Проверить risk (daily loss, max positions, cooldown)
    7. Открыть позицию
    8. Обновить трейлинг для открытых позиций (с orderbook + derivatives)
    9. Мониторинг и логирование

    Параллельная обработка пар через ThreadPoolExecutor.
    """

    def __init__(self, exchange: Exchange, config: dict, logger: VortexLogger):
        self.exchange = exchange
        self.config = config
        self.logger = logger

        self.pairs = config.get("pairs", [])
        self.paper_mode = config.get("paper_mode", True)
        self.scan_interval = config.get("scan_interval", 10)
        self.min_score = config.get("min_score", 60)

        timeframes = [config.get("timeframe", "15m")]
        self.primary_tf = config.get("timeframe", "15m")
        self.higher_tf = config.get("higher_tf", "1h")
        if self.higher_tf and self.higher_tf not in timeframes:
            timeframes.append(self.higher_tf)

        # Компоненты
        self.market_data = MarketData(exchange, self.pairs, timeframes)
        self.orderbook = OrderBookAnalyzer(exchange)
        self.derivatives = DerivativesData(exchange)
        self.regime_detector = RegimeDetector()
        self.risk = RiskManager(exchange, config)
        self.tracker = PositionTracker(exchange, config, self.paper_mode)

        # Адаптивный мозг (ИИ обучение) + Feature Store + Dynamic Params
        self.brain = AdaptiveBrain()
        self.feature_store = FeatureStore()
        self.dynamic_params = DynamicParams(self.feature_store)

        # Стратегии — загружаем динамически
        self._strategies: dict = {}
        self._load_strategies()

        # Parallel executor для сканирования пар
        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="scan")

        # State
        self._lock = threading.Lock()  # защита shared state
        self._running = False
        self._scan_count = 0
        self._scan_thread: Optional[threading.Thread] = None
        self._last_signals: dict[str, dict] = {}  # последние сигналы per pair
        self._pair_analysis: dict[str, dict] = {}  # последний анализ per pair (regime, signals)
        self._pair_skip: dict[str, float] = {}  # пропуск пары до timestamp
        self._last_open_time: float = 0  # время последнего открытия (для stagger)
        self._max_new_per_scan = config.get("max_new_per_scan", 2)  # макс новых за 1 скан
        self._open_cooldown_sec = config.get("open_cooldown_sec", 30)  # пауза между открытиями
        self._live_balance = 0.0

        # Статистика сканов
        self._scan_stats = {
            "total_scans": 0,
            "signals_generated": 0,
            "signals_executed": 0,
            "signals_filtered_htf": 0,
            "signals_filtered_risk": 0,
            "avg_scan_time": 0.0,
        }

    def _load_strategies(self) -> None:
        """Загрузить все включённые стратегии"""
        strategy_config = self.config.get("strategies", {})
        available = [
            "momentum", "mean_reversion", "grid",
            "funding_arb", "breakout", "scalping", "liquidity_sweep",
            "stat_arb"
        ]
        for name in available:
            cfg = strategy_config.get(name, {})
            if not cfg.get("enabled", False):
                continue
            try:
                mod = importlib.import_module(f"strategies.{name}")
                cls_name = "".join(w.capitalize() for w in name.split("_")) + "Strategy"
                cls = getattr(mod, cls_name)
                self._strategies[name] = cls(self, cfg)
                log.info(f"Strategy loaded: {name}")
            except Exception as e:
                log.warning(f"Strategy {name} not loaded: {e}")

        log.info(f"Active strategies: {list(self._strategies.keys())}")

    # ══════════════════════════════════════════════════════════
    #  START / STOP
    # ══════════════════════════════════════════════════════════

    def _validate_config(self) -> list[str]:
        """Проверка конфига перед стартом. Возвращает список предупреждений."""
        warnings = []

        if not self.pairs:
            warnings.append("Нет торговых пар! Добавьте пары в настройках.")
        if not self._strategies:
            warnings.append("Нет активных стратегий! Включите хотя бы одну.")
        if self.config.get("leverage", 5) > 20:
            warnings.append(f"Плечо {self.config['leverage']}x очень высокое! Рекомендуется ≤10x")
        if self.config.get("position_size_pct", 2) > 10:
            warnings.append(f"Размер позиции {self.config['position_size_pct']}% слишком большой!")
        if self.min_score < 30:
            warnings.append(f"min_score={self.min_score} слишком низкий — будет много ложных входов")

        # Валидация пар (базовая проверка формата)
        invalid_pairs = []
        for pair in self.pairs:
            if not pair.endswith("USDT") or len(pair) < 5:
                invalid_pairs.append(pair)
        if invalid_pairs:
            warnings.append(f"Подозрительные пары: {', '.join(invalid_pairs)}")

        return warnings

    def start(self) -> None:
        """Запустить бота"""
        # Валидация конфига
        config_warnings = self._validate_config()
        for w in config_warnings:
            log.warning(f"CONFIG: {w}")
            self.logger.info(f"⚠ {w}")

        if not self.pairs or not self._strategies:
            log.error("Невозможно запустить: нет пар или стратегий")
            return

        self._running = True
        mode = "PAPER" if self.paper_mode else "LIVE"

        self.logger.info(
            f"=== VORTEX ENGINE START ({mode}) ===\n"
            f"Pairs: {len(self.pairs)} | "
            f"Strategies: {list(self._strategies.keys())} | "
            f"Leverage: {self.config.get('leverage', 5)}x | "
            f"TF: {self.primary_tf} + {self.higher_tf}",
            notify=True
        )

        # Обучить brain + ML на истории сделок (если есть)
        try:
            past_trades = self.tracker.get_recent_trades(500)
            if past_trades:
                self.brain.learn_batch(past_trades)
                ml_ensemble.learn_batch(past_trades)
                log.info(f"Brain + ML trained on {len(past_trades)} historical trades")
        except Exception as e:
            log.debug(f"Brain/ML batch learn skipped: {e}")

        # Загрузить начальные данные
        self.market_data.load_initial()

        # Запустить WebSocket
        self.market_data.start_ws()

        # Подписка на закрытие свечи (для внеочередного скана)
        self.market_data.on_kline_close(self._on_kline_close)

        # Get initial balance
        if not self.paper_mode:
            try:
                self._live_balance = self.exchange.get_balance().total
                log.info(f"Live balance loaded: ${self._live_balance:.2f}")
            except Exception as e:
                log.error(f"Cannot get live balance on start: {e}")

        # Запустить цикл сканирования
        self._scan_thread = threading.Thread(target=self._scan_loop, daemon=True)
        self._scan_thread.start()
        log.info("Scan loop started")

    def stop(self) -> None:
        """Остановить бота — graceful shutdown"""
        log.info("Stopping engine...")
        self._running = False

        # Сохраняем brain + ML + Features
        try:
            self.brain.save()
            ml_ensemble.save()
            self.feature_store.save()
        except Exception as e:
            log.debug(f"Brain/ML save error: {e}")

        # Сохраняем текущее состояние позиций и статистики
        try:
            self.tracker.save_to_disk()
            log.info("Position state saved to disk")
        except Exception as e:
            log.error(f"Position save error: {e}")

        # Останавливаем WS и executor
        self.market_data.stop_ws()
        self._executor.shutdown(wait=False)

        stats = self.tracker.get_stats()
        risk_status = self.risk.get_risk_status()
        self.logger.info(
            f"=== VORTEX STOPPED ===\n"
            f"Trades: {stats['total_trades']} | "
            f"Winrate: {stats['winrate']}% | "
            f"PnL: {stats['total_pnl']:+.2f}% | "
            f"PF: {stats['profit_factor']} | "
            f"DD: {stats['max_drawdown']:.2f}% | "
            f"Open: {stats['open_positions']}",
            notify=True
        )

    def _on_kline_close(self, pair: str, timeframe: str, kline: Kline) -> None:
        """Callback при закрытии свечи — можно триггернуть внеочередной скан"""
        # Пока просто логируем; основной скан идёт по таймеру
        pass

    # ══════════════════════════════════════════════════════════
    #  MAIN SCAN LOOP
    # ══════════════════════════════════════════════════════════

    def _scan_loop(self) -> None:
        """Основной цикл сканирования"""
        while self._running:
            try:
                t0 = time.time()
                self._scan()
                self._scan_count += 1
                elapsed = time.time() - t0

                # Обновляем avg scan time
                self._scan_stats["total_scans"] += 1
                n = self._scan_stats["total_scans"]
                avg = self._scan_stats["avg_scan_time"]
                self._scan_stats["avg_scan_time"] = avg + (elapsed - avg) / n

                # Периодический лог
                if self._scan_count % 10 == 0:
                    self._periodic_log()

                # Ждём до следующего скана
                wait = max(0, self.scan_interval - elapsed)
                if wait > 0:
                    time.sleep(wait)

            except Exception as e:
                log.error(f"Scan error: {e}", exc_info=True)
                time.sleep(5)

    def _periodic_log(self) -> None:
        """Периодический лог статуса"""
        stats = self.tracker.get_stats()
        risk_st = self.risk.get_risk_status()
        open_pos = self.tracker.count()
        
        if not self.paper_mode:
            try:
                self._live_balance = self.exchange.get_balance().total
            except Exception as e:
                log.error(f"Cannot get live balance: {e}")

        log.info(
            f"Scan #{self._scan_count} | "
            f"Pos: {open_pos}/{self.risk.max_positions} | "
            f"Trades: {stats['total_trades']} | "
            f"WR: {stats['winrate']}% | "
            f"PnL: {stats['total_pnl']:+.2f}% | "
            f"PF: {stats['profit_factor']} | "
            f"Daily: {risk_st['daily_pnl']:+.2f}% | "
            f"DD_scale: {risk_st['drawdown_scale']}"
        )

    # ══════════════════════════════════════════════════════════
    #  SCAN CYCLE
    # ══════════════════════════════════════════════════════════

    def _scan(self) -> None:
        """Один цикл сканирования — обработка всех пар"""

        # Сначала обновляем открытые позиции (важнее новых сигналов)
        self._update_open_positions()

        # Можем ли мы вообще открывать новые?
        if not self.risk.can_open(self.tracker.count()):
            return

        # Параллельное сканирование ВСЕХ пар (даже с позицией — для вкладки Сигналы)
        futures = {}
        pairs_with_position = set(self.tracker.positions.keys())
        for pair in self.pairs:
            future = self._executor.submit(self._analyze_pair, pair)
            futures[future] = pair

        # Собираем результаты (timeout на пару, не на весь batch)
        all_signals = []
        try:
            for future in as_completed(futures, timeout=60):
                pair = futures[future]
                try:
                    signal = future.result(timeout=5)
                    if signal:
                        # Не открываем для пар с позицией или в skip
                        if pair not in pairs_with_position and \
                           time.time() >= self._pair_skip.get(pair, 0):
                            all_signals.append(signal)
                except Exception as e:
                    log.debug(f"[{pair}] analyze error: {e}")
        except TimeoutError:
            # Некоторые пары не успели — не страшно, используем что есть
            done_count = sum(1 for f in futures if f.done())
            log.warning(f"Scan timeout: {done_count}/{len(futures)} pairs completed")
            # Забираем результаты тех, что успели
            seen_pairs = {s["pair"] for s in all_signals if "pair" in s}
            for future, pair in futures.items():
                if future.done() and not future.cancelled():
                    try:
                        signal = future.result(timeout=0)
                        if signal and pair not in pairs_with_position and \
                           time.time() >= self._pair_skip.get(pair, 0):
                            if pair not in seen_pairs:
                                all_signals.append(signal)
                                seen_pairs.add(pair)
                    except Exception:
                        pass
            # Отменяем зависшие
            for future in futures:
                if not future.done():
                    future.cancel()

        # Сортируем по score (лучший первый)
        all_signals.sort(key=lambda s: s.get("score", 0), reverse=True)

        # Correlation filter: не открывать слишком много в одну сторону
        # Считаем баланс открытых позиций
        open_longs = sum(1 for p in self.tracker.get_open_positions().values()
                         if p["side"] == "long")
        open_shorts = sum(1 for p in self.tracker.get_open_positions().values()
                          if p["side"] == "short")
        max_same_side = max(3, self.risk.max_positions // 2)  # макс половина в одну сторону

        # Выполняем сигналы — НЕ ВСЕ СРАЗУ!
        # Макс N за скан + пауза между открытиями
        opened_this_scan = 0
        now = time.time()
        with self._lock:
            for signal in all_signals:
                if not self.risk.can_open(self.tracker.count()):
                    break
                if opened_this_scan >= self._max_new_per_scan:
                    break
                # Cooldown: не открывать слишком часто
                if now - self._last_open_time < self._open_cooldown_sec:
                    break

                # Correlation: не перегружать одну сторону
                side = signal.get("side", "long")
                if side == "long" and open_longs >= max_same_side:
                    log.info(f"Skip {signal['pair']} LONG: too many longs ({open_longs})")
                    continue
                if side == "short" and open_shorts >= max_same_side:
                    log.info(f"Skip {signal['pair']} SHORT: too many shorts ({open_shorts})")
                    continue

                # Portfolio Delta Guard (Institutional Risk)
                if not self.risk.check_correlation_guard(
                        self.tracker.get_open_positions(), signal):
                    continue

                self._execute_signal(signal["pair"], signal)
                opened_this_scan += 1
                self._last_open_time = time.time()
                now = self._last_open_time

                # Обновляем счётчики
                if side == "long":
                    open_longs += 1
                else:
                    open_shorts += 1

    def _analyze_pair(self, pair: str) -> Optional[dict]:
        """
        Полный анализ одной пары.

        1. Получить данные (klines, orderbook, derivatives)
        2. Определить режим
        3. Запустить стратегии
        4. HTF confirmation
        5. Вернуть лучший сигнал
        """
        # 1. Данные
        klines = self.market_data.get_klines(pair, self.primary_tf)
        if not klines or len(klines) < 50:
            return None

        # Проверка на устаревшие данные (Stale Data Protection)
        last_kline = klines[-1]
        now_ms = time.time() * 1000
        tf_minutes = int(self.primary_tf.replace("m", "").replace("h", "0"))
        if "h" in self.primary_tf: tf_minutes *= 60
        tf_ms = tf_minutes * 60 * 1000
        
        # Если последняя свеча закрылась более 3 минут назад — данные устарели (лаг API или потеря связи)
        if now_ms - (last_kline.ts + tf_ms) > 3 * 60 * 1000:
            log.warning(f"[{pair}] STALE DATA DETECTED: Last kline is too old. Skipping scan to protect capital.")
            return None

        # Orderbook
        try:
            obi_data = self.orderbook.get_imbalance(pair)
            spoof_data = self.orderbook.detect_spoofing(pair)
        except Exception:
            obi_data = None
            spoof_data = None

        # Деривативы
        try:
            deriv_data = self.derivatives.get_full_picture(pair)
        except Exception:
            deriv_data = None

        # 2. Режим рынка (с orderbook + derivatives)
        regime_info = self.regime_detector.detect(
            klines, orderbook_data=obi_data,
            derivatives_data=deriv_data, pair=pair
        )
        regime = regime_info["regime"]

        # 2.5 Record Snapshot (ВСЕГДА сохраняем состояние рынка)
        price = klines[-1].close if klines else 0
        try:
            from data import indicators as ind
            snapshot = {
                "price": price,
                "atr": ind.atr(klines, 14)[-1] if klines else 0,
                "bbw": ind.bbands(klines, 20)["bbw"][-1] if klines else 0,
                "adx": ind.adx(klines, 14)["adx"][-1] if klines else 20,
                "rsi": ind.rsi(klines, 14)[-1] if klines else 50,
                "obi": obi_data.get("obi", 0) if obi_data else 0,
                "funding": deriv_data.get("funding_rate", 0) if deriv_data else 0,
                "regime": regime,
                "regime_confidence": regime_info.get("confidence", 0)
            }
            self.feature_store.record_snapshot(pair, snapshot)
        except Exception as e:
            log.debug(f"Snapshot record error: {e}")

        # 3. Активные стратегии
        active = regime_info.get("active_strategies",
                                 self.regime_detector.get_active_strategies(regime))

        # 4. Запустить стратегии
        signals = []
        all_raw_signals = []  # ВСЕ сигналы включая ниже порога — для вкладки "Сигналы"
        for strat_name in active:
            strat = self._strategies.get(strat_name)
            if not strat:
                continue

            try:
                signal = strat.analyze(pair, klines, regime_info)
                if signal:
                    signal["pair"] = pair
                    all_raw_signals.append(signal)
                    if signal.get("score", 0) >= self.min_score:
                        signals.append(signal)
                        self._scan_stats["signals_generated"] += 1
            except Exception as e:
                log.debug(f"[{pair}] strategy {strat_name} error: {e}")

        # Сохраняем полный анализ для GUI (независимо от score)
        price = klines[-1].close if klines else 0
        analysis_data = {
            "regime": regime,
            "confidence": regime_info.get("confidence", 0),
            "price": price,
            "has_position": pair in self.tracker.positions,
            "signals": [
                {
                    "strategy": s.get("strategy", "?"),
                    "side": s.get("side", "?"),
                    "score": s.get("score", 0),
                    "entry": s.get("entry", 0),
                    "sl": s.get("sl", 0),
                    "tp1": s.get("tp1", 0),
                    "tp2": s.get("tp2", 0),
                    "tp3": s.get("tp3", 0),
                    "atr": s.get("atr", 0),
                    "reasons": s.get("reasons", []),
                }
                for s in sorted(all_raw_signals, key=lambda x: x.get("score", 0), reverse=True)
            ],
            "active_strategies": list(active),
            "ts": time.time(),
        }
        with self._lock:
            self._pair_analysis[pair] = analysis_data

        if not signals:
            return None

        # Лучший сигнал
        best = max(signals, key=lambda s: s.get("score", 0))

        # 5. Signal aggregation: если несколько стратегий согласны — бонус
        same_side = [s for s in signals if s["side"] == best["side"]]
        if len(same_side) >= 2:
            bonus = min(15, len(same_side) * 5)
            best["score"] = min(100, best["score"] + bonus)
            best.setdefault("reasons", []).append(
                f"Multi-strategy confirm +{bonus} ({len(same_side)} agree)")

        # 6. HTF Confirmation
        if self.higher_tf:
            htf_ok = self._check_htf(pair, best["side"])
            if not htf_ok:
                # Не отбрасываем, но снижаем score
                best["score"] = int(best["score"] * 0.7)
                best.setdefault("reasons", []).append("No HTF confirm (score * 0.7)")
                self._scan_stats["signals_filtered_htf"] += 1

        # 7. Derivatives filter
        if deriv_data:
            best = self._apply_derivatives_filter(best, deriv_data)
            best["deriv_score"] = deriv_data.get("composite_score", 0)
            
        if obi_data:
            best["obi"] = obi_data.get("obi", 0)
        if spoof_data:
            best["spoof_score"] = spoof_data.get("spoof_score", 0.0)

        # 7.5 Dynamic Params (Self-Tuning SL/TP/Score)
        if self.config.get("dynamic_params_enabled", True):
            try:
                best = self.dynamic_params.adjust_signal(best, pair)
                if best is None:
                    return None
            except Exception as e:
                log.debug(f"DynamicParams error: {e}")

        # 8. Brain adjustment (ИИ корректировка на основе обучения)
        try:
            brain_adj = self.brain.adjust_score(best)
            if brain_adj != 0:
                best["score"] = max(0, min(100, best["score"] + brain_adj))
                best.setdefault("reasons", []).append(
                    f"Brain {'+'if brain_adj>0 else ''}{brain_adj}")
        except Exception as e:
            log.debug(f"Brain adjustment error: {e}")

        # 9. ML Ensemble adjustment (with context)
        try:
            # Собрать текущий контекст из FeatureStore
            ctx = {
                "regime_context": self.feature_store.get_regime_context(pair),
                "vol_percentile": self.feature_store.get_volatility_percentile(pair),
                "strategy_performance": self.feature_store.get_strategy_performance(best.get("strategy", ""), regime),
                "market_memory": self.feature_store.get_market_memory(pair, {"regime": regime}),
                "recent_snapshots": self.feature_store.get_recent_snapshots(pair, hours=6),
                "btc_correlation": self.feature_store.get_cross_asset_correlation(pair, "BTCUSDT")
            }
            
            ml_res = ml_ensemble.predict(best, ctx)
            ml_adj = ml_res["adjustment"]
            
            # AI VETO: ИИ сам отклоняет сделку, если уверен, что она плохая
            veto_threshold = self.config.get("ai_veto_threshold", 0.45)
            if self.config.get("ai_veto_enabled", True) and ml_res.get("probability", 0.5) < veto_threshold:
                log.info(f"[{pair}] AI VETO: Rejected trade. Predicted win probability is only {ml_res['probability']:.1%}")
                return None
            
            if ml_adj != 0:
                best["score"] = max(0, min(100, best["score"] + ml_adj))
                best.setdefault("reasons", []).append(
                    f"AI {'+'if ml_adj>0 else ''}{ml_adj} ({ml_res['probability']:.0%} win_prob)")
        except Exception as e:
            log.debug(f"ML adjustment error: {e}")



        # Финальная проверка score
        if best.get("score", 0) < self.min_score:
            return None

        # Alert для сильных сигналов
        alert_manager.on_signal(
            best.get("pair", pair),
            best.get("side", ""),
            best.get("score", 0),
            best.get("strategy", "")
        )

        return best

    def _check_htf(self, pair: str, side: str) -> bool:
        """
        Higher TimeFrame confirmation.
        Проверяем что направление сигнала совпадает с трендом на HTF.

        Returns True если подтверждено или данных нет.
        """
        from data import indicators as ind

        htf_klines = self.market_data.get_klines(pair, self.higher_tf)
        if not htf_klines or len(htf_klines) < 30:
            return True  # нет данных = не фильтруем

        # EMA на HTF
        ema9 = ind.ema(htf_klines, 9)
        ema21 = ind.ema(htf_klines, 21)
        if not ema9 or not ema21:
            return True

        htf_bull = ema9[-1] > ema21[-1]

        # RSI на HTF
        rsi_vals = ind.rsi(htf_klines, 14)
        rsi_now = rsi_vals[-1] if rsi_vals else 50

        if side == "long":
            # Long подтверждён если HTF bullish или RSI не перекуплен
            return htf_bull or rsi_now < 65
        else:
            # Short подтверждён если HTF bearish или RSI не перепродан
            return not htf_bull or rsi_now > 35

    def _apply_derivatives_filter(self, signal: dict, deriv_data: dict) -> dict:
        """
        Фильтр через деривативные данные.
        Не отбрасывает сигнал, но корректирует score.
        """
        composite = deriv_data.get("composite_score", 0)
        side = signal["side"]

        # Если деривативы contra сигналу — снижаем
        if side == "long" and composite < -30:
            signal["score"] = int(signal["score"] * 0.75)
            signal.setdefault("reasons", []).append(
                f"Deriv contra (score={composite})")
        elif side == "short" and composite > 30:
            signal["score"] = int(signal["score"] * 0.75)
            signal.setdefault("reasons", []).append(
                f"Deriv contra (score={composite})")

        # Если деривативы confirm — бонус
        if side == "long" and composite > 25:
            signal["score"] = min(100, signal["score"] + 10)
            signal.setdefault("reasons", []).append("Deriv confirm +10")
        elif side == "short" and composite < -25:
            signal["score"] = min(100, signal["score"] + 10)
            signal.setdefault("reasons", []).append("Deriv confirm +10")

        return signal

    # ══════════════════════════════════════════════════════════
    #  UPDATE OPEN POSITIONS
    # ══════════════════════════════════════════════════════════

    def _update_open_positions(self) -> None:
        """Обновить все открытые позиции"""
        if not self.paper_mode and hasattr(self.tracker, "sync_live_positions"):
            self.tracker.sync_live_positions()

        positions = self.tracker.get_open_positions()
        if not positions:
            return

        for pair, pos in positions.items():
            try:
                klines = self.market_data.get_klines(pair, self.primary_tf)
                if not klines:
                    continue

                # Получаем данные для smart exit
                deriv_data = None
                try:
                    deriv_data = self.derivatives.get_full_picture(pair)
                except Exception:
                    pass

                result = self.tracker.update(
                    pair, klines[-1],
                    derivatives_data=deriv_data
                )

                if result:
                    # Позиция закрылась
                    self.risk.on_trade_closed(result["pnl_pct"])

                    # Brain обучается на каждой сделке
                    try:
                        self.brain.learn(result)
                    except Exception as e:
                        log.debug(f"Brain learn error: {e}")

                    # ML Ensemble & Feature Store обучается
                    try:
                        ctx = {
                            "regime_context": self.feature_store.get_regime_context(pair),
                            "vol_percentile": self.feature_store.get_volatility_percentile(pair),
                            "strategy_performance": self.feature_store.get_strategy_performance(result.get("strategy", ""), result.get("regime", "")),
                            "market_memory": self.feature_store.get_market_memory(pair, {"regime": result.get("regime", "")}),
                            "recent_snapshots": self.feature_store.get_recent_snapshots(pair, hours=24),
                            "btc_correlation": self.feature_store.get_cross_asset_correlation(pair, "BTCUSDT")
                        }
                        self.feature_store.record_trade_context(result, ctx)
                        ml_ensemble.learn(result, ctx)
                    except Exception as e:
                        log.debug(f"ML/FeatureStore learn error: {e}")

                    self.logger.trade(
                        f"CLOSE {result['side'].upper()} {pair} | "
                        f"PnL={result['pnl_pct']:+.2f}% "
                        f"(R={result.get('r_multiple', 0):+.1f}) | "
                        f"reason={result['reason']} | "
                        f"{result['duration']} | {result['strategy']}"
                    )

                    # Звуковое уведомление
                    alert_manager.on_trade_close(
                        pair, result["side"],
                        result["pnl_pct"],
                        result.get("r_multiple", 0),
                        result["reason"],
                        result["strategy"]
                    )

                    # Пропускаем пару на 2 скана после закрытия (cooldown)
                    with self._lock:
                        self._pair_skip[pair] = time.time() + self.scan_interval * 2

            except Exception as e:
                log.error(f"[{pair}] position update error: {e}")

    # ══════════════════════════════════════════════════════════
    #  EXECUTE SIGNAL
    # ══════════════════════════════════════════════════════════

    def _execute_signal(self, pair: str, signal: dict) -> None:
        """Исполнить сигнал — открыть позицию"""
        side = signal["side"]
        entry = signal["entry"]
        sl = signal["sl"]
        tp1 = signal["tp1"]
        tp2 = signal["tp2"]
        tp3 = signal["tp3"]
        strategy = signal["strategy"]
        atr_val = signal.get("atr", 0)
        score = signal.get("score", 0)
        reasons = signal.get("reasons", [])
        regime = signal.get("regime", "unknown")

        # R:R фильтр — не входим если risk/reward < 1.0
        risk_dist = abs(entry - sl)
        reward_dist = abs(tp1 - entry)
        if risk_dist > 0:
            rr_ratio = reward_dist / risk_dist
            if rr_ratio < 1.0:
                log.debug(f"[{pair}] R:R too low: {rr_ratio:.2f}")
                self._scan_stats["signals_filtered_risk"] += 1
                return

        # Brain: динамический размер позиции
        brain_mult = 1.0
        if self.brain and self.brain.total_trades_learned >= self.brain.MIN_TRADES_FOR_ADJUSTMENT:
            brain_mult = self.brain.get_sizing_multiplier(signal)

        # Рассчитать размер (с учетом AI множителя и волатильности)
        vol_pct = self.feature_store.get_volatility_percentile(pair)
        qty = self.risk.calculate_qty(pair, entry, sl, brain_mult=brain_mult, vol_percentile=vol_pct)
        if qty <= 0:
            self._scan_stats["signals_filtered_risk"] += 1
            return

        # Установить плечо
        if not self.paper_mode:
            self.risk.set_leverage_for_pair(pair)

        # Открыть
        opened = self.tracker.open_position(
            pair, side, entry, qty, sl, tp1, tp2, tp3,
            strategy, atr_val, regime, score, reasons
        )

        if opened:
            self._scan_stats["signals_executed"] += 1
            self._last_signals[pair] = signal

            self.logger.trade(
                f"OPEN {side.upper()} {pair} @ {entry:.6g} | "
                f"SL={sl:.6g} TP1={tp1:.6g} | "
                f"score={score} | {strategy} | {regime} | "
                f"reasons: {', '.join(reasons[:3])}"
            )
            alert_manager.on_trade_open(pair, side, entry, strategy, score)

            # Если это парный трейдинг (StatArb), открываем вторую ногу
            linked_leg = signal.get("linked_leg")
            if linked_leg:
                leg_pair = linked_leg["pair"]
                leg_side = linked_leg["side"]
                leg_entry = linked_leg["entry"]
                
                # Рассчитываем qty для второй ноги (чтобы быть delta-neutral, позиция в USD должна быть равна)
                leg_vol_pct = self.feature_store.get_volatility_percentile(leg_pair)
                leg_qty = self.risk.calculate_qty(
                    leg_pair, leg_entry, 
                    leg_entry * 0.9 if leg_side == "long" else leg_entry * 1.1,
                    vol_percentile=leg_vol_pct
                )
                
                if leg_qty > 0:
                    if not self.paper_mode:
                        self.risk.set_leverage_for_pair(leg_pair)
                        
                    # Для второй ноги используем те же SL/TP параметры в % соотношении, либо просто широкие заглушки
                    leg_sl = leg_entry - (entry - sl) if leg_side == "long" else leg_entry + (sl - entry)
                    leg_tp = leg_entry + (tp1 - entry) if leg_side == "long" else leg_entry - (entry - tp1)
                    
                    self.tracker.open_position(
                        leg_pair, leg_side, leg_entry, leg_qty, leg_sl, leg_tp, leg_tp, leg_tp,
                        strategy, atr_val, regime, score, [f"Linked to {pair}"]
                    )
                    self.logger.trade(f"OPEN LINKED {leg_side.upper()} {leg_pair} @ {leg_entry:.6g} for StatArb")

    # ══════════════════════════════════════════════════════════
    #  STATUS / MONITORING
    # ══════════════════════════════════════════════════════════

    def get_status(self) -> dict:
        """Полный статус бота"""
        return {
            "running": self._running,
            "scan_count": self._scan_count,
            "paper_mode": self.paper_mode,
            "positions": self.tracker.count(),
            "max_positions": self.risk.max_positions,
            "strategies": list(self._strategies.keys()),
            "stats": self.tracker.get_stats(),
            "risk": self.risk.get_risk_status(),
            "scan_stats": self._scan_stats,
            "data_stats": self.market_data.get_stats(),
            "brain": self.brain.get_status(),
            "ml": ml_ensemble.get_status(),
            "features": self.feature_store.get_status(),
            "live_balance": self._live_balance,
        }

    def get_last_signals(self) -> dict[str, dict]:
        """Последние сигналы для каждой пары"""
        return dict(self._last_signals)

    def get_pair_analysis(self) -> dict[str, dict]:
        """Последний полный анализ каждой пары (режим, все сигналы, цена)"""
        with self._lock:
            return dict(self._pair_analysis)
