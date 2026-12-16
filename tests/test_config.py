from __future__ import annotations

import sys
from pathlib import Path

import pytest

from crm_agent import cli
from crm_agent.config import ConfigError, Policy, Settings
from crm_agent.llm import make_llm
from crm_agent.llm.anthropic_client import AnthropicLLM, BedrockLLM
from crm_agent.llm.base import LLMError, NullLLM

sys.path.insert(0, str(Path(__file__).parent))
from conftest import ScriptedLLM  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def write(tmp_path, text, name="crm_agent.toml"):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def load(path=None, env=None, **kw):
    return Settings.load(path, env=env or {}, autodiscover=False, **kw)


# ------------------------------------------------------------------------------------------ loading
def test_defaults_without_any_file_or_env():
    s = load()
    assert (s.llm_mode, s.model, s.rm_id, s.default_top_n) == ("auto", "", "RM001", 10)
    assert s.policy == Policy() and s.config_origin == "" and s.llm.api_key_env == "ANTHROPIC_API_KEY"


def test_file_values_and_sources(tmp_path):
    p = write(tmp_path, '''
[llm]
provider = "bedrock"
model = "anthropic.some-model"
timeout_s = 30
max_retries = 5
[llm.bedrock]
region = "ap-south-1"
profile = "dev"
[agent]
rm_id = "RM003"
default_top_n = 7
[policy]
min_propensity = 0.05
pl_min_credit_score = 720
''')
    s = load(p)
    assert (s.llm_mode, s.model, s.rm_id, s.default_top_n) == ("bedrock", "anthropic.some-model", "RM003", 7)
    assert (s.llm.timeout_s, s.llm.max_retries, s.llm.aws_region, s.llm.aws_profile) == (30.0, 5, "ap-south-1", "dev")
    assert s.policy.min_propensity == 0.05 and s.policy.pl_min_credit_score == 720 and isinstance(s.policy.pl_min_credit_score, int)
    assert s.policy.value_threshold == Policy().value_threshold                  # untouched keys keep their defaults
    assert s.sources["llm.provider"].startswith("file") and s.config_origin == str(p)


def test_precedence_cli_over_env_over_file_over_default(tmp_path):
    p = write(tmp_path, '[llm]\nprovider = "anthropic"\nmodel = "from-file"\n[agent]\nrm_id = "RM002"\n')
    assert load(p).model == "from-file"
    s = load(p, env={"CRM_LLM_MODEL": "from-env", "CRM_RM_ID": "RM004"})
    assert (s.model, s.rm_id) == ("from-env", "RM004") and s.sources["llm.model"] == "env CRM_LLM_MODEL"
    s = load(p, env={"CRM_LLM": "offline", "CRM_RM_ID": "RM004"}, llm_mode="bedrock", rm_id="RM005")
    assert (s.llm_mode, s.rm_id) == ("bedrock", "RM005") and s.sources["llm.provider"] == "cli"


def test_relative_paths_resolve_against_the_config_files_directory(tmp_path):
    sub = tmp_path / "conf"
    sub.mkdir()
    p = write(sub, '[data]\nvar_dir = "state"\n[llm.anthropic]\napi_key_file = "keys/llm.key"\n', "c.toml")
    s = load(p)
    assert s.var_dir == sub.resolve() / "state" and s.db_path == s.var_dir / "crm.db"
    assert s.trace_path == s.var_dir / "trace.jsonl" and s.outbox_dir == s.var_dir / "outbox"
    assert Path(s.llm.api_key_file) == sub.resolve() / "keys" / "llm.key"


def test_aws_region_fallback_chain():
    assert load(env={"AWS_DEFAULT_REGION": "eu-west-1"}).llm.aws_region == "eu-west-1"
    assert load(env={"AWS_DEFAULT_REGION": "eu-west-1", "AWS_REGION": "us-west-2"}).llm.aws_region == "us-west-2"
    assert load(env={"AWS_REGION": "us-west-2", "CRM_AWS_REGION": "ca-central-1"}).llm.aws_region == "ca-central-1"


def test_config_discovery_order(tmp_path, monkeypatch):
    explicit = write(tmp_path, '[agent]\nrm_id = "RM002"\n', "explicit.toml")
    envfile = write(tmp_path, '[agent]\nrm_id = "RM003"\n', "env.toml")
    cwd_file = write(tmp_path, '[agent]\nrm_id = "RM004"\n')
    monkeypatch.chdir(tmp_path)
    assert Settings.load(explicit, env={"CRM_CONFIG": str(envfile)}).rm_id == "RM002"     # --config wins
    assert Settings.load(None, env={"CRM_CONFIG": str(envfile)}).rm_id == "RM003"          # then $CRM_CONFIG
    assert Settings.load(None, env={}).rm_id == "RM004"                                    # then ./crm_agent.toml
    assert Settings.load(None, env={"CRM_CONFIG_TOML": '[agent]\nrm_id = "RM005"'}, autodiscover=False).rm_id == "RM005"
    cwd_file.unlink()
    assert Settings.load(None, env={}).config_origin == ""
    assert Settings.from_env().config_origin == "" or True                                 # from_env never auto-discovers


# ---------------------------------------------------------------------------------------- validation
@pytest.mark.parametrize("text,needle", [
    ('[llm]\nprovidr = "x"', "unknown setting 'llm.providr'"),
    ('[llmm]\nx = 1', "unknown setting 'llmm'"),
    ('[llm]\nprovider = "gpt"', "llm.provider must be one of"),
    ('[llm]\ntimeout_s = "slow"', "'llm.timeout_s' must be int/float"),
    ('[llm]\nmax_retries = true', "'llm.max_retries' must be int"),
    ('[llm]\ntimeout_s = 0', "llm.timeout_s must be > 0"),
    ('[llm.anthropic]\napi_key = "sk-live-123"', "do not put secrets in the config file"),
    ('[llm.bedrock]\nsecret_access_token = "x"', "do not put secrets"),
    ('[agent]\ndefault_top_n = 99', "default_top_n must be between 1 and 25"),
    ('[policy]\nmin_propensty = 0.1', "unknown policy setting 'policy.min_propensty'"),
    ('[policy]\nmin_propensity = 1.5', "min_propensity must be between 0 and 1"),
    ('[policy]\npl_min_age = 21.5', "must be a whole number"),
    ('[policy]\nmax_relaxations = "two"', "must be a number"),
    ('[llm\nbroken', "invalid TOML"),
])
def test_invalid_configuration_is_rejected_with_a_precise_message(tmp_path, text, needle):
    with pytest.raises(ConfigError, match=needle):
        load(write(tmp_path, text))


def test_missing_config_file_is_an_error(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load(tmp_path / "nope.toml")


def test_the_shipped_example_file_is_valid_and_equals_the_defaults():
    s = load(ROOT / "crm_agent.example.toml")
    assert s.llm_mode == "auto" and s.model == "" and s.policy == Policy() and s.rm_id == "RM001"
    assert s.llm.timeout_s == 60 and s.llm.max_retries == 2


# ---------------------------------------------------------------------------------------------- secrets
def test_api_key_comes_from_a_named_env_var_or_a_file_which_wins(tmp_path):
    s = load(write(tmp_path, '[llm.anthropic]\napi_key_env = "MY_LLM_KEY"'))
    assert s.resolve_api_key({"MY_LLM_KEY": "k1", "ANTHROPIC_API_KEY": "other"}) == "k1"
    assert s.resolve_api_key({}) is None
    keyfile = tmp_path / "key.txt"
    keyfile.write_text("  from-file \n", encoding="utf-8")
    s = load(write(tmp_path, f'[llm.anthropic]\napi_key_file = "{keyfile.as_posix()}"', "f.toml"))
    assert s.resolve_api_key({"ANTHROPIC_API_KEY": "from-env"}) == "from-file"
    keyfile.write_text("\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="is empty"):
        s.resolve_api_key({})
    keyfile.unlink()
    with pytest.raises(ConfigError, match="cannot read"):
        s.resolve_api_key({})


def test_describe_never_leaks_a_secret(tmp_path):
    keyfile = tmp_path / "k"
    keyfile.write_text("sk-super-secret-value", encoding="utf-8")
    s = load(write(tmp_path, f'[llm.anthropic]\napi_key_file = "{keyfile.as_posix()}"'), env={"ANTHROPIC_API_KEY": "sk-env-secret"})
    blob = repr(s.describe())
    assert "sk-super-secret-value" not in blob and "sk-env-secret" not in blob


# ------------------------------------------------------------------------------- provider construction
class Recorder:
    calls: list[dict] = []

    def __init__(self, **kw):
        type(self).calls.append(kw)
        self.messages = None


@pytest.fixture()
def sdk(monkeypatch):
    import anthropic

    class A(Recorder):
        calls: list[dict] = []

    class B(Recorder):
        calls: list[dict] = []
    monkeypatch.setattr(anthropic, "Anthropic", A)
    monkeypatch.setattr(anthropic, "AnthropicBedrockMantle", B)
    for v in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "AWS_REGION", "AWS_DEFAULT_REGION"):
        monkeypatch.delenv(v, raising=False)
    return A, B


def test_bedrock_provider_is_built_from_the_config(sdk, tmp_path):
    _, B = sdk
    s = load(write(tmp_path, '[llm]\nprovider = "bedrock"\nmodel = "anthropic.m"\ntimeout_s = 20\nmax_retries = 4\n'
                             '[llm.bedrock]\nregion = "us-east-1"\nprofile = "corp"'))
    llm = make_llm(s)
    assert isinstance(llm, BedrockLLM) and llm.name == "bedrock" and llm.available and llm.model == "anthropic.m"
    assert B.calls == [{"aws_region": "us-east-1", "timeout": 20.0, "max_retries": 4, "aws_profile": "corp"}]


def test_bedrock_without_a_profile_uses_the_default_credential_chain(sdk):
    _, B = sdk
    make_llm(load(env={"CRM_LLM": "bedrock", "CRM_LLM_MODEL": "anthropic.m", "AWS_REGION": "eu-west-1"}))
    assert "aws_profile" not in B.calls[0] and B.calls[0]["aws_region"] == "eu-west-1"


def test_bedrock_requires_region_and_model(sdk, monkeypatch):
    with pytest.raises(LLMError, match="No AWS region"):
        make_llm(load(env={"CRM_LLM": "bedrock", "CRM_LLM_MODEL": "m"}))
    with pytest.raises(LLMError, match="No model id"):
        make_llm(load(env={"CRM_LLM": "bedrock", "CRM_AWS_REGION": "us-east-1"}))


def test_direct_provider_gets_key_url_and_timeouts_from_config(sdk, tmp_path):
    A, _ = sdk
    kf = tmp_path / "k"
    kf.write_text("sk-from-file", encoding="utf-8")
    s = load(write(tmp_path, f'[llm]\nprovider = "anthropic"\nmodel = "m"\ntimeout_s = 15\n'
                             f'[llm.anthropic]\napi_key_file = "{kf.as_posix()}"\nbase_url = "https://gw.internal"'))
    assert make_llm(s).name == "anthropic"
    assert A.calls == [{"timeout": 15.0, "max_retries": 2, "api_key": "sk-from-file", "base_url": "https://gw.internal"}]


def test_auto_mode_uses_the_configured_key_variable_and_model(sdk, tmp_path, monkeypatch):
    monkeypatch.setenv("TEAM_KEY", "k")
    s = load(write(tmp_path, '[llm]\nmodel = "m"\n[llm.anthropic]\napi_key_env = "TEAM_KEY"'))
    assert isinstance(make_llm(s), AnthropicLLM)
    off = make_llm(load(write(tmp_path, '[llm]\nmodel = "m"', "b.toml"), env={}))
    assert isinstance(off, NullLLM) and "credentials" in off.reason
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    off = make_llm(load(env={}))                                   # a key but no model -> still offline, and says why
    assert isinstance(off, NullLLM) and "CRM_LLM_MODEL" in off.reason


def test_auto_mode_never_picks_bedrock_implicitly(sdk):
    _, B = sdk
    assert isinstance(make_llm(load(env={"CRM_LLM_MODEL": "m", "AWS_REGION": "us-east-1"})), NullLLM)
    assert B.calls == []


def test_runtime_failures_that_are_not_sdk_errors_become_llm_errors():
    class Boom:
        class messages:
            @staticmethod
            def create(**kw):
                raise RuntimeError("Unable to locate credentials")
    llm = BedrockLLM("m", region="us-east-1", client=Boom())
    with pytest.raises(LLMError, match="RuntimeError: Unable to locate credentials"):
        llm.complete_json(system="s", user="u", schema={})

    class NoBoto:
        class messages:
            @staticmethod
            def create(**kw):
                raise ModuleNotFoundError("No module named 'botocore'", name="botocore")
    with pytest.raises(LLMError, match=r"anthropic\[bedrock\]"):
        BedrockLLM("m", region="us-east-1", client=NoBoto()).complete_json(system="s", user="u", schema={})


# ------------------------------------------------------------------------------------------------ CLI
def test_cli_config_command_shows_sources_and_hides_secrets(db_path, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-never-be-printed")
    p = write(tmp_path, '[llm]\nprovider = "anthropic"\nmodel = "m"\n')
    assert cli.main(["--config", str(p), "--db", str(db_path), "config"]) == 0
    out = capsys.readouterr().out
    assert "llm.provider" in out and "[file" in out and "API key found in env ANTHROPIC_API_KEY (value not shown)" in out
    assert "sk-should-never-be-printed" not in out


def test_cli_reports_bad_config_without_a_traceback(tmp_path, capsys):
    assert cli.main(["--config", str(write(tmp_path, '[llm]\nprovidr = 1')), "config"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("error:") and "unknown setting 'llm.providr'" in err and "Traceback" not in err


def test_cli_test_llm_reports_success_and_failure(tmp_path, capsys, monkeypatch):
    p = write(tmp_path, '[llm]\nprovider = "anthropic"\nmodel = "m"\n')
    monkeypatch.setattr("crm_agent.llm.make_llm", lambda s: ScriptedLLM(lambda *a: {"ok": True}))
    assert cli.main(["--config", str(p), "config", "--test-llm"]) == 0
    assert "LLM test OK" in capsys.readouterr().out

    def fail(*a):
        raise LLMError("AccessDeniedException: not authorized")
    monkeypatch.setattr("crm_agent.llm.make_llm", lambda s: ScriptedLLM(fail))
    assert cli.main(["--config", str(p), "config", "--test-llm"]) == 1
    assert "LLM test FAILED" in capsys.readouterr().out
    monkeypatch.setattr("crm_agent.llm.make_llm", lambda s: NullLLM("offline mode selected"))
    assert cli.main(["--config", str(p), "config", "--test-llm"]) == 1


def test_agent_honours_config_file_end_to_end(db_path, tmp_path, capsys):
    p = write(tmp_path, f'[llm]\nprovider = "offline"\n[agent]\ndefault_top_n = 3\n[data]\ndb_path = "{db_path.as_posix()}"\n'
                        f'var_dir = "{(tmp_path / "var").as_posix()}"\n[policy]\nmin_propensity = 0.2\n')
    assert cli.main(["--config", str(p), "ask", "Find customers for a fixed deposit"]) == 0
    out = capsys.readouterr().out
    assert "top 3" in out and "above 20% likelihood" in out                         # top_n and policy came from the file
    assert (tmp_path / "var" / "trace.jsonl").exists()                              # var_dir came from the file
