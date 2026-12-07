"""
VORTEX — Position Tracker (Full Implementation)
Управление позициями: открытие, закрытие, smart trailing,
dynamic TP, breakeven, partial close, position aging,
smart exit signals, emergency exit
"""

import time
import json
import os
import threading
import logging
from typing import Optional
from exchanges.base import Exchange, Kline, Position

log = logging.getLogger("vortex.position")


class PositionTracker:
    """
    Полный трекер позиций VORTEX.

    - Открытие/закрытие через биржу или paper mode
    - Безубыток при TP1 (entry + комиссия + мин.профит)
    - Smart ATR-adaptive trailing:
      * Более жёсткий при сильном импульсе
      * Более мягкий в обычном движении
      * Ускорение trail при TP2+
    - Частичная фиксация (15% TP1, 20% TP2, остаток ride to TP3)
    - Dynamic TP adjustment (если momentum усиливается)
    - Position aging — если позиция стоит слишком долго, подтягиваем SL
    - Emergency exit — при каскаде ликвидаций или экстремальной волатильности
    - Trade journal — полный лог всех сделок
    """

    def __init__(self, exchange: Exchange, config: dict, paper_mode: bool = True):
        self.exchange = exchange
        self.config = config
        self.paper_mode = paper_mode
        self._lock = threading.RLock()

        # Активные позиции: pair → position_dict
        self.positions: dict[str, dict] = {}

        # Журнал закрытых сделок (для анализа)
        self.trade_journal: list[dict] = []
        self._max_journal = 500

        # Статистика
        self.stats = {
            "total_trades": 0,
            "wins": 0,
            "losses": 0,
            "total_pnl": 0.0,
            "max_drawdown": 0.0,
            "peak_pnl": 0.0,
            "consecutive_wins": 0,
            "consecutive_losses": 0,
            "max_consec_wins": 0,
            "max_consec_losses": 0,
            "best_trade": 0.0,
            "worst_trade": 0.0,
        }

        # Position aging config
        self._max_age_hours = config.get("max_position_age_hours", 48)
        self._age_tighten_after_hours = config.get("age_tighten_after_hours", 12)

        # Persistence — separate folders for paper vs live
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        sub = "live" if not paper_mode else "paper"
        self._data_dir = os.path.join(base_dir, "data_save", sub)
        os.makedirs(self._data_dir, exist_ok=True)
        self._journal_path = os.path.join(self._data_dir, "trade_journal.json")
        self._stats_path = os.path.join(self._data_dir, "stats.json")

        # Загрузить сохранённые данные
        self._load_saved_data()

    def open_position(self, pair: str, side: str, entry: float, qty: float,
                      sl: float, tp1: float, tp2: float, tp3: float,
                      strategy: str, atr_value: float = 0.0,
                      regime: str = "", score: int = 0,
                      reasons: list = None) -> bool:
        """
        Открыть позицию.
        side: "long" / "short"
        """
        with self._lock:
            if pair in self.positions:
                log.warning(f"[{pair}] Already in position, skipping")
                return False

            # Реальный ордер
            actual_entry = entry
            if not self.paper_mode:
                try:
                    order_side = "BUY" if side == "long" else "SELL"
                    result = self.exchange.place_order(pair, order_side, "MARKET", qty)
                    if result.status not in ("FILLED", "NEW", "PARTIALLY_FILLED"):
                        log.error(f"[{pair}] Order not filled: {result.status}")
                        return False
                    # Ждём секунду чтобы биржа успела обновить позицию
                    time.sleep(1)
                    
                    # Пытаемся получить реальную цену входа из открытой позиции
                    try:
                        live_pos = self.exchange.get_positions()
                        for p in live_pos:
                            if p.pair == pair and p.entry_price > 0:
                                actual_entry = p.entry_price
                                break
                    except Exception as e:
                        log.debug(f"Could not fetch real entry price, using order result: {e}")
                        actual_entry = result.price if result.price > 0 else entry
                except Exception as e:
                    log.error(f"[{pair}] Order failed: {e}")
                    return False

            pos = {
                "pair": pair,
                "side": side,
                "entry": actual_entry,
                "qty": qty,
                "initial_qty": qty,     # запоминаем начальный объём
                "sl": sl,
                "initial_sl": sl,       # начальный SL для расчёта R
                "trail_sl": sl,
                "tp1": tp1,
                "tp2": tp2,
                "tp3": tp3,
                "original_tp3": tp3,    # для dynamic TP
                "tp1_hit": False,
                "tp2_hit": False,
                "tp3_extended": False,  # расширен ли TP3
                "strategy": strategy,
                "regime": regime,
                "score": score,
                "reasons": reasons or [],
                "atr": atr_value,
                "pnl": 0.0,
                "pnl_pct": 0.0,
                "unrealized_pnl_usdt": 0.0,
                "max_pnl_pct": 0.0,     # максимальный PnL за жизнь позиции
                "min_pnl_pct": 0.0,     # минимальный PnL
                "open_time": time.time(),
                "last_update": time.time(),
                "is_paper": self.paper_mode,
                "breakeven_set": False,
                "partial_closes": [],    # лог частичных закрытий
                "trail_tightened": False,  # подтянут ли trail после aging
                "high_since_entry": actual_entry,   # макс цена с момента входа
                "low_since_entry": actual_entry,    # мин цена
                "entry_synced": not self.paper_mode, # флаг что мы синхронизировали вход
            }

            self.positions[pair] = pos
            log.info(f"OPEN {side.upper()} {pair} @ {actual_entry:.6g} | "
                     f"SL={sl:.6g} TP1={tp1:.6g} TP2={tp2:.6g} TP3={tp3:.6g} | "
                     f"qty={qty} | strategy={strategy} | score={score}")
            return True

    def update(self, pair: str, kline: Kline,
               orderbook_data: dict = None,
               derivatives_data: dict = None) -> Optional[dict]:
        """
        Обновить позицию по новой свече.

        Args:
            pair: пара
            kline: текущая свеча
            orderbook_data: данные стакана (для smart exit)
            derivatives_data: данные деривативов (для emergency exit)

        Returns dict с результатом закрытия или None если позиция жива.
        """
        with self._lock:
            pos = self.positions.get(pair)
            if not pos:
                return None

            hi = kline.high
            lo = kline.low
            cl = kline.close

            # LIVE: Прямое соединение с биржей для мониторинга цены (защита от зависания WS)
            if not self.paper_mode:
                try:
                    live_price = self.exchange.get_price(pair)
                    if live_price > 0:
                        cl = live_price
                        hi = max(hi, cl)
                        lo = min(lo, cl)
                except Exception as e:
                    log.debug(f"Failed to fetch live price for {pair}: {e}")

            side = pos["side"]
            entry = pos["entry"]

            pos["last_update"] = time.time()

            # Обновляем high/low с момента входа
            pos["high_since_entry"] = max(pos["high_since_entry"], hi)
            pos["low_since_entry"] = min(pos["low_since_entry"], lo)

            # Обновляем PnL
            if side == "long":
                pos["pnl_pct"] = (cl - entry) / entry * 100
            else:
                pos["pnl_pct"] = (entry - cl) / entry * 100

            leverage = self.config.get("leverage", 5)
            pos["pnl"] = round(pos["pnl_pct"] * leverage, 2)
            pos["unrealized_pnl_usdt"] = round(
                pos["pnl_pct"] / 100 * pos["qty"] * entry * leverage, 2)

            # Отслеживаем max/min PnL
            pos["max_pnl_pct"] = max(pos["max_pnl_pct"], pos["pnl_pct"])
            pos["min_pnl_pct"] = min(pos["min_pnl_pct"], pos["pnl_pct"])

            # ═══════════════════════════════════════════════
            #  Emergency checks
            # ═══════════════════════════════════════════════

            emergency = self._check_emergency(pos, derivatives_data)
            if emergency:
                return self._close_position(pair, cl, emergency)

            # ═══════════════════════════════════════════════
            #  Position aging — подтягиваем SL
            # ═══════════════════════════════════════════════

            self._check_aging(pos)

            # ═══════════════════════════════════════════════
            #  TP/SL logic
            # ═══════════════════════════════════════════════

            exit_price = None
            reason = None

            if side == "long":
                # SL
                if lo <= pos["trail_sl"]:
                    exit_price = pos["trail_sl"]
                    reason = "SL" if not pos["tp1_hit"] else "Trail_SL"

                # TP3 — полное закрытие
                elif hi >= pos["tp3"]:
                    exit_price = pos["tp3"]
                    reason = "TP3"

                # TP2 — частичная фиксация
                elif hi >= pos["tp2"] and not pos["tp2_hit"]:
                    pos["tp2_hit"] = True
                    self._partial_close(pos, self.config.get("tp2_close_pct", 0.20), "TP2")
                    # Dynamic TP — расширяем TP3 если momentum сильный
                    self._try_extend_tp(pos, kline)

                # TP1 — безубыток + маленькая фиксация
                elif hi >= pos["tp1"] and not pos["tp1_hit"]:
                    pos["tp1_hit"] = True
                    self._set_breakeven(pos)
                    self._partial_close(pos, self.config.get("tp1_close_pct", 0.15), "TP1")

                # Smart trailing после TP1
                elif pos["tp1_hit"]:
                    self._smart_trail(pos, cl, hi, lo, kline)

            else:  # short
                if hi >= pos["trail_sl"]:
                    exit_price = pos["trail_sl"]
                    reason = "SL" if not pos["tp1_hit"] else "Trail_SL"

                elif lo <= pos["tp3"]:
                    exit_price = pos["tp3"]
                    reason = "TP3"

                elif lo <= pos["tp2"] and not pos["tp2_hit"]:
                    pos["tp2_hit"] = True
                    self._partial_close(pos, self.config.get("tp2_close_pct", 0.20), "TP2")
                    self._try_extend_tp(pos, kline)

                elif lo <= pos["tp1"] and not pos["tp1_hit"]:
                    pos["tp1_hit"] = True
                    self._set_breakeven(pos)
                    self._partial_close(pos, self.config.get("tp1_close_pct", 0.15), "TP1")

                elif pos["tp1_hit"]:
                    self._smart_trail(pos, cl, hi, lo, kline)

            # ═══════════════════════════════════════════════
            #  Закрытие
            # ═══════════════════════════════════════════════

            if exit_price and reason:
                return self._close_position(pair, exit_price, reason)

            return None

    # ══════════════════════════════════════════════════════════
    #  SMART TRAILING
    # ══════════════════════════════════════════════════════════

    def _smart_trail(self, pos: dict, close: float,
                     high: float, low: float, kline: Kline) -> None:
        """
        Smart adaptive trailing — многоуровневое сопровождение.

        Ключевые механики:
        1. STAIR-STEP TRAILING — SL подтягивается ступеньками (каждые 1R),
           не каждую свечу. Это защищает от шума.
        2. PROFIT LOCK — после достижения X% прибыли, SL гарантирует
           минимум Y% прибыли (не отдаём всё обратно).
        3. MOMENTUM DETECTION — сильная свеча в нашу сторону = жёстче trail,
           свеча против = не трогаем (даём пространство).
        4. ZONE-BASED TRAIL — разные множители для разных зон прибыли.
        """
        atr_val = pos.get("atr", 0)
        if atr_val <= 0:
            return

        entry = pos["entry"]
        side = pos["side"]

        # Текущий PnL в единицах risk (R)
        initial_risk = abs(entry - pos["initial_sl"])
        if initial_risk <= 0:
            initial_risk = atr_val
        if side == "long":
            current_r = (close - entry) / initial_risk
        else:
            current_r = (entry - close) / initial_risk

        # ── 1. PROFIT LOCK — не отдаём больше 50% от достигнутого максимума ──
        max_r = pos.get("_max_r", 0)
        if current_r > max_r:
            pos["_max_r"] = current_r
            max_r = current_r

        # Если были на +3R, не отдаём ниже +1.5R
        if max_r >= 3.0:
            lock_r = max_r * 0.5
            if side == "long":
                lock_sl = entry + initial_risk * lock_r
                if lock_sl > pos["trail_sl"]:
                    pos["trail_sl"] = lock_sl
            else:
                lock_sl = entry - initial_risk * lock_r
                if lock_sl < pos["trail_sl"]:
                    pos["trail_sl"] = lock_sl
        # Если были на +2R, не отдаём ниже +0.8R
        elif max_r >= 2.0:
            lock_r = max_r * 0.4
            if side == "long":
                lock_sl = entry + initial_risk * lock_r
                if lock_sl > pos["trail_sl"]:
                    pos["trail_sl"] = lock_sl
            else:
                lock_sl = entry - initial_risk * lock_r
                if lock_sl < pos["trail_sl"]:
                    pos["trail_sl"] = lock_sl

        # ── 2. ZONE-BASED ATR TRAIL — разные множители по зонам ──
        if pos["tp2_hit"]:
            # После TP2 — агрессивный trail
            base_mult = 1.0
        elif current_r > 2.0:
            # Хорошая прибыль — начинаем затягивать
            base_mult = 1.3
        elif current_r > 1.0:
            # Умеренная прибыль
            base_mult = 1.6
        else:
            # Только после TP1, прибыль небольшая
            base_mult = self.config.get("trail_atr_mult", 2.0)

        # ── 3. MOMENTUM DETECTION — адаптация к свече ──
        body = kline.close - kline.open
        abs_body = abs(body)
        candle_range = kline.high - kline.low
        body_ratio = abs_body / candle_range if candle_range > 0 else 0

        # Свеча В нашу сторону + сильная = затягиваем
        momentum_with_us = (side == "long" and body > 0) or \
                           (side == "short" and body < 0)

        if momentum_with_us and body_ratio > 0.65 and abs_body > atr_val * 0.6:
            base_mult *= 0.75  # затягиваем на 25%
        # Свеча ПРОТИВ нас + сильная = не трогаем trail (даём пространство)
        elif not momentum_with_us and abs_body > atr_val * 0.5:
            return  # пропускаем обновление trail — не паникуем на одной свече

        # ── 4. STAIR-STEP — подтягиваем ступеньками, не каждый тик ──
        trail_dist = atr_val * base_mult

        if side == "long":
            new_sl = close - trail_dist
            # Trail только вверх + минимальный шаг 0.3 ATR
            min_step = atr_val * 0.3
            if new_sl > pos["trail_sl"] + min_step:
                pos["trail_sl"] = new_sl
        else:
            new_sl = close + trail_dist
            min_step = atr_val * 0.3
            if new_sl < pos["trail_sl"] - min_step:
                pos["trail_sl"] = new_sl

    # ══════════════════════════════════════════════════════════
    #  BREAKEVEN
    # ══════════════════════════════════════════════════════════

    def _set_breakeven(self, pos: dict) -> None:
        """Переставить SL на безубыток + мин.профит"""
        entry = pos["entry"]
        fee_pct = 0.0008  # 0.04% × 2 (round-trip)

        if pos["side"] == "long":
            be = entry * (1 + fee_pct + 0.001)
            pos["trail_sl"] = max(pos["trail_sl"], be)
        else:
            be = entry * (1 - fee_pct - 0.001)
            pos["trail_sl"] = min(pos["trail_sl"], be)

        pos["breakeven_set"] = True
        log.info(f"[{pos['pair']}] BREAKEVEN set: SL -> {pos['trail_sl']:.6g}")

    # ══════════════════════════════════════════════════════════
    #  DYNAMIC TP
    # ══════════════════════════════════════════════════════════

    def _try_extend_tp(self, pos: dict, kline: Kline) -> None:
        """
        Расширить TP3 если momentum сильный на TP2.
        Логика: цена дошла до TP2 с сильной свечой = тренд сильный,
        можем подождать TP3 дальше.
        """
        if pos["tp3_extended"]:
            return

        atr_val = pos.get("atr", 0)
        if atr_val <= 0:
            return

        # Проверяем momentum: большая свеча + направление правильное
        body = kline.close - kline.open
        if pos["side"] == "long" and body > atr_val * 0.5:
            # Расширяем TP3 на 50%
            old_tp3 = pos["tp3"]
            extra = (pos["tp3"] - pos["entry"]) * 0.5
            pos["tp3"] = pos["tp3"] + extra
            pos["tp3_extended"] = True
            log.info(f"[{pos['pair']}] TP3 extended: {old_tp3:.6g} -> {pos['tp3']:.6g} (momentum)")

        elif pos["side"] == "short" and body < -atr_val * 0.5:
            old_tp3 = pos["tp3"]
            extra = (pos["entry"] - pos["tp3"]) * 0.5
            pos["tp3"] = pos["tp3"] - extra
            pos["tp3_extended"] = True
            log.info(f"[{pos['pair']}] TP3 extended: {old_tp3:.6g} -> {pos['tp3']:.6g} (momentum)")

    # ══════════════════════════════════════════════════════════
    #  POSITION AGING
    # ══════════════════════════════════════════════════════════

    def _check_aging(self, pos: dict) -> None:
        """
        Если позиция слишком долго в рынке — подтягиваем SL.
        Логика: хорошая сделка не должна висеть бесконечно.
        """
        age_hours = (time.time() - pos["open_time"]) / 3600

        # После N часов начинаем подтягивать
        if age_hours > self._age_tighten_after_hours and not pos["trail_tightened"]:
            atr_val = pos.get("atr", 0)
            if atr_val <= 0:
                return

            entry = pos["entry"]
            if pos["side"] == "long":
                # Подтягиваем SL минимум до entry - 0.5*ATR
                tighter_sl = entry - atr_val * 0.5
                if tighter_sl > pos["trail_sl"]:
                    pos["trail_sl"] = tighter_sl
                    pos["trail_tightened"] = True
                    log.info(f"[{pos['pair']}] AGING: tightened SL to {tighter_sl:.6g} "
                             f"after {age_hours:.1f}h")
            else:
                tighter_sl = entry + atr_val * 0.5
                if tighter_sl < pos["trail_sl"]:
                    pos["trail_sl"] = tighter_sl
                    pos["trail_tightened"] = True
                    log.info(f"[{pos['pair']}] AGING: tightened SL to {tighter_sl:.6g} "
                             f"after {age_hours:.1f}h")

    # ══════════════════════════════════════════════════════════
    #  EMERGENCY EXIT
    # ══════════════════════════════════════════════════════════

    def _check_emergency(self, pos: dict, derivatives_data: dict = None) -> str | None:
        """
        Проверка экстренных условий для выхода.

        Условия:
        1. Каскад ликвидаций против позиции
        2. Позиция висит дольше max_age_hours
        3. PnL упал ниже -max_loss (защита от чёрного лебедя)
        """
        # 1. Каскад ликвидаций
        if derivatives_data:
            liq_info = derivatives_data.get("liquidations", {})
            if liq_info.get("cascade_risk"):
                cascade_dir = liq_info.get("cascade_direction")
                # Каскад вниз + мы в лонге = закрываем
                if cascade_dir == "down" and pos["side"] == "long":
                    return "EMERGENCY_LIQ_CASCADE"
                # Каскад вверх + мы в шорте = закрываем
                elif cascade_dir == "up" and pos["side"] == "short":
                    return "EMERGENCY_LIQ_CASCADE"

        # 2. Максимальный возраст
        age_hours = (time.time() - pos["open_time"]) / 3600
        if age_hours > self._max_age_hours:
            return "MAX_AGE"

        # 3. Экстремальная просадка (> 10% с учётом плеча)
        leverage = self.config.get("leverage", 5)
        pnl_with_lev = pos["pnl_pct"] * leverage
        if pnl_with_lev < -50:  # -50% от маржи
            return "EMERGENCY_MAX_LOSS"

        return None

    # ══════════════════════════════════════════════════════════
    #  PARTIAL CLOSE
    # ══════════════════════════════════════════════════════════

    def _partial_close(self, pos: dict, pct: float, reason: str) -> None:
        """Частичная фиксация"""
        close_qty = pos["qty"] * pct

        if not self.paper_mode and close_qty > 0:
            try:
                side = "SELL" if pos["side"] == "long" else "BUY"
                self.exchange.place_order(pos["pair"], side, "MARKET",
                                          close_qty, reduce_only=True)
            except Exception as e:
                log.error(f"[{pos['pair']}] Partial close failed: {e}")
                return

        pos["qty"] = pos["qty"] * (1 - pct)
        pos["partial_closes"].append({
            "reason": reason,
            "pct": pct,
            "qty": close_qty,
            "pnl_pct": pos["pnl_pct"],
            "ts": time.time(),
        })

        log.info(f"[{pos['pair']}] {reason}: fixed {pct*100:.0f}% "
                 f"(qty={close_qty:.6g}) | remaining={pos['qty']:.6g}")

        # Сохраняем состояние после partial close (чтобы не терять при краше)
        self.save_to_disk()

    # ══════════════════════════════════════════════════════════
    #  CLOSE POSITION
    # ══════════════════════════════════════════════════════════

    def _close_position(self, pair: str, exit_price: float, reason: str) -> dict:
        """Полное закрытие позиции с полным журналированием"""
        pos = self.positions.pop(pair)
        entry = pos["entry"]
        side = pos["side"]

        # PnL
        if side == "long":
            pnl_pct = (exit_price - entry) / entry * 100
        else:
            pnl_pct = (entry - exit_price) / entry * 100

        leverage = self.config.get("leverage", 5)
        pnl_leveraged = round(pnl_pct * leverage, 2)

        # Комиссия round-trip: 0.04% open + 0.04% close = 0.08% от notional
        # В % от маржи: 0.08% * leverage (т.к. notional = margin * leverage)
        # При leverage=5: fee = 0.4% от маржи (в %-пунктах)
        fee_margin_pct = 0.08 * leverage  # = 0.4 при lev=5
        pnl_net = round(pnl_leveraged - fee_margin_pct, 2)

        # R-multiple (сколько "рисков" заработали)
        initial_risk = abs(entry - pos["initial_sl"])
        r_mult = 0.0
        if initial_risk > 0:
            if side == "long":
                r_mult = (exit_price - entry) / initial_risk
            else:
                r_mult = (entry - exit_price) / initial_risk

        # Реальное закрытие
        if not self.paper_mode and pos["qty"] > 0:
            try:
                close_side = "SELL" if side == "long" else "BUY"
                self.exchange.place_order(pair, close_side, "MARKET",
                                          pos["qty"], reduce_only=True)
            except Exception as e:
                log.error(f"[{pair}] Close order failed: {e}")

        # Длительность
        duration = time.time() - pos["open_time"]
        duration_str = f"{int(duration//3600)}h{int((duration%3600)//60)}m"

        # Статистика
        self.stats["total_trades"] += 1
        self.stats["total_pnl"] += pnl_net

        if pnl_net > 0:
            self.stats["wins"] += 1
            self.stats["consecutive_wins"] += 1
            self.stats["consecutive_losses"] = 0
            self.stats["max_consec_wins"] = max(
                self.stats["max_consec_wins"], self.stats["consecutive_wins"])
        else:
            self.stats["losses"] += 1
            self.stats["consecutive_losses"] += 1
            self.stats["consecutive_wins"] = 0
            self.stats["max_consec_losses"] = max(
                self.stats["max_consec_losses"], self.stats["consecutive_losses"])

        self.stats["best_trade"] = max(self.stats["best_trade"], pnl_net)
        self.stats["worst_trade"] = min(self.stats["worst_trade"], pnl_net)

        # Drawdown tracking
        self.stats["peak_pnl"] = max(self.stats["peak_pnl"], self.stats["total_pnl"])
        dd = self.stats["peak_pnl"] - self.stats["total_pnl"]
        self.stats["max_drawdown"] = max(self.stats["max_drawdown"], dd)

        # Trade journal entry
        trade_record = {
            "pair": pair,
            "side": side,
            "entry": entry,
            "exit": exit_price,
            "qty": pos["qty"],  # фактический остаток после partial closes
            "initial_qty": pos["initial_qty"],
            "pnl_pct": pnl_net,
            "pnl_raw_pct": round(pnl_pct, 4),
            "r_multiple": round(r_mult, 2),
            "reason": reason,
            "strategy": pos["strategy"],
            "regime": pos.get("regime", ""),
            "score": pos.get("score", 0),
            "duration": duration_str,
            "duration_sec": int(duration),
            "tp1_hit": pos["tp1_hit"],
            "tp2_hit": pos["tp2_hit"],
            "tp3_extended": pos["tp3_extended"],
            "max_pnl_pct": round(pos["max_pnl_pct"], 2),
            "min_pnl_pct": round(pos["min_pnl_pct"], 2),
            "partial_closes": pos["partial_closes"],
            "open_time": pos["open_time"],
            "close_time": time.time(),
            "is_paper": pos["is_paper"],
            "reasons": pos.get("reasons", []),
        }

        self.trade_journal.append(trade_record)
        if len(self.trade_journal) > self._max_journal:
            self.trade_journal = self.trade_journal[-self._max_journal:]

        # Сохраняем на диск после каждой сделки
        self.save_to_disk()

        log.info(f"CLOSE {side.upper()} {pair} @ {exit_price:.6g} | "
                 f"PnL={pnl_net:+.2f}% (R={r_mult:+.1f}) | "
                 f"reason={reason} | duration={duration_str} | "
                 f"strategy={pos['strategy']}")

        return trade_record

    # ══════════════════════════════════════════════════════════
    #  FORCE CLOSE (internal or emergency)
    # ══════════════════════════════════════════════════════════

    def force_close(self, pair: str, price: float, reason: str = "MANUAL") -> Optional[dict]:
        """Принудительное закрытие позиции"""
        with self._lock:
            if pair not in self.positions:
                return None
            return self._close_position(pair, price, reason)

    def sync_live_positions(self) -> None:
        """Синхронизация позиций с биржей в прямом эфире"""
        if self.paper_mode:
            return
            
        try:
            live_pos = self.exchange.get_positions()
            live_map = {p.pair: p for p in live_pos}
            
            with self._lock:
                for pair, pos in list(self.positions.items()):
                    if pair in live_map:
                        p = live_map[pair]
                        if pos["entry"] == 0 or not pos.get("entry_synced"):
                            pos["entry"] = p.entry_price
                            pos["entry_synced"] = True
                        del live_map[pair]
                    else:
                        # Позиция закрыта на бирже
                        log.warning(f"[{pair}] Position missing on exchange. Closing locally.")
                        try:
                            cl = self.exchange.get_price(pair)
                        except Exception:
                            cl = pos["entry"]
                        self.force_close(pair, cl, "CLOSED_ON_EXCHANGE")
                
                # Принимаем (adopt) позиции, которые есть на бирже, но нет у бота
                for pair, p in live_map.items():
                    log.info(f"[{pair}] Found new position on exchange. Adopting it smartly.")
                    
                    # Динамически вычисляем ATR как 1.5% от цены входа
                    default_atr = p.entry_price * 0.015 
                    
                    if p.side == "long":
                        sl = p.entry_price - default_atr * self.config.get("sl_mult", 1.5)
                        tp1 = p.entry_price + default_atr * self.config.get("tp1_mult", 1.0)
                        tp2 = p.entry_price + default_atr * self.config.get("tp2_mult", 2.0)
                        tp3 = p.entry_price + default_atr * self.config.get("tp3_mult", 3.0)
                    else:
                        sl = p.entry_price + default_atr * self.config.get("sl_mult", 1.5)
                        tp1 = p.entry_price - default_atr * self.config.get("tp1_mult", 1.0)
                        tp2 = p.entry_price - default_atr * self.config.get("tp2_mult", 2.0)
                        tp3 = p.entry_price - default_atr * self.config.get("tp3_mult", 3.0)

                    self.positions[pair] = {
                        "pair": pair,
                        "side": p.side,
                        "entry": p.entry_price,
                        "qty": p.qty,
                        "initial_qty": p.qty,
                        "sl": sl,
                        "initial_sl": sl,
                        "trail_sl": sl,
                        "tp1": tp1,
                        "tp2": tp2,
                        "tp3": tp3,
                        "original_tp3": tp3,
                        "tp1_hit": False,
                        "tp2_hit": False,
                        "tp3_extended": False,
                        "strategy": "EXTERNAL_ADOPTED",
                        "regime": "UNKNOWN",
                        "score": 100,
                        "reasons": ["Adopted from Exchange"],
                        "atr": default_atr,
                        "pnl": 0.0,
                        "pnl_pct": 0.0,
                        "unrealized_pnl_usdt": p.unrealized_pnl,
                        "max_pnl_pct": 0.0,
                        "min_pnl_pct": 0.0,
                        "open_time": time.time(),
                        "last_update": time.time(),
                        "is_paper": False,
                        "breakeven_set": False,
                        "partial_closes": [],
                        "trail_tightened": False,
                        "high_since_entry": p.entry_price,
                        "low_since_entry": p.entry_price,
                        "entry_synced": True,
                    }
        except Exception as e:
            log.error(f"Failed to sync live positions: {e}")

    def force_close_all(self, get_price_fn) -> list[dict]:
        """Закрыть все позиции (например при остановке бота)"""
        results = []
        with self._lock:
            pairs = list(self.positions.keys())
        for pair in pairs:
            price = get_price_fn(pair)
            if price > 0:
                r = self.force_close(pair, price, "BOT_STOP")
                if r:
                    results.append(r)
        return results

    # ══════════════════════════════════════════════════════════
    #  PUBLIC API
    # ══════════════════════════════════════════════════════════

    def get_open_positions(self) -> dict[str, dict]:
        """Все открытые позиции"""
        with self._lock:
            return dict(self.positions)

    def count(self) -> int:
        """Количество открытых позиций"""
        with self._lock:
            return len(self.positions)

    def get_position(self, pair: str) -> Optional[dict]:
        """Получить одну позицию"""
        with self._lock:
            return self.positions.get(pair)

    def get_total_unrealized_pnl(self) -> float:
        """Суммарный нереализованный PnL всех позиций"""
        with self._lock:
            return sum(p.get("unrealized_pnl_usdt", 0) for p in self.positions.values())

    def get_stats(self) -> dict:
        """Полная статистика торговли"""
        total = self.stats["total_trades"]
        wins = self.stats["wins"]

        avg_win = 0.0
        avg_loss = 0.0
        if self.trade_journal:
            win_trades = [t["pnl_pct"] for t in self.trade_journal if t["pnl_pct"] > 0]
            loss_trades = [t["pnl_pct"] for t in self.trade_journal if t["pnl_pct"] <= 0]
            avg_win = sum(win_trades) / len(win_trades) if win_trades else 0
            avg_loss = sum(loss_trades) / len(loss_trades) if loss_trades else 0

        # Profit factor
        gross_profit = sum(t["pnl_pct"] for t in self.trade_journal if t["pnl_pct"] > 0)
        gross_loss = abs(sum(t["pnl_pct"] for t in self.trade_journal if t["pnl_pct"] < 0))
        profit_factor = gross_profit / gross_loss if gross_loss > 0 else 999

        # Strategy breakdown
        strategy_stats = {}
        for t in self.trade_journal:
            s = t["strategy"]
            if s not in strategy_stats:
                strategy_stats[s] = {"trades": 0, "wins": 0, "pnl": 0}
            strategy_stats[s]["trades"] += 1
            strategy_stats[s]["pnl"] += t["pnl_pct"]
            if t["pnl_pct"] > 0:
                strategy_stats[s]["wins"] += 1

        for s in strategy_stats:
            st = strategy_stats[s]
            st["winrate"] = round(st["wins"] / st["trades"] * 100, 1) if st["trades"] > 0 else 0
            st["pnl"] = round(st["pnl"], 2)

        return {
            **self.stats,
            "winrate": round(wins / total * 100, 1) if total > 0 else 0.0,
            "avg_win": round(avg_win, 2),
            "avg_loss": round(avg_loss, 2),
            "profit_factor": round(profit_factor, 2),
            "open_positions": self.count(),
            "unrealized_pnl": round(self.get_total_unrealized_pnl(), 2),
            "strategy_breakdown": strategy_stats,
        }

    def get_recent_trades(self, limit: int = 20) -> list[dict]:
        """Последние закрытые сделки"""
        return self.trade_journal[-limit:]

    # ══════════════════════════════════════════════════════════
    #  PERSISTENCE — сохранение на диск
    # ══════════════════════════════════════════════════════════

    def _load_saved_data(self) -> None:
        """Загрузить сохранённые сделки и статистику"""
        try:
            if os.path.exists(self._journal_path):
                with open(self._journal_path, "r", encoding="utf-8") as f:
                    self.trade_journal = json.load(f)
                log.info(f"Loaded {len(self.trade_journal)} trades from disk")
        except Exception as e:
            log.warning(f"Cannot load trade journal: {e}")

        try:
            if os.path.exists(self._stats_path):
                with open(self._stats_path, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                self.stats.update(saved)
                log.info(f"Loaded stats: {self.stats['total_trades']} trades, "
                         f"PnL={self.stats['total_pnl']:+.2f}%")
        except Exception as e:
            log.warning(f"Cannot load stats: {e}")

    def save_to_disk(self) -> None:
        """Сохранить сделки и статистику на диск"""
        try:
            with open(self._journal_path, "w", encoding="utf-8") as f:
                json.dump(self.trade_journal, f, ensure_ascii=False, indent=1)
        except Exception as e:
            log.error(f"Cannot save trade journal: {e}")

        try:
            with open(self._stats_path, "w", encoding="utf-8") as f:
                json.dump(self.stats, f, ensure_ascii=False, indent=2)
        except Exception as e:
            log.error(f"Cannot save stats: {e}")
