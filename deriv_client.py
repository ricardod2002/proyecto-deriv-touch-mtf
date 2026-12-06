import asyncio
import json
import logging
from dataclasses import dataclass
from typing import Awaitable, Callable, Dict, List, Optional
import websockets
import config

logger = logging.getLogger("deriv_client")


@dataclass
class BarrierQuote:
    barrier_offset: str      # ej. "+1.45" o "-1.45"
    barrier_price: float     # precio exacto que debe tocar
    ask_price: float
    payout: float
    net_payout_ratio: float


class DerivPublicClient:
    def __init__(self, url: str = config.DERIV_WS_URL):
        self.url = url
        self.ws = None
        self._req_id = 0
        self._pending: Dict[int, asyncio.Future] = {}
        self._tick_callback: Optional[Callable[[str, float, int], Awaitable[None]]] = None
        self._reader_task: Optional[asyncio.Task] = None
        self._keepalive_task: Optional[asyncio.Task] = None
        self._connected = asyncio.Event()
        self._closing = False
        self._subscribed_symbols: List[str] = []
        self.pip_sizes: Dict[str, int] = {}

    async def connect(self) -> None:
        self._closing = False
        self.ws = await websockets.connect(self.url, ping_interval=25, ping_timeout=20)
        self._connected.set()
        self._reader_task = asyncio.create_task(self._read_loop())
        self._keepalive_task = asyncio.create_task(self._keepalive_loop())
        logger.info("Conectado a Deriv WebSocket: %s", self.url)

    async def close(self) -> None:
        self._closing = True
        if self._keepalive_task:
            self._keepalive_task.cancel()
        if self._reader_task:
            self._reader_task.cancel()
        if self.ws:
            await self.ws.close()

    def set_tick_callback(self, cb: Callable[[str, float, int], Awaitable[None]]) -> None:
        self._tick_callback = cb

    async def _keepalive_loop(self) -> None:
        """Envía {"ping": 1} cada 25s para evitar cierre por inactividad."""
        try:
            while not self._closing:
                await asyncio.sleep(25)
                if self._connected.is_set() and self.ws is not None:
                    try:
                        await self.ws.send(json.dumps({"ping": 1}))
                    except Exception:
                        pass
        except asyncio.CancelledError:
            pass

    async def _read_loop(self) -> None:
        while not self._closing:
            disconnect_reason: Exception = ConnectionError("Cierre limpio del servidor WebSocket")
            try:
                if self.ws is None:
                    raise ConnectionError("WebSocket no inicializado")
                async for raw in self.ws:
                    msg = json.loads(raw)
                    req_id = msg.get("req_id")
                    if req_id is not None and req_id in self._pending:
                        fut = self._pending.pop(req_id)
                        if not fut.done():
                            fut.set_result(msg)

                    if msg.get("msg_type") == "tick" and "tick" in msg and self._tick_callback:
                        t = msg["tick"]
                        if "pip_size" in t:
                            self.pip_sizes[t["symbol"]] = int(t["pip_size"])
                        asyncio.create_task(
                            self._safe_tick_callback(
                                t["symbol"], float(t["quote"]), int(t["epoch"])
                            )
                        )
            except asyncio.CancelledError:
                return
            except Exception as exc:
                disconnect_reason = exc

            self._connected.clear()
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(disconnect_reason)
            self._pending.clear()

            if self._closing:
                return

            try:
                if self.ws is not None:
                    await self.ws.close()
            except Exception:
                pass
            self.ws = None

            logger.warning("WebSocket desconectado (%r). Reconectando en 3s...", disconnect_reason)
            await asyncio.sleep(3)
            try:
                self.ws = await websockets.connect(self.url, ping_interval=25, ping_timeout=20)
                self._connected.set()
                logger.info(
                    "Reconectado a Deriv WebSocket. Resuscribiendo %d mercados...",
                    len(self._subscribed_symbols),
                )
                for sym in list(self._subscribed_symbols):
                    await self.ws.send(json.dumps({"ticks": sym, "subscribe": 1}))
                    await asyncio.sleep(0.08)
            except Exception as rec_exc:
                logger.error("Error al reconectar: %r", rec_exc)
                self.ws = None
                await asyncio.sleep(5)

    async def _safe_tick_callback(self, symbol: str, price: float, epoch: int) -> None:
        try:
            if self._tick_callback:
                await self._tick_callback(symbol, price, epoch)
        except Exception as exc:
            logger.exception("Error procesando tick de %s: %r", symbol, exc)

    async def send_request(self, payload: dict, timeout: float = 12.0) -> dict:
        await asyncio.wait_for(self._connected.wait(), timeout=timeout)
        self._req_id += 1
        req_id = self._req_id
        payload = dict(payload)
        payload["req_id"] = req_id
        fut = asyncio.get_running_loop().create_future()
        self._pending[req_id] = fut
        await asyncio.wait_for(self.ws.send(json.dumps(payload)), timeout=timeout)
        return await asyncio.wait_for(fut, timeout=timeout)

    async def get_candles(self, symbol: str, count: int = config.CANDLE_LOOKBACK) -> List[dict]:
        resp = await self.send_request({
            "ticks_history": symbol,
            "adjust_start_time": 1,
            "count": count,
            "end": "latest",
            "granularity": config.CANDLE_GRANULARITY,
            "style": "candles",
        })
        if "error" in resp:
            raise RuntimeError(f"Error ticks_history {symbol}: {resp['error']['message']}")
        return resp.get("candles", [])

    async def subscribe_ticks(self, symbol: str) -> None:
        resp = await self.send_request({"ticks": symbol, "subscribe": 1})
        if "error" in resp:
            raise RuntimeError(f"Error subscribe_ticks {symbol}: {resp['error']['message']}")
        if symbol not in self._subscribed_symbols:
            self._subscribed_symbols.append(symbol)

    async def _proposal(
        self, symbol: str, stake: float, barrier_str: str
    ) -> tuple[Optional[dict], Optional[str]]:
        resp = await self.send_request({
            "proposal": 1,
            "amount": round(stake, 2),
            "basis": "stake",
            "contract_type": config.CONTRACT_TYPE,
            "currency": "USD",
            "duration": config.DURATION_MINUTES,
            "duration_unit": "m",
            "underlying_symbol": symbol,
            "barrier": barrier_str,
        })
        if "error" in resp:
            err_msg = resp["error"].get("message", str(resp["error"]))
            logger.warning("Proposal rechazado (%s, barrera %s): %s", symbol, barrier_str, err_msg)
            return None, err_msg
        return resp.get("proposal"), None

    async def find_target_barrier(
        self,
        symbol: str,
        direction: str,
        entry_price: float,
        stake: float,
        recent_range: float,
    ) -> Optional[BarrierQuote]:
        """Busca mediante búsqueda binaria la barrera real de Deriv con pago neto ~1.60:1 (mínimo 1.55:1)."""
        sign = "+" if direction == "UP" else "-"
        decimals = self.pip_sizes.get(symbol, 2)
        min_step = 10 ** (-decimals)

        base_step = max(recent_range * 0.25, entry_price * 0.0005, min_step * 5)
        low_off = max(base_step * 0.10, min_step)
        high_off = base_step * 4.0

        best: Optional[BarrierQuote] = None
        best_diff = float("inf")

        for _ in range(10):
            mid = round((low_off + high_off) / 2.0, decimals)
            if mid <= 0:
                mid = min_step
            barrier_str = f"{sign}{mid:.{decimals}f}"
            prop, err_msg = await self._proposal(symbol, stake, barrier_str)

            if prop is None:
                msg_low = (err_msg or "").lower()
                if any(k in msg_low for k in ("too close", "greater", "minimum", "at least")):
                    low_off = mid * 1.3
                    if low_off >= high_off:
                        high_off = low_off * 2.5
                elif any(k in msg_low for k in ("too far", "less", "maximum", "exceed")):
                    high_off = mid * 0.7
                else:
                    break
                continue

            ask = float(prop["ask_price"])
            payout = float(prop["payout"])
            net_ratio = (payout - ask) / ask if ask > 0 else 0.0
            diff = abs(net_ratio - config.TARGET_NET_PAYOUT)

            spot = float(prop.get("spot", entry_price))
            barrier_price = spot + mid if direction == "UP" else spot - mid

            if net_ratio >= config.MIN_NET_PAYOUT and diff < best_diff:
                best_diff = diff
                best = BarrierQuote(
                    barrier_offset=barrier_str,
                    barrier_price=barrier_price,
                    ask_price=ask,
                    payout=payout,
                    net_payout_ratio=round(net_ratio, 4),
                )

            if net_ratio >= config.MIN_NET_PAYOUT and diff <= config.PAYOUT_TOLERANCE:
                break

            if net_ratio < config.TARGET_NET_PAYOUT:
                low_off = mid
                if high_off - low_off < min_step * 2:
                    high_off = mid * 1.8
            else:
                high_off = mid

        return best
