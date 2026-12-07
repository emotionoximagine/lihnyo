"""
VORTEX — Technical Indicators
Все индикаторы работают с list[Kline] из exchanges/base.py
"""

from exchanges.base import Kline


def ema(klines: list[Kline], period: int, source: str = "close") -> list[float]:
    """Exponential Moving Average"""
    values = [getattr(k, source) for k in klines]
    if len(values) < period:
        return [values[-1]] * len(values) if values else []
    mult = 2.0 / (period + 1)
    result = [0.0] * len(values)
    result[period - 1] = sum(values[:period]) / period
    for i in range(period, len(values)):
        result[i] = values[i] * mult + result[i - 1] * (1 - mult)
    for i in range(period - 1):
        result[i] = result[period - 1]
    return result


def sma(klines: list[Kline], period: int, source: str = "close") -> list[float]:
    """Simple Moving Average"""
    values = [getattr(k, source) for k in klines]
    result = []
    for i in range(len(values)):
        if i < period - 1:
            result.append(sum(values[:i + 1]) / (i + 1))
        else:
            result.append(sum(values[i - period + 1:i + 1]) / period)
    return result


def rsi(klines: list[Kline], period: int = 14) -> list[float]:
    """Relative Strength Index"""
    closes = [k.close for k in klines]
    if len(closes) < period + 1:
        return [50.0] * len(closes)

    result = [50.0] * len(closes)
    gains = []
    losses = []

    for i in range(1, len(closes)):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0))
        losses.append(max(-diff, 0))

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        if avg_loss == 0:
            result[i + 1] = 100.0
        else:
            rs = avg_gain / avg_loss
            result[i + 1] = 100.0 - 100.0 / (1.0 + rs)

    return result


def atr(klines: list[Kline], period: int = 14) -> list[float]:
    """Average True Range"""
    if len(klines) < 2:
        return [0.0] * len(klines)

    trs = [klines[0].high - klines[0].low]
    for i in range(1, len(klines)):
        h, l, pc = klines[i].high, klines[i].low, klines[i - 1].close
        tr = max(h - l, abs(h - pc), abs(l - pc))
        trs.append(tr)

    result = [0.0] * len(klines)
    if len(trs) >= period:
        result[period - 1] = sum(trs[:period]) / period
        for i in range(period, len(trs)):
            result[i] = (result[i - 1] * (period - 1) + trs[i]) / period
        for i in range(period - 1):
            result[i] = result[period - 1]
    else:
        avg = sum(trs) / len(trs)
        result = [avg] * len(klines)

    return result


def atr_percent(klines: list[Kline], period: int = 14) -> list[float]:
    """ATR как процент от цены"""
    atr_vals = atr(klines, period)
    return [a / max(k.close, 1e-9) * 100.0 for a, k in zip(atr_vals, klines)]


def adx(klines: list[Kline], period: int = 14) -> list[float]:
    """Average Directional Index — сила тренда"""
    if len(klines) < period * 2:
        return [0.0] * len(klines)

    plus_dm = []
    minus_dm = []
    trs = []

    for i in range(1, len(klines)):
        h, l = klines[i].high, klines[i].low
        ph, pl = klines[i - 1].high, klines[i - 1].low
        pc = klines[i - 1].close

        up = h - ph
        down = pl - l
        plus_dm.append(up if up > down and up > 0 else 0.0)
        minus_dm.append(down if down > up and down > 0 else 0.0)
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))

    # Smoothed
    sm_plus = sum(plus_dm[:period])
    sm_minus = sum(minus_dm[:period])
    sm_tr = sum(trs[:period])

    dx_vals = []

    for i in range(period, len(plus_dm)):
        sm_plus = sm_plus - sm_plus / period + plus_dm[i]
        sm_minus = sm_minus - sm_minus / period + minus_dm[i]
        sm_tr = sm_tr - sm_tr / period + trs[i]

        if sm_tr == 0:
            dx_vals.append(0.0)
            continue

        plus_di = 100 * sm_plus / sm_tr
        minus_di = 100 * sm_minus / sm_tr
        di_sum = plus_di + minus_di
        dx = 100 * abs(plus_di - minus_di) / di_sum if di_sum > 0 else 0.0
        dx_vals.append(dx)

    result = [0.0] * len(klines)
    if len(dx_vals) >= period:
        adx_val = sum(dx_vals[:period]) / period
        start_idx = period * 2
        if start_idx < len(klines):
            result[start_idx] = adx_val
        for i in range(1, len(dx_vals) - period):
            idx = start_idx + i
            if idx < len(klines):
                adx_val = (adx_val * (period - 1) + dx_vals[period + i]) / period
                result[idx] = adx_val
        # Fill forward
        last_val = result[min(start_idx, len(result) - 1)]
        for i in range(len(result)):
            if result[i] == 0.0 and i > start_idx:
                result[i] = last_val
            elif result[i] > 0:
                last_val = result[i]

    return result


def bollinger_bands(klines: list[Kline], period: int = 20,
                    std_mult: float = 2.0) -> tuple[list[float], list[float], list[float]]:
    """Bollinger Bands → (upper, middle, lower)"""
    closes = [k.close for k in klines]
    middle = sma(klines, period)
    upper = []
    lower = []

    for i in range(len(closes)):
        if i < period - 1:
            window = closes[:i + 1]
        else:
            window = closes[i - period + 1:i + 1]
        avg = sum(window) / len(window)
        variance = sum((x - avg) ** 2 for x in window) / len(window)
        std = variance ** 0.5
        upper.append(middle[i] + std_mult * std)
        lower.append(middle[i] - std_mult * std)

    return upper, middle, lower


def bb_width(klines: list[Kline], period: int = 20, std_mult: float = 2.0) -> list[float]:
    """Bollinger Band Width — ширина полос (для определения сжатия)"""
    upper, middle, lower = bollinger_bands(klines, period, std_mult)
    return [(u - l) / m if m > 0 else 0.0 for u, m, l in zip(upper, middle, lower)]


def macd(klines: list[Kline], fast: int = 12, slow: int = 26,
         signal: int = 9) -> tuple[list[float], list[float], list[float]]:
    """MACD → (macd_line, signal_line, histogram)"""
    ema_fast = ema(klines, fast)
    ema_slow = ema(klines, slow)
    macd_line = [f - s for f, s in zip(ema_fast, ema_slow)]

    # Signal line = EMA of MACD line
    mult = 2.0 / (signal + 1)
    sig_line = [0.0] * len(macd_line)
    if len(macd_line) >= signal:
        sig_line[signal - 1] = sum(macd_line[:signal]) / signal
        for i in range(signal, len(macd_line)):
            sig_line[i] = macd_line[i] * mult + sig_line[i - 1] * (1 - mult)

    histogram = [m - s for m, s in zip(macd_line, sig_line)]
    return macd_line, sig_line, histogram


def vwap(klines: list[Kline]) -> list[float]:
    """Volume Weighted Average Price"""
    cum_vol = 0.0
    cum_tp_vol = 0.0
    result = []
    for k in klines:
        tp = (k.high + k.low + k.close) / 3.0
        cum_vol += k.volume
        cum_tp_vol += tp * k.volume
        result.append(cum_tp_vol / cum_vol if cum_vol > 0 else tp)
    return result


def volume_sma(klines: list[Kline], period: int = 20) -> list[float]:
    """SMA объёма"""
    vols = [k.volume for k in klines]
    result = []
    for i in range(len(vols)):
        if i < period - 1:
            result.append(sum(vols[:i + 1]) / (i + 1))
        else:
            result.append(sum(vols[i - period + 1:i + 1]) / period)
    return result


def volume_ratio(klines: list[Kline], period: int = 20) -> list[float]:
    """Текущий объём / средний объём"""
    avg = volume_sma(klines, period)
    return [k.volume / a if a > 0 else 1.0 for k, a in zip(klines, avg)]


def stoch_rsi(klines: list[Kline], rsi_period: int = 14,
              stoch_period: int = 14, k_smooth: int = 3) -> tuple[list[float], list[float]]:
    """Stochastic RSI → (k_line, d_line)"""
    rsi_vals = rsi(klines, rsi_period)

    stoch_k = []
    for i in range(len(rsi_vals)):
        window = rsi_vals[max(0, i - stoch_period + 1):i + 1]
        lo = min(window)
        hi = max(window)
        if hi == lo:
            stoch_k.append(50.0)
        else:
            stoch_k.append((rsi_vals[i] - lo) / (hi - lo) * 100.0)

    # Smooth K
    k_line = []
    for i in range(len(stoch_k)):
        window = stoch_k[max(0, i - k_smooth + 1):i + 1]
        k_line.append(sum(window) / len(window))

    # D line = SMA of K
    d_line = []
    for i in range(len(k_line)):
        window = k_line[max(0, i - k_smooth + 1):i + 1]
        d_line.append(sum(window) / len(window))

    return k_line, d_line


def higher_highs_lower_lows(klines: list[Kline], lookback: int = 5) -> dict:
    """
    Определяет структуру рынка: HH/HL (бычья) или LH/LL (медвежья)
    Возвращает: {"structure": "bullish"/"bearish"/"neutral", "hh": int, "ll": int}
    """
    if len(klines) < lookback * 3:
        return {"structure": "neutral", "hh": 0, "ll": 0, "hl": 0, "lh": 0}

    # Находим локальные экстремумы
    highs = []
    lows = []
    for i in range(lookback, len(klines) - lookback):
        is_high = all(klines[i].high >= klines[i + j].high for j in range(-lookback, lookback + 1) if j != 0)
        is_low = all(klines[i].low <= klines[i + j].low for j in range(-lookback, lookback + 1) if j != 0)
        if is_high:
            highs.append(klines[i].high)
        if is_low:
            lows.append(klines[i].low)

    hh, lh, hl, ll = 0, 0, 0, 0
    for i in range(1, len(highs)):
        if highs[i] > highs[i - 1]:
            hh += 1
        else:
            lh += 1
    for i in range(1, len(lows)):
        if lows[i] > lows[i - 1]:
            hl += 1
        else:
            ll += 1

    bull = hh + hl
    bear = lh + ll
    if bull > bear + 1:
        structure = "bullish"
    elif bear > bull + 1:
        structure = "bearish"
    else:
        structure = "neutral"

    return {"structure": structure, "hh": hh, "ll": ll, "hl": hl, "lh": lh}


def support_resistance(klines: list[Kline], lookback: int = 5,
                       merge_pct: float = 0.5) -> dict:
    """
    Определяет уровни поддержки и сопротивления
    merge_pct — объединяем уровни ближе чем X%
    Возвращает: {"support": [float], "resistance": [float]}
    """
    if len(klines) < lookback * 2 + 1:
        return {"support": [], "resistance": []}

    supports = []
    resistances = []

    for i in range(lookback, len(klines) - lookback):
        is_high = all(klines[i].high >= klines[j].high
                      for j in range(i - lookback, i + lookback + 1) if j != i)
        is_low = all(klines[i].low <= klines[j].low
                     for j in range(i - lookback, i + lookback + 1) if j != i)
        if is_high:
            resistances.append(klines[i].high)
        if is_low:
            supports.append(klines[i].low)

    # Merge close levels
    def _merge(levels):
        if not levels:
            return []
        levels.sort()
        merged = [levels[0]]
        for lv in levels[1:]:
            if abs(lv - merged[-1]) / merged[-1] * 100 < merge_pct:
                merged[-1] = (merged[-1] + lv) / 2
            else:
                merged.append(lv)
        return merged

    return {"support": _merge(supports), "resistance": _merge(resistances)}


def delta_volume(klines: list[Kline]) -> list[float]:
    """
    Приблизительная дельта объёма (buy - sell) на основе свечей.
    Если close > open — бычья свеча, объём считается покупательным.
    """
    result = []
    for k in klines:
        if k.close >= k.open:
            buy_pct = 0.5 + 0.5 * (k.close - k.open) / max(k.high - k.low, 1e-9)
        else:
            buy_pct = 0.5 - 0.5 * (k.open - k.close) / max(k.high - k.low, 1e-9)
        buy_vol = k.volume * buy_pct
        sell_vol = k.volume * (1 - buy_pct)
        result.append(buy_vol - sell_vol)
    return result


def cumulative_delta(klines: list[Kline]) -> list[float]:
    """Кумулятивная дельта объёма"""
    deltas = delta_volume(klines)
    result = []
    total = 0.0
    for d in deltas:
        total += d
        result.append(total)
    return result


# ═══════════════════════════════════════════════════════════════
# ADVANCED INDICATORS — Smart Money, Volume Profile, Structure
# ═══════════════════════════════════════════════════════════════


def obv(klines: list[Kline]) -> list[float]:
    """On Balance Volume — кумулятивный объём по направлению"""
    result = [0.0]
    for i in range(1, len(klines)):
        if klines[i].close > klines[i-1].close:
            result.append(result[-1] + klines[i].volume)
        elif klines[i].close < klines[i-1].close:
            result.append(result[-1] - klines[i].volume)
        else:
            result.append(result[-1])
    return result


def cmf(klines: list[Kline], period: int = 20) -> list[float]:
    """
    Chaikin Money Flow — давление покупателей/продавцов.
    > 0 = покупатели, < 0 = продавцы.
    """
    result = []
    for i in range(len(klines)):
        start = max(0, i - period + 1)
        window = klines[start:i+1]
        num = 0.0
        den = 0.0
        for k in window:
            hl = k.high - k.low
            if hl > 0:
                mfm = ((k.close - k.low) - (k.high - k.close)) / hl
            else:
                mfm = 0.0
            num += mfm * k.volume
            den += k.volume
        result.append(num / den if den > 0 else 0.0)
    return result


def mfi(klines: list[Kline], period: int = 14) -> list[float]:
    """Money Flow Index — RSI с объёмом. 0-100."""
    if len(klines) < period + 1:
        return [50.0] * len(klines)
    result = [50.0] * len(klines)
    for i in range(period, len(klines)):
        pos_flow = 0.0
        neg_flow = 0.0
        for j in range(i - period + 1, i + 1):
            tp = (klines[j].high + klines[j].low + klines[j].close) / 3
            tp_prev = (klines[j-1].high + klines[j-1].low + klines[j-1].close) / 3
            raw = tp * klines[j].volume
            if tp > tp_prev:
                pos_flow += raw
            else:
                neg_flow += raw
        if neg_flow == 0:
            result[i] = 100.0
        else:
            ratio = pos_flow / neg_flow
            result[i] = 100.0 - 100.0 / (1.0 + ratio)
    return result


def cci(klines: list[Kline], period: int = 20) -> list[float]:
    """Commodity Channel Index"""
    result = [0.0] * len(klines)
    for i in range(period - 1, len(klines)):
        window = klines[i - period + 1:i + 1]
        tps = [(k.high + k.low + k.close) / 3 for k in window]
        avg = sum(tps) / len(tps)
        mad = sum(abs(tp - avg) for tp in tps) / len(tps)
        if mad > 0:
            result[i] = (tps[-1] - avg) / (0.015 * mad)
    return result


def williams_r(klines: list[Kline], period: int = 14) -> list[float]:
    """Williams %R — перекупленность/перепроданность. -100 to 0."""
    result = [-50.0] * len(klines)
    for i in range(period - 1, len(klines)):
        window = klines[i - period + 1:i + 1]
        hi = max(k.high for k in window)
        lo = min(k.low for k in window)
        if hi == lo:
            result[i] = -50.0
        else:
            result[i] = (hi - klines[i].close) / (hi - lo) * -100
    return result


def keltner_channel(klines: list[Kline], ema_period: int = 20,
                    atr_period: int = 14, mult: float = 2.0
                    ) -> tuple[list[float], list[float], list[float]]:
    """Keltner Channel → (upper, middle, lower)"""
    mid = ema(klines, ema_period)
    atr_vals = atr(klines, atr_period)
    upper = [m + a * mult for m, a in zip(mid, atr_vals)]
    lower = [m - a * mult for m, a in zip(mid, atr_vals)]
    return upper, mid, lower


def squeeze_momentum(klines: list[Kline], bb_period: int = 20, bb_mult: float = 2.0,
                     kc_period: int = 20, kc_mult: float = 1.5
                     ) -> tuple[list[bool], list[float]]:
    """
    Squeeze Momentum Indicator (John Carter).
    Returns:
    - squeeze_on: list[bool] — True когда BB внутри KC (сжатие)
    - momentum: list[float] — momentum (положительный=бычий)
    """
    bb_upper, bb_mid, bb_lower = bollinger_bands(klines, bb_period, bb_mult)
    kc_upper, kc_mid, kc_lower = keltner_channel(klines, kc_period, kc_period, kc_mult)

    squeeze_on = [bbu < kcu and bbl > kcl
                  for bbu, bbl, kcu, kcl in zip(bb_upper, bb_lower, kc_upper, kc_lower)]

    # Momentum = линейная регрессия от (close - midline)
    closes = [k.close for k in klines]
    delta = [c - m for c, m in zip(closes, bb_mid)]

    # Простая аппроксимация momentum через SMA delta
    momentum = []
    for i in range(len(delta)):
        window = delta[max(0, i - bb_period + 1):i + 1]
        momentum.append(sum(window) / len(window))

    return squeeze_on, momentum


def supertrend(klines: list[Kline], period: int = 10,
               multiplier: float = 3.0) -> tuple[list[float], list[int]]:
    """
    Supertrend indicator.
    Returns:
    - st_line: list[float] — supertrend line
    - direction: list[int] — 1=bullish (цена выше ST), -1=bearish
    """
    atr_vals = atr(klines, period)
    st_line = [0.0] * len(klines)
    direction = [1] * len(klines)

    upper_band = [0.0] * len(klines)
    lower_band = [0.0] * len(klines)

    for i in range(len(klines)):
        hl2 = (klines[i].high + klines[i].low) / 2
        upper_band[i] = hl2 + multiplier * atr_vals[i]
        lower_band[i] = hl2 - multiplier * atr_vals[i]

    for i in range(1, len(klines)):
        # Upper band
        if upper_band[i] < upper_band[i-1] or klines[i-1].close > upper_band[i-1]:
            pass  # keep current
        else:
            upper_band[i] = upper_band[i-1]

        # Lower band
        if lower_band[i] > lower_band[i-1] or klines[i-1].close < lower_band[i-1]:
            pass
        else:
            lower_band[i] = lower_band[i-1]

        # Direction
        if st_line[i-1] == upper_band[i-1]:
            if klines[i].close > upper_band[i]:
                direction[i] = 1
                st_line[i] = lower_band[i]
            else:
                direction[i] = -1
                st_line[i] = upper_band[i]
        else:
            if klines[i].close < lower_band[i]:
                direction[i] = -1
                st_line[i] = upper_band[i]
            else:
                direction[i] = 1
                st_line[i] = lower_band[i]

    return st_line, direction


def ichimoku(klines: list[Kline], tenkan: int = 9, kijun: int = 26,
             senkou_b: int = 52) -> dict:
    """
    Ichimoku Cloud.
    Returns dict with:
    - tenkan_sen: conversion line
    - kijun_sen: base line
    - senkou_a: leading span A
    - senkou_b: leading span B
    - chikou: lagging span
    """
    def _mid(data, period, idx):
        window = data[max(0, idx - period + 1):idx + 1]
        if not window:
            return 0
        return (max(k.high for k in window) + min(k.low for k in window)) / 2

    n = len(klines)
    tenkan_sen = [_mid(klines, tenkan, i) for i in range(n)]
    kijun_sen = [_mid(klines, kijun, i) for i in range(n)]

    senkou_a_vals = [(t + k) / 2 for t, k in zip(tenkan_sen, kijun_sen)]
    senkou_b_vals = [_mid(klines, senkou_b, i) for i in range(n)]

    chikou = [klines[i].close for i in range(n)]

    return {
        "tenkan_sen": tenkan_sen,
        "kijun_sen": kijun_sen,
        "senkou_a": senkou_a_vals,
        "senkou_b": senkou_b_vals,
        "chikou": chikou,
    }


def pivot_points(klines: list[Kline]) -> dict:
    """
    Pivot Points на основе последней завершённой свечи.
    Returns: {pivot, r1, r2, r3, s1, s2, s3}
    """
    if not klines:
        return {}
    k = klines[-1]
    pivot = (k.high + k.low + k.close) / 3
    r1 = 2 * pivot - k.low
    s1 = 2 * pivot - k.high
    r2 = pivot + (k.high - k.low)
    s2 = pivot - (k.high - k.low)
    r3 = k.high + 2 * (pivot - k.low)
    s3 = k.low - 2 * (k.high - pivot)
    return {"pivot": pivot, "r1": r1, "r2": r2, "r3": r3,
            "s1": s1, "s2": s2, "s3": s3}


def heikin_ashi(klines: list[Kline]) -> list[Kline]:
    """Heikin Ashi свечи — сглаженные, показывают тренд чётче"""
    if not klines:
        return []
    ha = []
    for i, k in enumerate(klines):
        if i == 0:
            ha_close = (k.open + k.high + k.low + k.close) / 4
            ha_open = (k.open + k.close) / 2
        else:
            ha_close = (k.open + k.high + k.low + k.close) / 4
            ha_open = (ha[-1].open + ha[-1].close) / 2
        ha_high = max(k.high, ha_open, ha_close)
        ha_low = min(k.low, ha_open, ha_close)
        ha.append(Kline(ts=k.ts, open=ha_open, high=ha_high,
                        low=ha_low, close=ha_close, volume=k.volume))
    return ha


# ═══════════════════════════════════════════════════════════════
# VOLUME PROFILE — где скопились объёмы (реальные уровни)
# ═══════════════════════════════════════════════════════════════


def volume_profile(klines: list[Kline], bins: int = 50) -> dict:
    """
    Volume Profile — распределение объёма по ценовым уровням.

    Returns:
    - levels: [(price, volume), ...] — отсортировано по объёму
    - poc: float — Point of Control (цена с макс объёмом)
    - vah: float — Value Area High (70% объёма выше этого)
    - val: float — Value Area Low (70% объёма ниже этого)
    - hvn: [float] — High Volume Nodes (зоны поддержки/сопротивления)
    - lvn: [float] — Low Volume Nodes (зоны пробоя)
    """
    if not klines:
        return {"levels": [], "poc": 0, "vah": 0, "val": 0, "hvn": [], "lvn": []}

    lo = min(k.low for k in klines)
    hi = max(k.high for k in klines)
    if hi == lo:
        return {"levels": [(lo, sum(k.volume for k in klines))],
                "poc": lo, "vah": lo, "val": lo, "hvn": [lo], "lvn": []}

    step = (hi - lo) / bins
    profile = [0.0] * bins
    prices = [lo + step * (i + 0.5) for i in range(bins)]

    for k in klines:
        # Распределяем объём свечи по ценовым бинам
        k_lo = k.low
        k_hi = k.high
        k_vol = k.volume
        if k_hi == k_lo:
            idx = min(int((k_lo - lo) / step), bins - 1)
            profile[idx] += k_vol
            continue

        for b in range(bins):
            b_lo = lo + step * b
            b_hi = b_lo + step
            overlap = max(0, min(k_hi, b_hi) - max(k_lo, b_lo))
            pct = overlap / (k_hi - k_lo)
            profile[b] += k_vol * pct

    # POC — Point of Control
    max_vol = max(profile)
    poc_idx = profile.index(max_vol)
    poc = prices[poc_idx]

    # Value Area (70% объёма)
    total_vol = sum(profile)
    target = total_vol * 0.70
    accumulated = profile[poc_idx]
    va_low_idx = poc_idx
    va_high_idx = poc_idx

    while accumulated < target and (va_low_idx > 0 or va_high_idx < bins - 1):
        up_vol = profile[va_high_idx + 1] if va_high_idx < bins - 1 else 0
        down_vol = profile[va_low_idx - 1] if va_low_idx > 0 else 0
        if up_vol >= down_vol and va_high_idx < bins - 1:
            va_high_idx += 1
            accumulated += up_vol
        elif va_low_idx > 0:
            va_low_idx -= 1
            accumulated += down_vol
        else:
            break

    vah = prices[va_high_idx]
    val = prices[va_low_idx]

    # HVN / LVN
    avg_vol = total_vol / bins
    hvn = [prices[i] for i in range(bins) if profile[i] > avg_vol * 1.5]
    lvn = [prices[i] for i in range(bins) if profile[i] < avg_vol * 0.5]

    levels = sorted(zip(prices, profile), key=lambda x: -x[1])

    return {
        "levels": levels,
        "poc": poc,
        "vah": vah,
        "val": val,
        "hvn": hvn,
        "lvn": lvn,
    }


# ═══════════════════════════════════════════════════════════════
# SMART MONEY CONCEPTS — Order Blocks, FVG, BOS/CHoCH
# ═══════════════════════════════════════════════════════════════


def find_swing_points(klines: list[Kline], lookback: int = 5
                      ) -> tuple[list[dict], list[dict]]:
    """
    Находит Swing Highs и Swing Lows.
    Returns: (swing_highs, swing_lows)
    Each: [{"index": int, "price": float, "ts": int}, ...]
    """
    highs = []
    lows = []
    for i in range(lookback, len(klines) - lookback):
        is_high = True
        is_low = True
        for j in range(i - lookback, i + lookback + 1):
            if j == i:
                continue
            if klines[j].high >= klines[i].high:
                is_high = False
            if klines[j].low <= klines[i].low:
                is_low = False
        if is_high:
            highs.append({"index": i, "price": klines[i].high, "ts": klines[i].ts})
        if is_low:
            lows.append({"index": i, "price": klines[i].low, "ts": klines[i].ts})
    return highs, lows


def detect_bos_choch(klines: list[Kline], lookback: int = 5) -> list[dict]:
    """
    Detect Break of Structure (BOS) и Change of Character (CHoCH).

    BOS — пробой в направлении тренда (подтверждение продолжения)
    CHoCH — первый пробой ПРОТИВ тренда (сигнал разворота)

    Returns: [{"type": "BOS"/"CHoCH", "direction": "bullish"/"bearish",
               "price": float, "index": int}, ...]
    """
    swing_highs, swing_lows = find_swing_points(klines, lookback)
    events = []

    if len(swing_highs) < 2 or len(swing_lows) < 2:
        return events

    # Определяем текущий тренд по последним свингам
    # Бычий: Higher High + Higher Low
    # Медвежий: Lower High + Lower Low
    trend = "neutral"
    if len(swing_highs) >= 2 and len(swing_lows) >= 2:
        last_hh = swing_highs[-1]["price"] > swing_highs[-2]["price"]
        last_hl = swing_lows[-1]["price"] > swing_lows[-2]["price"]
        last_lh = swing_highs[-1]["price"] < swing_highs[-2]["price"]
        last_ll = swing_lows[-1]["price"] < swing_lows[-2]["price"]

        if last_hh and last_hl:
            trend = "bullish"
        elif last_lh and last_ll:
            trend = "bearish"

    # Ищем BOS и CHoCH
    for i in range(1, len(swing_highs)):
        sh = swing_highs[i]
        sh_prev = swing_highs[i-1]

        # Бычий BOS: новый HH в бычьем тренде
        if sh["price"] > sh_prev["price"] and trend == "bullish":
            events.append({"type": "BOS", "direction": "bullish",
                           "price": sh["price"], "index": sh["index"]})
        # Медвежий CHoCH: Lower High в бычьем тренде (первый знак разворота)
        elif sh["price"] < sh_prev["price"] and trend == "bullish":
            events.append({"type": "CHoCH", "direction": "bearish",
                           "price": sh["price"], "index": sh["index"]})

    for i in range(1, len(swing_lows)):
        sl = swing_lows[i]
        sl_prev = swing_lows[i-1]

        # Медвежий BOS: новый LL в медвежьем тренде
        if sl["price"] < sl_prev["price"] and trend == "bearish":
            events.append({"type": "BOS", "direction": "bearish",
                           "price": sl["price"], "index": sl["index"]})
        # Бычий CHoCH: Higher Low в медвежьем тренде
        elif sl["price"] > sl_prev["price"] and trend == "bearish":
            events.append({"type": "CHoCH", "direction": "bullish",
                           "price": sl["price"], "index": sl["index"]})

    return events


def find_order_blocks(klines: list[Kline], lookback: int = 5) -> list[dict]:
    """
    Find Order Blocks — зоны где крупный игрок набирал позицию.

    Бычий OB: последняя медвежья свеча перед сильным движением вверх
    Медвежий OB: последняя бычья свеча перед сильным движением вниз

    Returns: [{"type": "bullish"/"bearish", "high": float, "low": float,
               "index": int, "strength": float}, ...]
    """
    if len(klines) < lookback + 3:
        return []

    obs = []
    atr_vals = atr(klines, min(14, len(klines) - 1))

    for i in range(1, len(klines) - 2):
        curr = klines[i]
        next_1 = klines[i + 1]
        next_2 = klines[i + 2] if i + 2 < len(klines) else next_1
        atr_now = atr_vals[i] if i < len(atr_vals) else 0

        if atr_now <= 0:
            continue

        # Бычий OB: медвежья свеча → за ней сильное движение вверх
        if curr.close < curr.open:  # медвежья
            up_move = max(next_1.close, next_2.close) - curr.low
            if up_move > atr_now * 2:  # сильное движение (> 2 ATR)
                strength = up_move / atr_now
                obs.append({
                    "type": "bullish",
                    "high": curr.high,
                    "low": curr.low,
                    "mid": (curr.high + curr.low) / 2,
                    "index": i,
                    "strength": round(strength, 2),
                })

        # Медвежий OB: бычья свеча → за ней сильное движение вниз
        if curr.close > curr.open:  # бычья
            down_move = curr.high - min(next_1.close, next_2.close)
            if down_move > atr_now * 2:
                strength = down_move / atr_now
                obs.append({
                    "type": "bearish",
                    "high": curr.high,
                    "low": curr.low,
                    "mid": (curr.high + curr.low) / 2,
                    "index": i,
                    "strength": round(strength, 2),
                })

    return obs


def find_fair_value_gaps(klines: list[Kline]) -> list[dict]:
    """
    Fair Value Gaps (FVG) — разрывы ликвидности которые цена стремится заполнить.

    Бычий FVG: low[i+1] > high[i-1] (разрыв вверх)
    Медвежий FVG: high[i+1] < low[i-1] (разрыв вниз)

    Returns: [{"type": "bullish"/"bearish", "top": float, "bottom": float,
               "mid": float, "index": int, "filled": bool}, ...]
    """
    fvgs = []
    for i in range(1, len(klines) - 1):
        prev = klines[i - 1]
        curr = klines[i]
        next_k = klines[i + 1]

        # Бычий FVG
        if next_k.low > prev.high:
            gap_size = next_k.low - prev.high
            fvgs.append({
                "type": "bullish",
                "top": next_k.low,
                "bottom": prev.high,
                "mid": (next_k.low + prev.high) / 2,
                "size": gap_size,
                "index": i,
                "filled": False,
            })

        # Медвежий FVG
        if next_k.high < prev.low:
            gap_size = prev.low - next_k.high
            fvgs.append({
                "type": "bearish",
                "top": prev.low,
                "bottom": next_k.high,
                "mid": (prev.low + next_k.high) / 2,
                "size": gap_size,
                "index": i,
                "filled": False,
            })

    # Проверяем заполнение
    if fvgs and len(klines) > 0:
        price = klines[-1].close
        for fvg in fvgs:
            if fvg["type"] == "bullish" and price <= fvg["bottom"]:
                fvg["filled"] = True
            elif fvg["type"] == "bearish" and price >= fvg["top"]:
                fvg["filled"] = True

    return fvgs


def find_liquidity_zones(klines: list[Kline], lookback: int = 5,
                         touches: int = 2) -> dict:
    """
    Зоны ликвидности — где скопились стопы.

    Многократные касания одного уровня = там стоят стопы.
    Цена часто идёт к этим зонам чтобы их собрать.

    Returns:
    - above: [{"price": float, "touches": int, "strength": float}] — ликвидность сверху
    - below: [{"price": float, "touches": int, "strength": float}] — ликвидность снизу
    """
    swing_highs, swing_lows = find_swing_points(klines, lookback)
    price = klines[-1].close if klines else 0

    # Группируем близкие уровни
    def _cluster(points, merge_pct=0.3):
        if not points:
            return []
        sorted_pts = sorted(points, key=lambda p: p["price"])
        clusters = [{"price": sorted_pts[0]["price"], "touches": 1, "points": [sorted_pts[0]]}]
        for pt in sorted_pts[1:]:
            if abs(pt["price"] - clusters[-1]["price"]) / clusters[-1]["price"] * 100 < merge_pct:
                clusters[-1]["touches"] += 1
                clusters[-1]["points"].append(pt)
                clusters[-1]["price"] = sum(p["price"] for p in clusters[-1]["points"]) / len(clusters[-1]["points"])
            else:
                clusters.append({"price": pt["price"], "touches": 1, "points": [pt]})
        return [{"price": round(c["price"], 8), "touches": c["touches"],
                 "strength": c["touches"] / max(len(points), 1)}
                for c in clusters if c["touches"] >= touches]

    above = _cluster([h for h in swing_highs if h["price"] > price])
    below = _cluster([l for l in swing_lows if l["price"] < price])

    return {"above": above, "below": below}


def detect_divergence(klines: list[Kline], indicator_vals: list[float],
                      lookback: int = 5) -> list[dict]:
    """
    Detect price-indicator divergences (bullish / bearish).

    Бычья дивергенция: цена делает Lower Low, индикатор — Higher Low → разворот вверх
    Медвежья дивергенция: цена делает Higher High, индикатор — Lower High → разворот вниз

    Returns: [{"type": "bullish"/"bearish", "index": int, "strength": float}, ...]
    """
    if len(klines) != len(indicator_vals) or len(klines) < lookback * 3:
        return []

    swing_highs, swing_lows = find_swing_points(klines, lookback)
    divergences = []

    # Бычья дивергенция: LL на цене, HL на индикаторе
    for i in range(1, len(swing_lows)):
        sl = swing_lows[i]
        sl_prev = swing_lows[i-1]
        idx = sl["index"]
        idx_prev = sl_prev["index"]

        if idx < len(indicator_vals) and idx_prev < len(indicator_vals):
            price_ll = sl["price"] < sl_prev["price"]
            ind_hl = indicator_vals[idx] > indicator_vals[idx_prev]

            if price_ll and ind_hl:
                strength = (indicator_vals[idx] - indicator_vals[idx_prev]) / max(abs(indicator_vals[idx_prev]), 1)
                divergences.append({
                    "type": "bullish",
                    "index": idx,
                    "price": sl["price"],
                    "strength": round(abs(strength), 3),
                })

    # Медвежья дивергенция: HH на цене, LH на индикаторе
    for i in range(1, len(swing_highs)):
        sh = swing_highs[i]
        sh_prev = swing_highs[i-1]
        idx = sh["index"]
        idx_prev = sh_prev["index"]

        if idx < len(indicator_vals) and idx_prev < len(indicator_vals):
            price_hh = sh["price"] > sh_prev["price"]
            ind_lh = indicator_vals[idx] < indicator_vals[idx_prev]

            if price_hh and ind_lh:
                strength = (indicator_vals[idx_prev] - indicator_vals[idx]) / max(abs(indicator_vals[idx_prev]), 1)
                divergences.append({
                    "type": "bearish",
                    "index": idx,
                    "price": sh["price"],
                    "strength": round(abs(strength), 3),
                })

    return divergences


def candle_patterns(klines: list[Kline]) -> list[dict]:
    """
    Распознавание свечных паттернов (последние 5 свечей).

    Returns: [{"pattern": str, "direction": "bullish"/"bearish",
               "strength": 1-3, "index": int}, ...]
    """
    if len(klines) < 5:
        return []

    patterns = []
    n = len(klines)

    for i in range(max(2, n - 5), n):
        k = klines[i]
        body = abs(k.close - k.open)
        upper_wick = k.high - max(k.open, k.close)
        lower_wick = min(k.open, k.close) - k.low
        full_range = k.high - k.low
        is_bull = k.close > k.open

        if full_range == 0:
            continue

        body_pct = body / full_range

        # Hammer (бычий) / Hanging Man
        if lower_wick > body * 2 and upper_wick < body * 0.5:
            if is_bull:
                patterns.append({"pattern": "hammer", "direction": "bullish",
                                 "strength": 2, "index": i})

        # Shooting Star (медвежий) / Inverted Hammer
        if upper_wick > body * 2 and lower_wick < body * 0.5:
            if not is_bull:
                patterns.append({"pattern": "shooting_star", "direction": "bearish",
                                 "strength": 2, "index": i})

        # Doji — неопределённость
        if body_pct < 0.1:
            patterns.append({"pattern": "doji", "direction": "neutral",
                             "strength": 1, "index": i})

        # Marubozu — сильная свеча без теней
        if body_pct > 0.85:
            direction = "bullish" if is_bull else "bearish"
            patterns.append({"pattern": "marubozu", "direction": direction,
                             "strength": 3, "index": i})

        # Engulfing
        if i > 0:
            prev = klines[i-1]
            prev_body = abs(prev.close - prev.open)

            # Bullish engulfing
            if (prev.close < prev.open and is_bull and
                    k.open <= prev.close and k.close >= prev.open and body > prev_body):
                patterns.append({"pattern": "bullish_engulfing", "direction": "bullish",
                                 "strength": 3, "index": i})

            # Bearish engulfing
            if (prev.close > prev.open and not is_bull and
                    k.open >= prev.close and k.close <= prev.open and body > prev_body):
                patterns.append({"pattern": "bearish_engulfing", "direction": "bearish",
                                 "strength": 3, "index": i})

    return patterns


def trend_strength(klines: list[Kline], period: int = 20) -> dict:
    """
    Комплексная оценка силы тренда.

    Returns:
    - direction: "up" / "down" / "neutral"
    - strength: 0-100
    - momentum: float (скорость изменения)
    - consistency: float 0-1 (насколько ровный тренд)
    """
    if len(klines) < period:
        return {"direction": "neutral", "strength": 0, "momentum": 0, "consistency": 0}

    recent = klines[-period:]
    closes = [k.close for k in recent]

    # Направление (линейная регрессия)
    n = len(closes)
    x_mean = (n - 1) / 2
    y_mean = sum(closes) / n
    num = sum((i - x_mean) * (c - y_mean) for i, c in enumerate(closes))
    den = sum((i - x_mean) ** 2 for i in range(n))
    slope = num / den if den > 0 else 0

    # Нормализуем slope к цене
    slope_pct = slope / y_mean * 100 * n

    if slope_pct > 0.5:
        direction = "up"
    elif slope_pct < -0.5:
        direction = "down"
    else:
        direction = "neutral"

    # Consistency — R² (насколько данные ложатся на линию)
    predicted = [y_mean + slope * (i - x_mean) for i in range(n)]
    ss_res = sum((c - p) ** 2 for c, p in zip(closes, predicted))
    ss_tot = sum((c - y_mean) ** 2 for c in closes)
    r_squared = 1 - ss_res / ss_tot if ss_tot > 0 else 0

    # Momentum — rate of change
    momentum = (closes[-1] - closes[0]) / closes[0] * 100 if closes[0] > 0 else 0

    # Strength — комбинация slope + consistency
    strength = min(100, abs(slope_pct) * 10 * max(r_squared, 0.1))

    return {
        "direction": direction,
        "strength": round(strength, 1),
        "momentum": round(momentum, 3),
        "consistency": round(max(r_squared, 0), 3),
        "slope_pct": round(slope_pct, 3),
    }
