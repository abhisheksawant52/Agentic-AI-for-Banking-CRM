"""Runtime configuration and bank policy.

`Policy` holds *business rules* (thresholds the bank owns). They are deliberately separate from
`Settings` (plumbing: LLM connection, paths, identity) so a risk or compliance team could own the
former without touching the latter.

Where settings come from, highest priority first:

    1. command-line flags        (--llm, --rm, --db)
    2. environment variables     (CRM_LLM, CRM_LLM_MODEL, CRM_RM_ID, CRM_DB_PATH, CRM_VAR_DIR, ...)
    3. the TOML config file      (--config PATH | $CRM_CONFIG | $CRM_CONFIG_TOML | ./crm_agent.toml)
    4. built-in defaults

The config file may name where a secret lives (`api_key_env`, `api_key_file`) but may never contain one.
"""
from __future__ import annotations

import dataclasses
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
VAR_DIR = Path(os.environ.get("CRM_VAR_DIR", PROJECT_ROOT / "var"))   # DB, sessions, outbox, trace

BANK_NAME = "Aurora Bank"  # fictional bank used by the synthetic data set
PROVIDERS = ("auto", "anthropic", "bedrock", "offline")
CONFIG_FILENAME = "crm_agent.toml"


class ConfigError(ValueError):
    """The configuration is invalid. The message says what, and where."""


@dataclass(frozen=True)
class Policy:
    # --- value ---------------------------------------------------------
    value_threshold: float = 50.0          # value score (0-100) that makes a customer "high value"
    # --- propensity ----------------------------------------------------
    min_propensity: float = 0.08           # default floor on P(convert) within the horizon
    # --- contact rules -------------------------------------------------
    min_contact_gap_days: int = 14         # do not contact someone touched in the last N days
    # --- personal-loan underwriting -----------------------------------
    pl_min_credit_score: int = 700
    pl_min_income: float = 25_000.0
    pl_max_foir: float = 0.50              # fixed obligations / income after the new EMI
    pl_min_age: int = 21
    pl_max_age_at_maturity: int = 65
    pl_min_offer: float = 50_000.0
    pl_max_offer: float = 2_500_000.0
    pl_max_offer_private: float = 4_000_000.0
    pl_default_tenure_months: int = 48
    # --- cards ---------------------------------------------------------
    cc_min_credit_score: int = 720
    cc_min_income: float = 40_000.0
    # --- messaging -----------------------------------------------------
    max_message_chars: int = 700           # keep WhatsApp copy short enough to be read
    max_relaxations: int = 2               # how often the critic may loosen *default* thresholds


@dataclass
class LLMOptions:
    """Provider connection details (the provider and model id live on `Settings`)."""
    timeout_s: float = 60.0
    max_retries: int = 2
    api_key_env: str = "ANTHROPIC_API_KEY"   # NAME of the env var holding the key, never the key itself
    api_key_file: str = ""                   # or a file holding it (Docker/Kubernetes/ECS secret mounts)
    base_url: str = ""                       # optional proxy / gateway
    aws_region: str = ""                     # Bedrock
    aws_profile: str = ""                    # Bedrock; empty = default AWS credential chain (instance/task role...)


@dataclass
class Settings:
    db_path: Path = field(default_factory=lambda: VAR_DIR / "crm.db")
    rm_id: str = "RM001"
    llm_mode: str = "auto"                 # auto | anthropic | bedrock | offline
    model: str = ""                        # provider model id; configuration, no default on purpose
    default_top_n: int = 10
    outbox_dir: Path = field(default_factory=lambda: VAR_DIR / "outbox")
    session_dir: Path = field(default_factory=lambda: VAR_DIR / "sessions")
    policy: Policy = field(default_factory=Policy)
    var_dir: Path = field(default_factory=lambda: VAR_DIR)
    llm: LLMOptions = field(default_factory=LLMOptions)
    config_origin: str = ""                # which file/inline config was used ("" = none)
    sources: dict[str, str] = field(default_factory=dict)

    @property
    def trace_path(self) -> Path:
        return self.var_dir / "trace.jsonl"

    # ------------------------------------------------------------------ loading
    @classmethod
    def from_env(cls, **overrides: Any) -> Settings:
        """Environment + defaults only (no auto-discovery of ./crm_agent.toml)."""
        return cls.load(autodiscover=False, **overrides)

    @classmethod
    def load(cls, config_path: str | Path | None = None, *, env: Mapping[str, str] | None = None,
             autodiscover: bool = True, **overrides: Any) -> Settings:
        env = os.environ if env is None else env
        data, origin, base = _read_config(config_path, env, autodiscover)
        _validate_schema(data, origin)
        llm_f, agent_f, data_f = data.get("llm", {}), data.get("agent", {}), data.get("data", {})
        ant_f, bed_f = llm_f.get("anthropic", {}), llm_f.get("bedrock", {})
        src: dict[str, str] = {}
        where = f"file {origin}" if origin else "file"

        def pick(name: str, cands: list[tuple[str, Any]], default: Any) -> Any:
            for label, v in cands:
                if v not in (None, ""):
                    src[name] = label
                    return v
            src[name] = "default"
            return default

        def path_from(label: str, v: Any) -> tuple[str, Any]:
            """Paths written in the config file are relative to the file's directory."""
            if label.startswith("file") and v:
                p = Path(v)
                return label, str(p if p.is_absolute() else base / p)
            return label, v

        provider = str(pick("llm.provider", [("cli", overrides.get("llm_mode")), ("env CRM_LLM", env.get("CRM_LLM")),
                                             (where, llm_f.get("provider"))], "auto")).lower()
        if provider not in PROVIDERS:
            raise ConfigError(f"llm.provider must be one of {', '.join(PROVIDERS)} (got '{provider}')")
        var_dir = Path(pick("data.var_dir", [("env CRM_VAR_DIR", env.get("CRM_VAR_DIR")),
                                             path_from(where, data_f.get("var_dir"))], VAR_DIR))
        s = cls(
            llm_mode=provider,
            model=pick("llm.model", [("env CRM_LLM_MODEL", env.get("CRM_LLM_MODEL")), (where, llm_f.get("model"))], ""),
            rm_id=pick("agent.rm_id", [("cli", overrides.get("rm_id")), ("env CRM_RM_ID", env.get("CRM_RM_ID")),
                                       (where, agent_f.get("rm_id"))], "RM001"),
            default_top_n=pick("agent.default_top_n", [(where, agent_f.get("default_top_n"))], 10),
            var_dir=var_dir,
            db_path=Path(pick("data.db_path", [("cli", overrides.get("db_path")), ("env CRM_DB_PATH", env.get("CRM_DB_PATH")),
                                               path_from(where, data_f.get("db_path"))], var_dir / "crm.db")),
            outbox_dir=var_dir / "outbox", session_dir=var_dir / "sessions",
            llm=LLMOptions(
                timeout_s=_num("llm.timeout_s", pick("llm.timeout_s", [("env CRM_LLM_TIMEOUT", env.get("CRM_LLM_TIMEOUT")),
                                                                        (where, llm_f.get("timeout_s"))], 60.0), float),
                max_retries=_num("llm.max_retries", pick("llm.max_retries", [(where, llm_f.get("max_retries"))], 2), int),
                api_key_env=pick("llm.anthropic.api_key_env", [(where, ant_f.get("api_key_env"))], "ANTHROPIC_API_KEY"),
                api_key_file=pick("llm.anthropic.api_key_file", [path_from(where, ant_f.get("api_key_file"))], ""),
                base_url=pick("llm.anthropic.base_url", [("env CRM_LLM_BASE_URL", env.get("CRM_LLM_BASE_URL")),
                                                          (where, ant_f.get("base_url"))], ""),
                aws_region=pick("llm.bedrock.region", [("env CRM_AWS_REGION", env.get("CRM_AWS_REGION")),
                                                       (where, bed_f.get("region")), ("env AWS_REGION", env.get("AWS_REGION")),
                                                       ("env AWS_DEFAULT_REGION", env.get("AWS_DEFAULT_REGION"))], ""),
                aws_profile=pick("llm.bedrock.profile", [("env CRM_AWS_PROFILE", env.get("CRM_AWS_PROFILE")),
                                                         (where, bed_f.get("profile"))], ""),
            ),
            policy=_policy_from(data.get("policy", {}), origin),
            config_origin=origin,
        )
        s.sources = src
        _validate_settings(s)
        for k, v in overrides.items():                      # any remaining explicit overrides win
            if v is not None and k not in ("llm_mode", "rm_id", "db_path"):
                setattr(s, k, Path(v) if k.endswith(("_path", "_dir")) else v)
        return s

    # ---------------------------------------------------------------- secrets
    def resolve_api_key(self, env: Mapping[str, str] | None = None) -> str | None:
        """The direct-API key, from `api_key_file` if configured, else from the env var named by `api_key_env`."""
        env = os.environ if env is None else env
        if self.llm.api_key_file:
            try:
                key = Path(self.llm.api_key_file).read_text(encoding="utf-8").strip()
            except OSError as e:
                raise ConfigError(f"cannot read llm.anthropic.api_key_file '{self.llm.api_key_file}': {e.strerror}") from e
            if not key:
                raise ConfigError(f"llm.anthropic.api_key_file '{self.llm.api_key_file}' is empty")
            return key
        return env.get(self.llm.api_key_env) or None

    def describe(self) -> list[tuple[str, str, str]]:
        """(setting, value, where it came from) rows for `crm_agent config`. Never includes secrets."""
        g = self.sources.get
        rows = [("llm.provider", self.llm_mode, g("llm.provider", "default")),
                ("llm.model", self.model or "(not set)", g("llm.model", "default")),
                ("llm.timeout_s", f"{self.llm.timeout_s:g}", g("llm.timeout_s", "default")),
                ("llm.max_retries", str(self.llm.max_retries), g("llm.max_retries", "default")),
                ("llm.anthropic.api_key_env", self.llm.api_key_env, g("llm.anthropic.api_key_env", "default")),
                ("llm.anthropic.api_key_file", self.llm.api_key_file or "(not set)", g("llm.anthropic.api_key_file", "default")),
                ("llm.anthropic.base_url", self.llm.base_url or "(default endpoint)", g("llm.anthropic.base_url", "default")),
                ("llm.bedrock.region", self.llm.aws_region or "(not set)", g("llm.bedrock.region", "default")),
                ("llm.bedrock.profile", self.llm.aws_profile or "(default credential chain)", g("llm.bedrock.profile", "default")),
                ("agent.rm_id", self.rm_id, g("agent.rm_id", "default")),
                ("agent.default_top_n", str(self.default_top_n), g("agent.default_top_n", "default")),
                ("data.var_dir", str(self.var_dir), g("data.var_dir", "default")),
                ("data.db_path", str(self.db_path), g("data.db_path", "default"))]
        changed = {k: v for k, v in dataclasses.asdict(self.policy).items() if v != getattr(Policy(), k)}
        rows.append(("policy overrides", ", ".join(f"{k}={v}" for k, v in changed.items()) or "(none)", self.config_origin or "default"))
        return rows


# ---------------------------------------------------------------------------- file reading & validation
def _toml_loads(text: str, origin: str) -> dict[str, Any]:
    try:
        import tomllib  # Python 3.11+
    except ModuleNotFoundError:
        try:
            import tomli as tomllib  # type: ignore[no-redef]
        except ModuleNotFoundError as e:
            raise ConfigError("Reading a TOML config file needs Python 3.11+ or the 'tomli' package "
                              "(pip install tomli).") from e
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{origin}: invalid TOML: {e}") from e


def _read_config(path: str | Path | None, env: Mapping[str, str], autodiscover: bool) -> tuple[dict[str, Any], str, Path]:
    """-> (parsed data, origin label, directory that relative paths resolve against)."""
    chosen = path or env.get("CRM_CONFIG")
    if not chosen and not env.get("CRM_CONFIG_TOML") and autodiscover and Path(CONFIG_FILENAME).is_file():
        chosen = CONFIG_FILENAME
    if chosen:
        p = Path(chosen).expanduser()
        if not p.is_file():
            raise ConfigError(f"config file not found: {p}")
        return _toml_loads(p.read_text(encoding="utf-8"), str(p)), str(p), p.resolve().parent
    if env.get("CRM_CONFIG_TOML"):                            # inline TOML, e.g. injected from a secret store
        return _toml_loads(env["CRM_CONFIG_TOML"], "$CRM_CONFIG_TOML"), "$CRM_CONFIG_TOML", Path.cwd()
    return {}, "", Path.cwd()


_SCHEMA: dict[str, Any] = {
    "llm": {"provider": str, "model": str, "timeout_s": (int, float), "max_retries": int,
            "anthropic": {"api_key_env": str, "api_key_file": str, "base_url": str},
            "bedrock": {"region": str, "profile": str}},
    "agent": {"rm_id": str, "default_top_n": int},
    "data": {"var_dir": str, "db_path": str},
    "policy": None,                                           # validated against Policy's fields
}


def _validate_schema(data: dict[str, Any], origin: str, schema: dict[str, Any] | None = None, path: str = "") -> None:
    schema = _SCHEMA if schema is None else schema
    here = origin or "config"
    for key, val in data.items():
        full = f"{path}{key}"
        if key == "api_key" or key.endswith(("secret", "password", "token")):
            raise ConfigError(f"{here}: '{full}' - do not put secrets in the config file. Use api_key_env (the NAME of an "
                              "environment variable) or api_key_file (a path to a secret file) instead.")
        if key not in schema:
            raise ConfigError(f"{here}: unknown setting '{full}'. Allowed here: {', '.join(sorted(schema))}")
        want = schema[key]
        if want is None:
            continue
        if isinstance(want, dict):
            if not isinstance(val, dict):
                raise ConfigError(f"{here}: '{full}' must be a table ([{full}])")
            _validate_schema(val, origin, want, full + ".")
        elif not isinstance(val, want) or (isinstance(val, bool) and want is not bool):
            names = "/".join(t.__name__ for t in (want if isinstance(want, tuple) else (want,)))
            raise ConfigError(f"{here}: '{full}' must be {names} (got {type(val).__name__})")


def _num(name: str, value: Any, cast: type) -> Any:
    try:
        return cast(value)
    except (TypeError, ValueError) as e:
        raise ConfigError(f"{name} must be a number (got {value!r})") from e


def _policy_from(table: dict[str, Any], origin: str) -> Policy:
    here = origin or "config"
    base = Policy()
    fields = {f.name: type(getattr(base, f.name)) for f in dataclasses.fields(Policy)}
    out: dict[str, Any] = {}
    for k, v in table.items():
        if k not in fields:
            raise ConfigError(f"{here}: unknown policy setting 'policy.{k}'. Allowed: {', '.join(sorted(fields))}")
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ConfigError(f"{here}: 'policy.{k}' must be a number (got {type(v).__name__})")
        if fields[k] is int and float(v) != int(v):
            raise ConfigError(f"{here}: 'policy.{k}' must be a whole number")
        out[k] = fields[k](v)
    return dataclasses.replace(base, **out)


def _validate_settings(s: Settings) -> None:
    p = s.policy
    checks = [(0 <= p.value_threshold <= 100, "policy.value_threshold must be between 0 and 100"),
              (0 < p.min_propensity < 1, "policy.min_propensity must be between 0 and 1 (exclusive)"),
              (p.min_contact_gap_days >= 0, "policy.min_contact_gap_days must be >= 0"),
              (0 < p.pl_max_foir <= 1, "policy.pl_max_foir must be in (0, 1]"),
              (p.max_message_chars >= 100, "policy.max_message_chars must be >= 100"),
              (0 <= p.max_relaxations <= 5, "policy.max_relaxations must be between 0 and 5"),
              (1 <= s.default_top_n <= 25, "agent.default_top_n must be between 1 and 25"),
              (s.llm.timeout_s > 0, "llm.timeout_s must be > 0"),
              (0 <= s.llm.max_retries <= 10, "llm.max_retries must be between 0 and 10")]
    for ok, msg in checks:
        if not ok:
            raise ConfigError(msg)
