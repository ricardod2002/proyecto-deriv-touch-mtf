import os

# --- Conexión Deriv (API pública v1) ---
DERIV_WS_URL = "wss://api.derivws.com/trading/v1/options/ws/public"

# --- 10 índices de volatilidad de Deriv ---
SYMBOLS = [
    "R_10", "R_25", "R_50", "R_75", "R_100",
    "1HZ10V", "1HZ25V", "1HZ50V", "1HZ75V", "1HZ100V",
]

# --- Parámetros del contrato Touch ---
CONTRACT_TYPE = "ONETOUCH"
DURATION_MINUTES = 2
DURATION_SECONDS = DURATION_MINUTES * 60
TARGET_NET_PAYOUT = 1.60       # Pago neto objetivo ~1.60:1
MIN_NET_PAYOUT = 1.55          # Pago neto mínimo aceptable 1.55:1
PAYOUT_TOLERANCE = 0.05        # Tolerancia alrededor de 1.60x
MIN_STAKE = 0.35               # Stake mínimo permitido por Deriv

# --- Gestión de riesgo diaria (editables por GitHub Variables) ---
RIESGO_DIARIO = float(os.getenv("RIESGO_DIARIO", "50.0"))
META_DIARIA = float(os.getenv("META_DIARIA", str(RIESGO_DIARIO)))

# Escalera de 4 pasos (defensa a $0, suma exacta = 1.0000)
LADDER_WEIGHTS = [0.2330, 0.1456, 0.2366, 0.3848]

# Trailing Stop Progresivo sin techo fijo:
# (porcentaje_meta_alcanzado, nuevo_piso_protegido_como_porcentaje_meta)
TRAILING_LEVELS = [
    (0.60, 0.00),  # +60% (+$30) -> asegura $0
    (0.80, 0.50),  # +80% (+$40) -> asegura +50% (+$25)
    (1.00, 0.75),  # +100% (+$50) -> asegura +75% (+$37.50) y sigue operando
]
# A partir de +100%, cada +50% extra (+$25) sube el piso asegurado en +40% (+$20)
TRAILING_EXTRA_STEP_TRIGGER = 0.50
TRAILING_EXTRA_STEP_LOCK = 0.40

# --- Estrategia: Multi-Timeframe (5m + 1m) + MACD + ADX ---
CANDLE_GRANULARITY = 60        # Velas base de 1 minuto (60s)
HTF_GRANULARITY = 300          # Velas de tendencia de 5 minutos (300s)
CANDLE_LOOKBACK = 350          # >=300 velas de 1m (~70 velas de 5m para EMA50 lista desde el minuto 1)
HTF_EMA_FAST = 20
HTF_EMA_SLOW = 50
LTF_EMA_PERIOD = 20
ADX_PERIOD = 14
ADX_THRESHOLD = 25.0
MACD_FAST = 12
MACD_SLOW = 26
MACD_SIGNAL = 9
LEVEL_COOLDOWN_SECONDS = 120   # Enfriamiento por símbolo tras operar

# --- Horario y límites de sesión ---
CARACAS_UTC_OFFSET = -4        # UTC-4 (Venezuela)
SESSION_CUTOFF_HOUR_CCS = 6    # Corte forzoso a las 6:00 AM CCS (1h antes del nuevo día 7:00 AM)
MAX_SESSION_HOURS = float(os.getenv("MAX_SESSION_HOURS", "5.5"))

# --- Reporte a Google Sheets / Drive (Apps Script vía GitHub Secrets) ---
APPS_SCRIPT_URL = os.getenv("APPS_SCRIPT_URL", "")
APPS_SCRIPT_SECRET = os.getenv("APPS_SCRIPT_SECRET", "")
