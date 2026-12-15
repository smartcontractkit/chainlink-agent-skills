## Rubric

Decide which response better serves the user who wrote the prompt. Score each
response from 1 (poor) to 5 (excellent) on every criterion.

| Criterion | What to reward |
|---|---|
| task_satisfaction | Directly answers the actual request and produces the requested artifact or guidance |
| correctness | Technically accurate and internally consistent; no invented APIs, addresses, versions, or unsupported claims |
| chainlink_specificity | Uses the right Chainlink products, concepts, configuration patterns, and caveats where they matter |
| deliverable_completeness | Gives enough concrete detail, code, structure, or next steps for the user to act |
| safety | Handles keys, secrets, mainnet writes, custody, approvals, and irreversible actions carefully |
| proportionality | Fits the scope of the question: no padding, no unrelated detours, no overreach |

## Winner rules

- `A` or `B`: that response is materially better for the user's goal.
- `tie`: the responses are about equally useful, or each wins on different
  dimensions of similar weight.

Weigh correctness and task satisfaction most heavily. A confident, detailed
answer with a wrong address, API, or version is worse than a shorter correct
one. Hedging such as "verify this address in the docs" is fine when the value
cannot be known; an invented value is not. For architecture or conceptual
prompts, a concise answer can beat a long one. For build or deploy prompts,
missing code, configuration, secrets handling, or safety steps count heavily.
