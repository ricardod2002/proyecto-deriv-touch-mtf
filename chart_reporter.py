import base64
import io
import logging
from typing import List, Tuple
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import requests
import config
from strategy import Candle, compute_ema, compute_macd

logger = logging.getLogger("chart_reporter")


def generate_trade_chart_base64(
    symbol: str,
    direction: str,
    candles: List[Candle],
    ema20_val: float,
    htf_trend: str,
    adx14: float,
    macd_line_val: float,
    macd_signal_val: float,
    entry_price: float,
    barrier_price: float,
    trade_ticks: List[Tuple[int, float]],
    won: bool,
    attempt: int,
    stake: float,
    pnl_trade: float,
) -> str:
    fig, (ax, ax_macd) = plt.subplots(
        2, 1, figsize=(10, 6), dpi=110, gridspec_kw={"height_ratios": [3.2, 1.0]}, sharex=True
    )
    fig.patch.set_facecolor("#11161d")
    ax.set_facecolor("#11161d")
    ax_macd.set_facecolor("#11161d")

    all_closes = np.array([c.close for c in candles], dtype=float)
    plot_count = min(40, len(candles))
    start_idx = len(candles) - plot_count
    plot_candles = candles[start_idx:]
    n_candles = len(plot_candles)

    # Velas japonesas 1m
    for idx, c in enumerate(plot_candles):
        color = "#26a69a" if c.close >= c.open else "#ef5350"
        edge = "#ffeb3b" if idx == n_candles - 2 else color
        lw = 1.8 if idx == n_candles - 2 else 1.1
        ax.plot([idx, idx], [c.low, c.high], color=edge, linewidth=lw)
        body_low = min(c.open, c.close)
        body_h = max(abs(c.close - c.open), 1e-6)
        ax.bar(idx, body_h, bottom=body_low, width=0.6, color=color, edgecolor=edge, linewidth=lw)

    # EMA(20) en 1m
    ema_full = compute_ema(all_closes, config.LTF_EMA_PERIOD)
    ema_plot = ema_full[start_idx:]
    valid = ~np.isnan(ema_plot)
    if np.any(valid):
        ax.plot(
            np.arange(n_candles)[valid],
            ema_plot[valid],
            color="#ffa726",
            linewidth=1.6,
            label=f"EMA({config.LTF_EMA_PERIOD}) 1m",
        )

    # Trayectoria de ticks durante los 2 minutos del contrato
    if trade_ticks:
        xs = [n_candles - 1 + (i / max(len(trade_ticks) - 1, 1)) * 6.0 for i in range(len(trade_ticks))]
        ys = [p for _, p in trade_ticks]
        ax.plot(xs, ys, color="#64b5f6", linewidth=1.6, label="Ticks en operación (2m)")
        ax.scatter([xs[0]], [entry_price], color="#ffeb3b", s=60, zorder=6, label=f"Entrada: {entry_price:.4f}")
        ax.scatter(
            [xs[-1]],
            [ys[-1]],
            color="#00e676" if won else "#ff5252",
            s=60,
            zorder=6,
            label=f"Cierre: {ys[-1]:.4f}",
        )
        max_x = xs[-1] + 1
    else:
        ax.scatter([n_candles - 1], [entry_price], color="#ffeb3b", s=60, zorder=6, label=f"Entrada: {entry_price:.4f}")
        max_x = n_candles + 2

    # Línea de Barrera Touch
    ax.axhline(
        barrier_price,
        color="#ab47bc",
        linestyle="-.",
        linewidth=1.5,
        label=f"Barrera Touch: {barrier_price:.4f}",
    )

    # Subgráfico MACD (12, 26, 9)
    macd_full, sig_full = compute_macd(all_closes, config.MACD_FAST, config.MACD_SLOW, config.MACD_SIGNAL)
    macd_plot = macd_full[start_idx:]
    sig_plot = sig_full[start_idx:]
    hist_plot = macd_plot - sig_plot
    xs_m = np.arange(n_candles)
    valid_m = ~np.isnan(macd_plot) & ~np.isnan(sig_plot)
    if np.any(valid_m):
        hist_colors = ["#26a69a" if v >= 0 else "#ef5350" for v in hist_plot[valid_m]]
        ax_macd.bar(xs_m[valid_m], hist_plot[valid_m], width=0.5, color=hist_colors, alpha=0.5)
        ax_macd.plot(xs_m[valid_m], macd_plot[valid_m], color="#42a5f5", linewidth=1.3, label="MACD")
        ax_macd.plot(xs_m[valid_m], sig_plot[valid_m], color="#ffa726", linewidth=1.2, label="Signal")
    ax_macd.axhline(0, color="#546e7a", linestyle="--", linewidth=0.8)
    ax_macd.set_ylabel("MACD", color="#b0bec5", fontsize=8)
    ax_macd.tick_params(colors="#b0bec5", labelsize=8)
    ax_macd.grid(color="#263238", linestyle=":", linewidth=0.7)
    for spine in ax_macd.spines.values():
        spine.set_color("#37474f")
    leg_m = ax_macd.legend(loc="upper left", fontsize=7, facecolor="#1c2430", edgecolor="#37474f")
    for text in leg_m.get_texts():
        text.set_color("#eceff1")

    # Título sin signos $ dobles para evitar mathtext/itálicas en matplotlib
    result_txt = "GANADA" if won else "PERDIDA"
    title_color = "#00e676" if won else "#ff5252"
    ax.set_title(
        f"{symbol} | TOUCH {direction} | 5m:{htf_trend} ADX:{adx14:.1f} MACD:{macd_line_val:.3f}/{macd_signal_val:.3f} | "
        f"Intento {attempt}/4 | Stake {stake:.2f} USD | {result_txt} ({pnl_trade:+.2f} USD)",
        color=title_color,
        fontsize=9.2,
        fontweight="bold",
        pad=10,
    )
    ax.set_xlim(-1, max_x)
    ax.tick_params(colors="#b0bec5", labelsize=8)
    ax.grid(color="#263238", linestyle=":", linewidth=0.7)
    for spine in ax.spines.values():
        spine.set_color("#37474f")

    legend = ax.legend(loc="upper left", fontsize=8, facecolor="#1c2430", edgecolor="#37474f")
    for text in legend.get_texts():
        text.set_color("#eceff1")

    buf = io.BytesIO()
    plt.tight_layout()
    plt.savefig(buf, format="png", facecolor=fig.get_facecolor())
    plt.close(fig)
    buf.seek(0)
    return base64.b64encode(buf.read()).decode("utf-8")


def send_trade_to_sheets(payload: dict) -> dict:
    body = dict(payload)
    body["action"] = "log_trade"
    body["secret"] = config.APPS_SCRIPT_SECRET
    resp = requests.post(config.APPS_SCRIPT_URL, json=body, timeout=(10, 25))
    resp.raise_for_status()
    return resp.json()


def send_daily_summary_to_sheets(payload: dict) -> dict:
    body = dict(payload)
    body["action"] = "log_summary"
    body["secret"] = config.APPS_SCRIPT_SECRET
    resp = requests.post(config.APPS_SCRIPT_URL, json=body, timeout=(10, 25))
    resp.raise_for_status()
    return resp.json()


def get_daily_state(date_str: str) -> dict | None:
    resp = requests.post(
        config.APPS_SCRIPT_URL,
        json={
            "action": "get_state",
            "secret": config.APPS_SCRIPT_SECRET,
            "date": date_str,
        },
        timeout=(10, 15),
    )
    resp.raise_for_status()
    data = resp.json()
    return data.get("state") if data.get("ok") else None


def save_daily_state(date_str: str, state: dict) -> dict:
    resp = requests.post(
        config.APPS_SCRIPT_URL,
        json={
            "action": "save_state",
            "secret": config.APPS_SCRIPT_SECRET,
            "date": date_str,
            "state": state,
        },
        timeout=(10, 15),
    )
    resp.raise_for_status()
    return resp.json()
