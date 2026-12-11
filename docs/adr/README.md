# Architecture decision records

| ADR | Title | Status |
|---|---|---|
| [0001](0001-region-and-claude-endpoint.md) | Region us-east-2 (project-assigned) and the bedrock-mantle Messages API | Accepted |
| [0002](0002-api-key-storage.md) | Anthropic API key in SSM Parameter Store | Accepted |
| [0003](0003-deterministic-cfdi-parse-first.md) | Parse the CFDI XML deterministically before any LLM call | Accepted |
| [0004](0004-eval-design.md) | Eval design: XML ground truth, synthetic + scanned + private sets | Accepted |
| [0005](0005-structured-outputs-and-fallback.md) | Structured outputs + business-rule validation + one fallback model | Accepted |
| [0006](0006-bedrock-runtime-instead-of-mantle.md) | Call Claude on Bedrock through bedrock-runtime, not bedrock-mantle | Accepted |
| [0007](0007-us-mexico-scope.md) | Scope is US–Mexico cross-border invoices, not Mexico only | Accepted |
| [0008](0008-default-model-haiku-with-sonnet-fallback.md) | Default extraction model: Haiku 5.5, with Sonnet 5.5 as fallback | Accepted |
| [0009](0009-m3-pipeline-design.md) | M3 pipeline: Bedrock via the Lambda role, one extract step, claim-then-process | Accepted (decision 1 changed by 0010) |
| [0010](0010-claude-api-while-bedrock-blocks-claude-5.md) | Lambda calls the Claude API while Bedrock blocks Claude 5.x; Bedrock stays a switch | Accepted |
| [0011](0011-guardrails-injection-and-pii.md) | Guardrails: prompt-injection test set, model-reported tripwire, data-free errors | Accepted |
| [0012](0012-posting-agent-read-only-tools.md) | Posting agent: read-only tools, forced tool loop, code checks every proposal | Accepted |
| [0013](0013-approval-by-email-and-safe-writes.md) | Approval by email (signed links, POST to act), one idempotent writer, vendor map, audit chain | Accepted |

Planned: Step Functions Standard vs SQS chain; agent proposes / executor writes; Claude API for
batch and server tools; Secrets Manager for QuickBooks tokens.
