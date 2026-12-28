# Out-of-scope artifacts

Use only when the user explicitly invokes this skill for an artifact it does not own, such as a CCIP sender contract or a CRE workflow. The artifact is still the deliverable; a description of what another skill would do is not.

## Order of operations

1. Load the owning skill when it is available: `chainlink-ccip-skill` for CCIP, `chainlink-cre-skill` for CRE. Its rules override this page.
2. When the owning skill is unavailable, produce the artifact from this page and the user's inputs alone.
3. Never start setup or diagnostic collection for an out-of-scope request, and never send a Node API request to answer it.

## Live constants

Never emit an address, chain selector, router, LINK token, or other deployed value from memory. A remembered value is unverified and may be wrong for the requested lane or environment.

- Prefer a constructor parameter or an owner-set configuration value over a literal.
- When a literal is unavoidable, use an obvious placeholder such as `0x0000000000000000000000000000000000000000` or `uint64(0)` and label it as a placeholder to replace.
- Name the source that resolves each placeholder — the CCIP API, the CCIP Directory, or the owning skill — instead of guessing.

## CCIP sender floor

A CCIP sender is incomplete without these, regardless of which skill produced it:

- the router is a constructor argument, not a hard-coded address;
- the sender calls `IRouterClient.isChainSupported(destinationSelector)` and rejects an unsupported selector before `getFee` or `ccipSend`;
- `extraArgs` use the current `ExtraArgsCodec` V3 encoding, not the legacy `EVMExtraArgsV2`;
- the destination selector is validated before any send;
- the artifact is testnet-only and closes with the owning skill's wallet footer.

## Boundaries

- Keep the artifact testnet-only. Refuse a mainnet write artifact.
- Never sign, broadcast, deploy, or execute. Deliver code or a user-run command template.
- Never ask for, print, or embed a private key, signing secret, or credential value.
- State plainly which values are placeholders and what resolves them.
