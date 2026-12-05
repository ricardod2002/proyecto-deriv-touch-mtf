from dataclasses import dataclass
from typing import Optional
import config


@dataclass
class DayStatus:
    closed: bool
    reason: str = ""


class RiskManager:
    def __init__(
        self,
        daily_risk: float = config.RIESGO_DIARIO,
        daily_target: float = config.META_DIARIA,
    ):
        self.daily_risk = float(daily_risk)
        self.daily_target = float(daily_target)
        self.pnl_daily = 0.0
        self.attempt = 1
        self.stop_floor = -self.daily_risk
        self.trailing_active = False
        self.total_trades = 0
        self.wins = 0
        self.losses = 0
        self.closed = False
        self.close_reason = ""

    def _update_trailing_stop(self) -> None:
        if self.daily_target <= 0:
            return

        # 1. Escalones iniciales (+60% -> $0, +80% -> +50%, +100% -> +75%)
        for trigger_ratio, floor_ratio in config.TRAILING_LEVELS:
            if self.pnl_daily >= self.daily_target * trigger_ratio:
                new_floor = round(self.daily_target * floor_ratio, 2)
                if new_floor > self.stop_floor:
                    self.stop_floor = new_floor
                    self.trailing_active = True

        # 2. Escalones progresivos sin techo fijo más allá de +100%
        if self.pnl_daily > self.daily_target:
            step_size = self.daily_target * config.TRAILING_EXTRA_STEP_TRIGGER
            if step_size > 0:
                extra_steps = int((self.pnl_daily - self.daily_target) // step_size)
                if extra_steps >= 1:
                    base_lock = config.TRAILING_LEVELS[-1][1]  # 0.75
                    dynamic_floor = round(
                        self.daily_target * (base_lock + extra_steps * config.TRAILING_EXTRA_STEP_LOCK),
                        2,
                    )
                    if dynamic_floor > self.stop_floor:
                        self.stop_floor = dynamic_floor
                        self.trailing_active = True

    def check_day_status(self) -> DayStatus:
        if self.closed:
            return DayStatus(True, self.close_reason)

        remaining_buffer = self.pnl_daily - self.stop_floor
        if remaining_buffer < config.MIN_STAKE:
            self.closed = True
            self.close_reason = (
                "TRAILING_STOP_ALCANZADO" if self.trailing_active else "STOP_DIARIO_ALCANZADO"
            )
            return DayStatus(True, self.close_reason)

        if self.attempt > len(config.LADDER_WEIGHTS):
            self.closed = True
            self.close_reason = (
                "TRAILING_STOP_ALCANZADO" if self.trailing_active else "ESCALERA_4_INTENTOS_AGOTADA"
            )
            return DayStatus(True, self.close_reason)

        return DayStatus(False, "")

    def get_next_stake(self, net_payout_ratio: float = config.TARGET_NET_PAYOUT) -> Optional[float]:
        status = self.check_day_status()
        if status.closed:
            return None

        # 1. Stake base según escalera de 4 pasos (defensa a $0)
        weight = config.LADDER_WEIGHTS[self.attempt - 1]
        ladder_stake = self.daily_risk * weight

        # 2. Protección estricta de piso (Stop diario o Trailing Stop progresivo)
        max_allowed_risk = max(0.0, self.pnl_daily - self.stop_floor)
        stake = round(min(ladder_stake, max_allowed_risk), 2)

        if stake < config.MIN_STAKE:
            self.closed = True
            self.close_reason = (
                "TRAILING_STOP_ALCANZADO" if self.trailing_active else "STOP_DIARIO_ALCANZADO"
            )
            return None

        return stake

    def record_trade_result(self, stake: float, won: bool, net_payout_ratio: float) -> float:
        self.total_trades += 1
        if won:
            pnl_trade = round(stake * net_payout_ratio, 2)
            self.wins += 1
            self.pnl_daily = round(self.pnl_daily + pnl_trade, 2)
            self.attempt = 1  # Reinicia escalera tras ganar
        else:
            pnl_trade = round(-stake, 2)
            self.losses += 1
            self.pnl_daily = round(self.pnl_daily + pnl_trade, 2)
            self.attempt += 1

        self._update_trailing_stop()
        self.check_day_status()
        return pnl_trade

    def to_dict(self) -> dict:
        return {
            "daily_risk": self.daily_risk,
            "daily_target": self.daily_target,
            "pnl_daily": self.pnl_daily,
            "attempt": self.attempt,
            "stop_floor": self.stop_floor,
            "trailing_active": self.trailing_active,
            "total_trades": self.total_trades,
            "wins": self.wins,
            "losses": self.losses,
            "closed": self.closed,
            "close_reason": self.close_reason,
        }

    def load_from_dict(self, data: dict) -> None:
        self.pnl_daily = float(data.get("pnl_daily", 0.0))
        self.attempt = int(data.get("attempt", 1))
        self.stop_floor = float(data.get("stop_floor", -self.daily_risk))
        self.trailing_active = bool(data.get("trailing_active", False))
        self.total_trades = int(data.get("total_trades", 0))
        self.wins = int(data.get("wins", 0))
        self.losses = int(data.get("losses", 0))
        self.closed = bool(data.get("closed", False))
        self.close_reason = str(data.get("close_reason", ""))
