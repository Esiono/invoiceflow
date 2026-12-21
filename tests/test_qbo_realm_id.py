"""QBO_REALM_ID is required: no sandbox company ID is baked into the scripts."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from invoiceflow.agent.qbo import require_realm_id

ROOT = Path(__file__).resolve().parents[1]
MESSAGE = "Set QBO_REALM_ID to your sandbox company ID"
SCRIPTS = ["qbo_accounts.py", "qbo_setup_accounts.py", "qbo_setup_mxn.py", "qbo_smoke.py"]


def test_realm_id_is_read_from_the_environment():
    assert require_realm_id({"QBO_REALM_ID": "123"}) == "123"


@pytest.mark.parametrize("env", [{}, {"QBO_REALM_ID": ""}, {"QBO_REALM_ID": "  "}])
def test_missing_realm_id_exits_with_the_message(env):
    with pytest.raises(SystemExit) as exc:
        require_realm_id(env)
    assert exc.value.code == MESSAGE


@pytest.mark.parametrize("script", SCRIPTS)
def test_scripts_exit_before_any_network_call_when_unset(script):
    env = {k: v for k, v in os.environ.items() if k != "QBO_REALM_ID"}
    run = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / script)],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert run.returncode != 0
    assert MESSAGE in run.stderr
