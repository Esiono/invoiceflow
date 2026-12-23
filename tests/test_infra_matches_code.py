"""Terraform must grant exactly the Bedrock models the code calls by default."""

import re
from pathlib import Path

from invoiceflow.extraction.claude_extract import DEFAULT_FALLBACK_TIER, DEFAULT_TIER
from invoiceflow.llm.client import MODEL_IDS

VARIABLES = Path(__file__).parents[1] / "infra" / "envs" / "dev" / "variables.tf"


def test_lambda_iam_allows_exactly_the_default_and_fallback_models():
    block = VARIABLES.read_text().split('variable "bedrock_models"')[1].split("\n}")[0]
    in_terraform = set(re.findall(r'"(anthropic\.[^"]+)"', block))
    in_code = {
        MODEL_IDS["bedrock"][tier].removeprefix("global.")
        for tier in (DEFAULT_TIER, DEFAULT_FALLBACK_TIER)
    }
    assert in_terraform == in_code


def test_every_lambda_handler_in_terraform_exists_in_code():
    import importlib

    infra = Path(__file__).parents[1] / "infra" / "envs" / "dev"
    text = "".join(p.read_text() for p in infra.glob("*.tf"))
    handlers = set(re.findall(r'handler\s*=\s*"(invoiceflow\.[\w.]+)"', text))
    assert len(handlers) == 5  # extract, propose, request-approval, approval-web, execute
    for dotted in handlers:
        module, _, func = dotted.rpartition(".")
        assert callable(getattr(importlib.import_module(module), func)), dotted


def test_workflow_error_names_match_the_code():
    from invoiceflow.handlers import approval_flow

    workflow = (Path(__file__).parents[1] / "infra" / "envs" / "dev" / "workflow.tf").read_text()
    assert (
        '"ProcessingError"' in workflow
        and approval_flow.ProcessingError.__name__ == "ProcessingError"
    )
    # The approval page rejects with error "Rejected"; the workflow must catch that name.
    assert 'ErrorEquals = ["Rejected"]' in workflow
    assert 'error="Rejected"' in Path(approval_flow.__file__).read_text()


def test_workflow_sends_the_run_id_to_propose_and_ends_a_duplicate_run():
    workflow = (Path(__file__).parents[1] / "infra" / "envs" / "dev" / "workflow.tf").read_text()
    assert '"execution_id.$" = "$$.Execution.Id"' in workflow
    assert 'StringEquals = "duplicate_run", Next = "Done"' in workflow


def test_workflow_approval_wait_matches_the_code():
    from invoiceflow.handlers import approval_flow

    workflow = (Path(__file__).parents[1] / "infra" / "envs" / "dev" / "workflow.tf").read_text()
    assert f"TimeoutSeconds = {approval_flow.APPROVAL_WAIT_SECONDS}" in workflow
