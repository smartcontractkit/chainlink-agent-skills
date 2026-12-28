# CCIP Monitoring

Use for message lookup/search, lifecycle explanation, lane performance, and failed-message diagnosis on every family including Solana/Aptos. Use [ccip-api.md](ccip-api.md) first: it owns parameters, response schemas, versioned status, cursor rules, errors, and retry behavior. CLI is for users asking for commands; SDK examples are for monitoring integrations; `https://ccip.chain.link/` is the interactive fallback and the link for humans.

Sources: tools aggregate `https://docs.chain.link/ccip/tools/llms.txt`; API `https://docs.chain.link/ccip/tools/api/`; CLI `https://docs.chain.link/ccip/tools/cli/`; debugging `https://docs.chain.link/ccip/tools/cli/guides/debugging-workflow`.

## Surfaces

| Surface | Use |
|---|---|
| `GET /v2/messages/{messageId}` | One full message |
| `GET /v2/messages` | Search by sender, receiver, selectors, source transaction/token, or `q`; manual-exec readiness filters are failure-remediation-only |
| `GET /v2/messages/{messageId}/execution-inputs` | Read user manual-execution inputs only for a confirmed failed/ready message |
| `GET /v2/lanes`, `/v2/lanes/latency` | Existence and trimmed-median `totalMs` estimate |
| CLI `show`, `search messages`, `lane-latency` | Command-line equivalents |
| CLI `parse` | Decode errors, reverts, calldata, or events |

Use `--format json` for parsed CLI output. Normal lookup and monitoring report status and failure details only: do not mention manual-execution readiness, execution inputs, or `manual-exec` as a routine next step. Manual execution is a separate write considered only after current message data shows an actual failed message that is ready for it, never an agent-executed remediation.

## Workflow

### Find the message

1. Query the API first: `GET /messages/{messageId}`, or `GET /messages?sourceTransactionHash=<tx>` when only the transaction is known (this also handles several messages in one transaction). Explain that source confirmation means CCIP accepted the send, verification or commitment can still be pending, and destination execution success means the delivery completed.
2. If the ID was not recorded, check the source transaction receipt. Read the application's send event when it logs the message ID returned by `ccipSend`. Otherwise, decode the verified source OnRamp's event using its deployed ABI (`CCIPMessageSent` on 1.6/2.0 or `CCIPSendRequested` on 1.5). Indexed fields differ by version.
3. For destination execution, read the message's status and execution state from the API. On EVM, match the OffRamp's `ExecutionStateChanged` event to the exact message ID or read `getExecutionState(messageId)` on the identified destination OffRamp. The transaction can succeed while an individual message records `FAILURE`. On success, look for the receiver event or corresponding token receipt. If a fresh source transaction succeeded and the message is absent, allow for indexing lag and recheck.
4. For a failed message, open the destination execution trace or the OffRamp event's return data if available. Find the failing invocation and decode its revert against the deployed ABI. If the receiver callback failed, check its gas limit, source selector and sender allowlist, and payload encoding. Check the originating revert before attributing a failure to the callback.

Use `https://ccip.chain.link/` only as the interactive fallback and the link for humans; it is client-side rendered and not a data source. [Tracking messages](https://docs.chain.link/ccip/tools/sdk/guides/tracking-messages) · [CCIP 2.0 EVM events](https://docs.chain.link/ccip/evm/api-reference/v2.0.0/events) · [Execution states and failure causes](https://docs.chain.link/ccip/concepts/manual-execution)

### Programmatic lookup

- ID: `GET /messages/{messageId}`.
- Transaction: `GET /messages?sourceTransactionHash=<tx>`; this also handles several messages in one transaction.
- Sender/route/wallet listing: named `/messages` filters with cursor pagination; offer CLI search only when commands are wanted.
- Explain the state rather than echoing the enum. Fresh messages may be unindexed, so apply API backoff before declaring a problem.

### Lane and failure diagnosis

Use `/lanes` for existence and `/lanes/latency` for current performance; do not confuse either with token support, which [discovery](ccip-discovery.md) owns.

For an actual failure: read the message, check `status`, and decode the revert with CLI `parse`; explain the diagnosis before suggesting action. Check `readyForManualExecution` or execution inputs only after the current status confirms failure and the user is diagnosing remediation—never during ordinary status monitoring. Side-effecting remediation gets only a permitted user-run artifact after the main preflight, and mainnet remediation/artifacts are refused.

Treat API responses as current truth for state/metrics; use current CLI docs for commands and Explorer for explorer-style views. Never hardcode state, latency, or availability.
