"""The AWS deployment files are code too: keep them syntactically valid and consistent with the application."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from crm_agent.config import Settings

AWS = Path(__file__).resolve().parent.parent / "deploy" / "aws"


def test_policy_and_task_definition_json_are_valid():
    for name in ("iam-bedrock-invoke-policy", "iam-ecs-task-role-policy", "iam-ecs-trust"):
        doc = json.loads((AWS / f"{name}.json").read_text(encoding="utf-8"))
        assert doc["Version"] == "2012-10-17" and doc["Statement"]
    pol = json.loads((AWS / "iam-ecs-task-role-policy.json").read_text(encoding="utf-8"))
    actions = {a for st in pol["Statement"] for a in ([st["Action"]] if isinstance(st["Action"], str) else st["Action"])}
    assert "bedrock-mantle:CreateInference" in actions and "ssmmessages:OpenDataChannel" in actions  # model call + ECS Exec


def test_ecs_task_definition_runs_the_live_view_and_configures_bedrock_via_env():
    td = json.loads((AWS / "ecs-task-definition.json").read_text(encoding="utf-8"))
    c = td["containerDefinitions"][0]
    env = {e["name"]: e["value"] for e in c["environment"]}
    assert td["requiresCompatibilities"] == ["FARGATE"] and td["networkMode"] == "awsvpc"
    assert c["command"][0] == "live" and c["portMappings"][0]["containerPort"] == 8765
    assert env["CRM_LLM"] == "bedrock" and env["CRM_VAR_DIR"] == "/data" and "CRM_LLM_MODEL" in env
    assert c["linuxParameters"]["initProcessEnabled"] is True
    # the only placeholders are the documented ones, and no secret is baked in
    assert set(re.findall(r"<([A-Z_]+)>", json.dumps(td))) == {"ACCOUNT_ID", "REGION", "BEDROCK_MODEL_ID"}
    assert "KEY" not in " ".join(env) and "secret" not in json.dumps(td).lower()


def test_sample_aws_config_loads_and_selects_bedrock():
    s = Settings.load(AWS / "crm_agent.aws.toml", env={}, autodiscover=False)
    assert s.llm_mode == "bedrock" and s.llm.aws_region and s.llm.aws_profile == ""


@pytest.fixture(scope="module")
def rendered_user_data():
    cfn_yaml = pytest.importorskip("cfnlint.decode.cfn_yaml")
    tpl = cfn_yaml.load(str(AWS / "ec2.yaml"))
    ud = tpl["Resources"]["Instance"]["Properties"]["UserData"]["Fn::Base64"]["Fn::Sub"]
    vals = {"RepoRef": "main", "RepoUrl": "https://example.com/org/repo.git", "LlmProvider": "bedrock",
            "ModelId": "anthropic.example", "AWS::Region": "us-east-1", "AWS::StackName": "crm-agent"}
    used = set(re.findall(r"\$\{([^}]+)\}", ud))
    assert used <= set(vals), f"template uses undeclared substitutions: {used - set(vals)}"
    return re.sub(r"\$\{([^}]+)\}", lambda m: vals[m.group(1)], ud), tpl


def test_ec2_user_data_is_valid_bash_and_writes_a_config_this_code_accepts(rendered_user_data, tmp_path):
    script, _ = rendered_user_data
    toml = re.search(r"<<'TOML'\n(.*?)\nTOML\n", script, re.S).group(1)
    s = Settings.load(env={"CRM_CONFIG_TOML": toml}, autodiscover=False)
    assert (s.llm_mode, s.model, s.llm.aws_region) == ("bedrock", "anthropic.example", "us-east-1")
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("bash not available")
    f = tmp_path / "userdata.sh"
    f.write_text(script, encoding="utf-8", newline="\n")
    r = subprocess.run([bash, "-n", str(f)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_ec2_template_has_no_inbound_access_and_least_privilege_defaults(rendered_user_data):
    _, tpl = rendered_user_data
    res = tpl["Resources"]
    assert "SecurityGroupIngress" not in res["SecurityGroup"]["Properties"]            # reach it via SSM only
    props = res["Instance"]["Properties"]
    assert props["MetadataOptions"]["HttpTokens"] == "required"                         # IMDSv2
    assert props["BlockDeviceMappings"][0]["Ebs"]["Encrypted"] is True
    assert tpl["Parameters"]["LlmProvider"]["Default"] == "offline"                      # safe default
    assert "Condition" in res["BedrockInvokePolicy"]                                      # Bedrock access only when asked for
    assert res["BedrockInvokePolicy"]["Properties"]["PolicyDocument"]["Statement"][0]["Action"] == "bedrock-mantle:CreateInference"
