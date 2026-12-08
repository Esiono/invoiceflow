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
