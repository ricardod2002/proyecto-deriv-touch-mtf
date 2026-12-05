from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple
import time
import numpy as np
import config


@dataclass
class Candle:
    epoch: int
    open: float
    high: float
    low: float
    close: float


@dataclass
class Signal:
    symbol: str
    direction: str          # "UP" (+barrera) o "DOWN" (-barrera)
    entry_price: float
    ema20_1m: float
    htf_trend: str          # "UP" o "DOWN" (EMA20 vs EMA50 en 5m)
    adx14: float
    macd_line: float
    macd_signal: float
    timestamp: float


def compute_ema(values: np.ndarray, period: int) -> np.ndarray:
    out = np.full(len(values), np.nan, dtype=float)
    if len(values) < period:
        return out
    alpha = 2.0 / (period + 1)
    out[period - 1] = float(np.mean(values[:period]))
    for i in range(period, len(values)):
        out[i] = alpha * float(values[i]) + (1.0 - alpha) * out[i - 1]
    return out


def compute_macd(
    closes: np.ndarray,
    fast: int = config.MACD_FAST,
    slow: int = config.MACD_SLOW,
    signal_period: int = config.MACD_SIGNAL,
) -> Tuple[np.ndarray, np.ndarray]:
    n = len(closes)
    macd_line = np.full(n, np.nan, dtype=float)
    signal_line = np.full(n, np.nan, dtype=float)
    if n < slow + signal_period:
        return macd_line, signal_line

    ema_fast = compute_ema(closes, fast)
    ema_slow = compute_ema(closes, slow)
    macd_line = ema_fast - ema_slow

    valid_start = slow - 1
    valid_macd = macd_line[valid_start:]
    sig_valid = compute_ema(valid_macd, signal_period)
    signal_line[valid_start:] = sig_valid
    return macd_line, signal_line


def compute_adx(
    highs: np.ndarray,
    lows: np.ndarray,
    closes: np.ndarray,
    period: int = config.ADX_PERIOD,
) -> Optional[float]:
    n = len(closes)
    if n < period * 2 + 1:
        return None

    tr = np.zeros(n, dtype=float)
    plus_dm = np.zeros(n, dtype=float)
    minus_dm = np.zeros(n, dtype=float)

    for i in range(1, n):
        up_move = highs[i] - highs[i - 1]
        down_move = lows[i - 1] - lows[i]
        plus_dm[i] = up_move if (up_move > down_move and up_move > 0.0) else 0.0
        minus_dm[i] = down_move if (down_move > up_move and down_move > 0.0) else 0.0
        tr[i] = max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        )

    tr_s = float(np.sum(tr[1 : period + 1]))
    pdm_s = float(np.sum(plus_dm[1 : period + 1]))
    mdm_s = float(np.sum(minus_dm[1 : period + 1]))

    dx_values: List[float] = []
    for i in range(period, n):
        if i > period:
            tr_s = tr_s - (tr_s / period) + tr[i]
            pdm_s = pdm_s - (pdm_s / period) + plus_dm[i]
            mdm_s = mdm_s - (mdm_s / period) + minus_dm[i]

        if tr_s <= 0.0:
            dx_values.append(0.0)
            continue
        pdi = 100.0 * (pdm_s / tr_s)
        mdi = 100.0 * (mdm_s / tr_s)
        denom = pdi + mdi
        dx = 100.0 * abs(pdi - mdi) / denom if denom > 0.0 else 0.0
        dx_values.append(dx)

    if len(dx_values) < period:
        return None

    adx = float(np.mean(dx_values[:period]))
    for i in range(period, len(dx_values)):
        adx = (adx * (period - 1) + dx_values[i]) / period
    return adx


def build_closed_5m_candles(closed_1m: List[Candle]) -> List[Candle]:
    """Construye velas cerradas de 5m a partir de velas cerradas de 1m, sin lookahead."""
    if not closed_1m:
        return []

    last_epoch = closed_1m[-1].epoch
    # Una vela de 5m [b, b+300) está cerrada si b + 300 <= last_epoch + 60
    max_closed_5m_bucket = ((last_epoch + config.CANDLE_GRANULARITY) // config.HTF_GRANULARITY - 1) * config.HTF_GRANULARITY
    if max_closed_5m_bucket < 0:
        return []

    buckets: Dict[int, Candle] = {}
    for c in closed_1m:
        b = (c.epoch // config.HTF_GRANULARITY) * config.HTF_GRANULARITY
        if b > max_closed_5m_bucket:
            continue
        if b not in buckets:
            buckets[b] = Candle(b, c.open, c.high, c.low, c.close)
        else:
            cur = buckets[b]
            cur.high = max(cur.high, c.high)
            cur.low = min(cur.low, c.low)
            cur.close = c.close

    return [buckets[k] for k in sorted(buckets.keys())]


class SymbolMarketState:
    def __init__(self, symbol: str):
        self.symbol = symbol
        self.candles: List[Candle] = []
        self.last_price: Optional[float] = None
        self.last_epoch: Optional[int] = None
        self.cooldown_until: float = 0.0

    def load_history(self, raw_candles: List[dict]) -> None:
        self.candles = [
            Candle(
                epoch=int(c["epoch"]),
                open=float(c["open"]),
                high=float(c["high"]),
                low=float(c["low"]),
                close=float(c["close"]),
            )
            for c in raw_candles
        ][-config.CANDLE_LOOKBACK:]
        if self.candles:
            self.last_price = self.candles[-1].close
            self.last_epoch = self.candles[-1].epoch

    def _evaluate_mtf_signal(self, entry_price: float) -> Optional[Signal]:
        # Velas cerradas de 1m = todas menos la vela nueva que acaba de abrir
        closed = self.candles[:-1]
        if len(closed) < 60:
            return None

        # 1. Tendencia en 5m (solo velas cerradas de 5m, sin lookahead)
        candles_5m = build_closed_5m_candles(closed)
        if len(candles_5m) < config.HTF_EMA_SLOW:
            return None

        closes_5m = np.array([c.close for c in candles_5m], dtype=float)
        ema20_5m = compute_ema(closes_5m, config.HTF_EMA_FAST)[-1]
        ema50_5m = compute_ema(closes_5m, config.HTF_EMA_SLOW)[-1]
        if np.isnan(ema20_5m) or np.isnan(ema50_5m) or ema20_5m == ema50_5m:
            return None

        htf_trend = "UP" if ema20_5m > ema50_5m else "DOWN"

        # 2. Indicadores en 1m
        highs = np.array([c.high for c in closed], dtype=float)
        lows = np.array([c.low for c in closed], dtype=float)
        closes = np.array([c.close for c in closed], dtype=float)

        adx14 = compute_adx(highs, lows, closes, config.ADX_PERIOD)
        if adx14 is None or adx14 <= config.ADX_THRESHOLD:
            return None

        ema20_1m = float(compute_ema(closes, config.LTF_EMA_PERIOD)[-1])
        if np.isnan(ema20_1m):
            return None

        macd_line, macd_signal = compute_macd(
            closes, config.MACD_FAST, config.MACD_SLOW, config.MACD_SIGNAL
        )
        if (
            np.isnan(macd_line[-1])
            or np.isnan(macd_signal[-1])
            or np.isnan(macd_line[-2])
            or np.isnan(macd_signal[-2])
        ):
            return None

        last_close = float(closes[-1])

        # 3 y 4. Ubicación en 1m + Cruce fresco del MACD (12, 26, 9)
        if (
            htf_trend == "UP"
            and last_close > ema20_1m
            and macd_line[-1] > macd_signal[-1]
            and macd_line[-2] <= macd_signal[-2]
        ):
            self.cooldown_until = time.time() + config.LEVEL_COOLDOWN_SECONDS
            return Signal(
                symbol=self.symbol,
                direction="UP",
                entry_price=entry_price,
                ema20_1m=ema20_1m,
                htf_trend="UP",
                adx14=round(adx14, 1),
                macd_line=float(macd_line[-1]),
                macd_signal=float(macd_signal[-1]),
                timestamp=time.time(),
            )

        if (
            htf_trend == "DOWN"
            and last_close < ema20_1m
            and macd_line[-1] < macd_signal[-1]
            and macd_line[-2] >= macd_signal[-2]
        ):
            self.cooldown_until = time.time() + config.LEVEL_COOLDOWN_SECONDS
            return Signal(
                symbol=self.symbol,
                direction="DOWN",
                entry_price=entry_price,
                ema20_1m=ema20_1m,
                htf_trend="DOWN",
                adx14=round(adx14, 1),
                macd_line=float(macd_line[-1]),
                macd_signal=float(macd_signal[-1]),
                timestamp=time.time(),
            )

        return None

    def on_tick(self, price: float, epoch: int) -> Optional[Signal]:
        self.last_price = price
        self.last_epoch = epoch

        bucket = (epoch // config.CANDLE_GRANULARITY) * config.CANDLE_GRANULARITY
        new_candle_opened = False

        if not self.candles or bucket > self.candles[-1].epoch:
            if self.candles:
                new_candle_opened = True
            self.candles.append(Candle(bucket, price, price, price, price))
            if len(self.candles) > config.CANDLE_LOOKBACK:
                self.candles = self.candles[-config.CANDLE_LOOKBACK:]
        else:
            cur = self.candles[-1]
            cur.high = max(cur.high, price)
            cur.low = min(cur.low, price)
            cur.close = price

        if not new_candle_opened or time.time() < self.cooldown_until:
            return None

        return self._evaluate_mtf_signal(entry_price=price)


class StrategyEngine:
    def __init__(self, symbols: List[str]):
        self.markets: Dict[str, SymbolMarketState] = {s: SymbolMarketState(s) for s in symbols}

    def load_history(self, symbol: str, raw_candles: List[dict]) -> None:
        if symbol in self.markets:
            self.markets[symbol].load_history(raw_candles)

    def process_tick(self, symbol: str, price: float, epoch: int) -> Optional[Signal]:
        state = self.markets.get(symbol)
        if not state:
            return None
        return state.on_tick(price, epoch)

    def get_candles(self, symbol: str) -> List[Candle]:
        return list(self.markets[symbol].candles) if symbol in self.markets else []
