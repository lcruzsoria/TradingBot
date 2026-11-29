"""Carga de configuración: perfiles MT5 (.env), ajustes de tradingbot.env y lo que queda en config.toml.

Los ajustes de arranque y de cada skill viven en tradingbot.env (bloques APP_, FEED_, BIAS_, QUOTES_...). Aquí están
sus valores por defecto: una clave que falta o está vacía usa el de este fichero.
config.toml conserva solo la watchlist inicial, los colores sueltos ([theme]) y la disposición de las skills.
"""
from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV_FILE = Path(os.environ.get("TRADINGBOT_ENV", r"C:\Users\claude\mt5\.env"))
DEFAULT_CONFIG_FILE = PROJECT_ROOT / "config.toml"
PROFILES_DIR = PROJECT_ROOT / "data" / "perfiles"       # datos de cada perfil: data/perfiles/<perfil>/
DEMO_PROFILE = "_demo"                                  # carpeta de los datos sintéticos (--demo): aparte de las cuentas


DEFAULT_WATCHLIST = ("NAS100", "SP500", "DJ30", "EURUSD", "XAUUSD", "USOIL", "BTCUSD", "ETHUSD")


DEFAULT_SKILLS = ({"type": "cortex"}, {"type": "feed"}, {"type": "bias"}, {"type": "tbr"}, {"type": "levels"},
                  {"type": "pattern"}, {"type": "setup"}, {"type": "calendario"}, {"type": "quotes"})

# Valores por defecto de tradingbot.env
DEFAULT_SYMBOL = "NAS100"                                     # FEED_SYMBOL
DEFAULT_MAX_BARS = 20_000           # FEED_MAX_BARS: velas por mercado y timeframe (todo el historial tarda minutos)
DEFAULT_BIAS_RULES = ("prev_day_break", "tdo", "midnight", "htf_break")   # BIAS_RULES
DEFAULT_MIN_SCORE = 3                                         # BIAS_MIN_SCORE
DEFAULT_LATERAL_HOURS = 6.0                                   # BIAS_LATERAL_HOURS
DEFAULT_LATERAL_MIN = 0.15                                    # BIAS_LATERAL_MIN_EFFICIENCY
DEFAULT_REQUIRE_ALL = False                                   # BIAS_REQUIRE_ALL

# Ajustes que estaban en config.toml y ahora van en tradingbot.env: (sección, clave) -> clave nueva
MOVED_TO_ENV = {
    ("app", "symbol"): "FEED_SYMBOL", ("app", "timeframe"): "FEED_TIMEFRAME", ("app", "max_bars"): "FEED_MAX_BARS",
    ("app", "server_utc_offset_hours"): "QUOTES_SERVER_UTC_OFFSET",
    ("bias", "min_votes"): "BIAS_MIN_SCORE", ("bias", "require_all"): "BIAS_REQUIRE_ALL",
    ("bias", "rules"): "BIAS_RULES",
}


class ConfigError(Exception):
    """Error de configuración legible para el usuario."""


@dataclass(frozen=True)
class Mt5Profile:
    name: str
    login: int
    server: str
    password: str | None = None
    terminal_path: str | None = None
    title: str = ""          # nombre que se ve en el selector (MT5_<PERFIL>_NAME); vacío = el del perfil
    symbols: tuple[tuple[str, str], ...] = ()   # equivalencias propias (MT5_<PERFIL>_SYMBOLS): (nombre en el bot, del broker)
    strategy: str = ""       # MT5_<PERFIL>_STRATEGY: el perfil solo opera esa estrategia (calendario) con sus mercados
    capital: float | None = None   # MT5_<PERFIL>_CAPITAL: capital simulado inicial, en vez del saldo de la cuenta de MT5
    currency: str = "USD"    # MT5_<PERFIL>_CURRENCY: moneda de ese capital simulado
    base: str = ""           # MT5_<PERFIL>_BASE: el perfil del que toma la cuenta (y, si no tiene los suyos, los mercados)
    send_orders: bool = False   # MT5_<PERFIL>_SEND_ORDERS=true: opera de verdad en la cuenta (solo demo), con su saldo real

    @property
    def symbol_map(self) -> dict[str, str]:
        """Equivalencias de MT5_<PERFIL>_SYMBOLS, con el nombre del bot en minúsculas."""
        return {ours.lower(): theirs for ours, theirs in self.symbols}

    @property
    def is_demo(self) -> bool:
        return "demo" in self.name.lower()

    @property
    def display(self) -> str:
        return self.title or self.name

    @property
    def label(self) -> str:
        return f"{self.display} - {self.login} @ {self.server}"


STRATEGY_SKILLS_OFF = {"calendario": ("pattern", "tbr"), "tbrvwap": ("calendario",),
                       "barrido_nyam": ("calendario", "pattern"),   # tiene su propia skill (barrido, sin Pattern); mantiene TBR y Bias
                       "ventana9_55": ("calendario", "pattern"),    # como Barrido_NYAM: skill barrido con su único setup (ventana_955)
                       "crt": ("pattern", "tbr", "calendario", "bias"),
                       "enigma369": ("pattern", "tbr", "calendario"),
                       "crt_c3": ("pattern", "tbr", "calendario")}   # skills que un perfil de estrategia no usa (solo opera la suya; CRT tiene su propio sesgo)

STRATEGY_SKILLS_ON = {"crt": ({"type": "crt", "slot": "aux2"},),
                      "barrido_nyam": ({"type": "barrido", "slot": 4}, {"type": "smt", "slot": "aux2"}),
                      "ventana9_55": ({"type": "barrido", "slot": 4},),   # en el hexágono grande que ocupa Pattern en los demás perfiles
                      "enigma369": ({"type": "enigma369", "slot": 2},),
                      "crt_c3": ({"type": "enigma369", "slot": 2},)}      # CRT_C3 usa el modo gráfico de Enigma369 (franjas de cuartos)   # skills que solo existen en ese perfil de estrategia

STRATEGY_TIMEFRAMES = {"crt": "5m", "barrido_nyam": "5m", "enigma369": "5m", "ventana9_55": "5m",
                       "crt_c3": "4h"}   # CRT_C3 (CRTology): predicción de la vela semanal; la explosión se busca en D1 / H4   # timeframe de arranque de un perfil de estrategia (CRT busca el iFVG en M1, M3 o M5)

STRATEGY_PATTERNS = {"tbrvwap": ("tbr_vwap",)}      # patrones que busca un perfil de estrategia (y solo esos)


BARRIDO_STRATEGIES = ("barrido_nyam", "ventana9_55")   # perfiles Greenbird: el sesgo se muestra pero no decide, TBR y Entradas a la vista, sin Fibo


def strategy_skills(skills: list[dict], strategy: str) -> list[dict]:
    """Las skills de un perfil de estrategia: sin las de los patrones (Calendario no opera patrones)."""
    off = STRATEGY_SKILLS_OFF.get(strategy, ())
    kept = [s for s in skills if s.get("type") not in off]
    kept += [dict(s) for s in STRATEGY_SKILLS_ON.get(strategy, ()) if not any(k.get("type") == s["type"] for k in kept)]
    return kept


def profile_dir(name: str) -> Path:
    """Carpeta de los datos de un perfil: posiciones abiertas, diario del forwardtest y cuenta virtual."""
    return PROFILES_DIR / name.lower()


def parse_env_file(path: Path) -> dict[str, str]:
    if not path.exists():
        raise ConfigError(f"No existe el fichero de cuentas: {path}")
    values: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def parse_symbol_map(raw: str, tag: str) -> tuple[tuple[str, str], ...]:
    """MT5_<PERFIL>_SYMBOLS=USOIL=CL-OIL.s, NAS100=NAS100ft.s -> (("USOIL", "CL-OIL.s"), ("NAS100", "NAS100ft.s"))."""
    pairs: list[tuple[str, str]] = []
    for item in raw.split(","):
        if not item.strip():
            continue
        ours, sep, theirs = item.partition("=")
        if not sep or not ours.strip() or not theirs.strip():
            raise ConfigError(f"MT5_{tag}_SYMBOLS: '{item.strip()}' no es válido. Formato: NOMBRE_EN_EL_BOT=NOMBRE_DEL_BROKER, "
                              "separados por comas (p. ej. USOIL=CL-OIL.s).")
        pairs.append((ours.strip(), theirs.strip()))
    return tuple(pairs)


def load_profiles(path: Path = DEFAULT_ENV_FILE) -> tuple[dict[str, Mt5Profile], str | None]:
    """Lee los perfiles MT5_<NOMBRE>_LOGIN/_SERVER/_PASSWORD (y opcionales _NAME, _PATH y _SYMBOLS) del .env.

    Devuelve (perfiles por nombre en minúsculas, perfil por defecto).
    """
    values = parse_env_file(path)
    terminal_path = values.get("MT5_PATH") or None
    profiles: dict[str, Mt5Profile] = {}
    tags = [m.group(1) for key in values if (m := re.fullmatch(r"MT5_(.+)_LOGIN", key))]
    tags += [m.group(1) for key in values if (m := re.fullmatch(r"MT5_(.+)_BASE", key)) and m.group(1) not in tags]
    for tag in tags:
        base_name = values.get(f"MT5_{tag}_BASE", "")
        base = next((t for t in tags if t.lower() == base_name.lower() and f"MT5_{t}_LOGIN" in values), None) if base_name else None
        if base_name and (base is None or base == tag):
            raise ConfigError(f"Perfil '{tag.lower()}': MT5_{tag}_BASE={base_name} no es otro perfil con MT5_<PERFIL>_LOGIN.")
        own = base or tag                                          # la cuenta (login, servidor, contraseña) la pone el perfil base
        raw_login = values.get(f"MT5_{own}_LOGIN", "")
        server = values.get(f"MT5_{own}_SERVER", "")
        if not raw_login.isdigit() or not server:
            raise ConfigError(f"Perfil '{tag.lower()}': MT5_{own}_LOGIN debe ser numérico y MT5_{own}_SERVER no puede estar vacío.")
        password = values.get(f"MT5_{own}_PASSWORD") or os.environ.get(f"MT5_{own}_PASSWORD") or None
        exe = values.get(f"MT5_{tag}_PATH") or values.get(f"MT5_{own}_PATH") or terminal_path   # cada broker puede tener su terminal
        raw_symbols = values.get(f"MT5_{tag}_SYMBOLS") or values.get(f"MT5_{own}_SYMBOLS", "")
        capital = values.get(f"MT5_{tag}_CAPITAL", "")
        try:
            capital_value = float(capital.replace(",", ".")) if capital else None
        except ValueError:
            raise ConfigError(f"Perfil '{tag.lower()}': MT5_{tag}_CAPITAL={capital} debe ser un número.") from None
        if capital_value is not None and capital_value <= 0:
            raise ConfigError(f"Perfil '{tag.lower()}': MT5_{tag}_CAPITAL debe ser mayor que 0.")
        raw_send = values.get(f"MT5_{tag}_SEND_ORDERS", "").strip().lower()
        if raw_send not in ("", "true", "false", "1", "0", "si", "sí", "no", "yes"):
            raise ConfigError(f"Perfil '{tag.lower()}': MT5_{tag}_SEND_ORDERS={raw_send} debe ser true o false.")
        send_orders = raw_send in ("true", "1", "si", "sí", "yes")
        if send_orders and capital_value is not None:
            raise ConfigError(f"Perfil '{tag.lower()}': con MT5_{tag}_SEND_ORDERS=true opera con el saldo real de la cuenta; "
                              f"quita MT5_{tag}_CAPITAL.")
        profiles[tag.lower()] = Mt5Profile(tag.lower(), int(raw_login), server, password, exe,
                                           values.get(f"MT5_{tag}_NAME", ""), parse_symbol_map(raw_symbols, tag),
                                           values.get(f"MT5_{tag}_STRATEGY", "").lower(), capital_value,
                                           values.get(f"MT5_{tag}_CURRENCY", "USD").upper(),
                                           base.lower() if base else "", send_orders)
    if not profiles:
        raise ConfigError(f"No hay ningún perfil (MT5_<NOMBRE>_LOGIN) en {path}")
    default = (values.get("MT5_DEFAULT") or "").lower() or None
    return profiles, default


def select_profile(profiles: dict[str, Mt5Profile], default: str | None, requested: str | None) -> Mt5Profile:
    name = (requested or default or next(iter(profiles))).lower()
    if name not in profiles:
        raise ConfigError(f"Perfil '{name}' no encontrado. Disponibles: {', '.join(profiles)}")
    return profiles[name]


def load_app_config(path: Path | None = None, env=None) -> dict:
    """Carga config.toml y le añade los ajustes de tradingbot.env (`env`, un EnvConfig).

    Sin `env` se usan los valores por defecto del código (así las capturas no dependen de tu tradingbot.env).
    """
    from .envconfig import EnvConfig
    path = path or DEFAULT_CONFIG_FILE
    data: dict = {}
    if path.exists():
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    moved = [f"[{sec}] {key} -> {new}" for (sec, key), new in MOVED_TO_ENV.items() if key in data.get(sec, {})]
    if moved:
        raise ConfigError(f"Estos ajustes de {path.name} ahora van en tradingbot.env. Muévelos y bórralos de "
                          f"{path.name}:\n  " + "\n  ".join(moved))
    env = env if env is not None else EnvConfig()
    app = {"watchlist": list(DEFAULT_WATCHLIST), **data.get("app", {}), **app_settings(env)}
    return {"app": app, "bias": bias_settings(env.section("BIAS")), "theme": data.get("theme", {}),
            "skills": data.get("skills") or [dict(d) for d in DEFAULT_SKILLS]}


def app_settings(env) -> dict:
    """Bloques APP_ y FEED_ de tradingbot.env, validados y con sus valores por defecto."""
    from .timeframes import DEFAULT_TIMEFRAME, parse_timeframe
    feed = env.section("FEED")
    max_bars = feed.get_int("MAX_BARS", DEFAULT_MAX_BARS)
    if max_bars <= 0:
        raise ConfigError(f"FEED_MAX_BARS={max_bars} debe ser mayor que 0.")
    try:
        timeframe = parse_timeframe(feed.get("TIMEFRAME", DEFAULT_TIMEFRAME))
    except ValueError as exc:
        raise ConfigError(f"FEED_TIMEFRAME: {exc}") from None
    return {
        "symbol": feed.get("SYMBOL", DEFAULT_SYMBOL).strip(),    # tal cual: MT5 distingue mayúsculas
        "timeframe": timeframe,
        "max_bars": max_bars,
        "profile": env.get("APP_PROFILE"),                         # None = MT5_DEFAULT del .env de cuentas
        "demo": env.get_bool("APP_DEMO", False),
    }


def bias_settings(bias) -> dict:
    """Bloque BIAS_ de tradingbot.env (ya sin prefijo) en el formato de BiasEngine.from_config.

    BIAS_RULES lista las reglas activas, separadas por comas (vacía: las de ejemplo; "ninguna": sin reglas).
    Los parámetros de cada regla van en BIAS_<REGLA>_<PARÁMETRO>, por ejemplo BIAS_ABOVE_BELOW_OPEN_TOLERANCE_PCT=0.1
    llega a la regla above_below_open como tolerance_pct=0.1.
    """
    names = [n.lower() for n in bias.get_list("RULES", list(DEFAULT_BIAS_RULES))]
    if names == ["ninguna"]:
        names = []
    rules = []
    for name in names:
        head = name.upper() + "_"
        params = {k[len(head):].lower(): _scalar(v) for k, v in bias.values.items() if k.startswith(head) and v != ""}
        rules.append({"type": name, **params})
    if bias.get("MIN_VOTES") is not None and bias.get("MIN_SCORE") is None:
        raise ConfigError("BIAS_MIN_VOTES ahora se llama BIAS_MIN_SCORE (puntuación mínima: suma de voto x peso). "
                          "Renómbrala en tradingbot.env.")
    min_score = bias.get_float("MIN_SCORE", DEFAULT_MIN_SCORE)
    if min_score <= 0:
        raise ConfigError(f"BIAS_MIN_SCORE={min_score:g} debe ser mayor que 0.")
    for rule in rules:
        weight = rule.get("weight", 1)
        if not isinstance(weight, (int, float)) or weight < 0:
            raise ConfigError(f"BIAS_{rule['type'].upper()}_WEIGHT={weight}: el peso debe ser un número de 0 o más.")
    lateral_hours = bias.get_float("LATERAL_HOURS", DEFAULT_LATERAL_HOURS)
    lateral_min = bias.get_float("LATERAL_MIN_EFFICIENCY", DEFAULT_LATERAL_MIN)
    if lateral_hours < 0:
        raise ConfigError(f"BIAS_LATERAL_HOURS={lateral_hours:g} debe ser 0 (sin filtro) o más.")
    if not 0 <= lateral_min <= 1:
        raise ConfigError(f"BIAS_LATERAL_MIN_EFFICIENCY={lateral_min:g} debe estar entre 0 y 1.")
    return {"rules": rules, "min_score": min_score, "require_all": bias.get_bool("REQUIRE_ALL", DEFAULT_REQUIRE_ALL),
            "lateral_hours": lateral_hours, "lateral_min_efficiency": lateral_min}


def _scalar(text: str):
    """Convierte el texto de un parámetro en número cuando lo es (admite coma decimal)."""
    for cast in (int, lambda t: float(t.replace(",", "."))):
        try:
            return cast(text)
        except ValueError:
            pass
    return text
