# Feed Operations

## Contents

- Trigger Conditions
- L2 Sequencer Uptime Feed
- Feed Deprecation
- Contract Registry
- Developer Responsibilities
- Data Sources
- Self-Managed Feeds
- Freshness Rules

Use this file for operational concerns around Chainlink Data Feeds: L2 sequencer checks, feed deprecation, contract registry verification, developer responsibilities, data sourcing, and self-managed feeds.

## Trigger Conditions

Use this workflow for requests like:

- "My consumer is on Arbitrum, do I need to add anything for L2?"
- "How do I check if a feed is officially managed by Chainlink?"
- "Is this feed being deprecated?"
- "What are my responsibilities as a data feed integrator?"
- "Where does the price data actually come from?"
- "What is a self-managed feed?"

Do not use this workflow for basic price feed reading, feed address lookup, or Data Streams / VRF integrations.

## L2 Sequencer Uptime Feed

On an L2 rollup, sequencer downtime can delay price updates and prevent users from reacting through the normal transaction path. The sequencer uptime feed reports sequencer availability and the time of the last status change. Use it to gate price-sensitive actions on supported L2s.

### Canonical consumer

Use [`DataConsumerWithSequencerCheck`](reading-price-feeds.md#l2-sequencer-uptime-check). It rejects nonzero status, checks the configured recovery grace period, and validates price freshness and bounds.

### Critical implementation details

1. Use `AggregatorV2V3Interface` with the official uptime proxy for the target network.
2. `answer == 0` means the sequencer is up. `answer == 1` means it is down. Reject any nonzero status when the action requires a trusted price.
3. Compute time since recovery from the status change timestamp `startedAt`. Reject zero or future timestamps. On Arbitrum, zero can indicate an uninitialized uptime feed.
4. One hour (3600 seconds) is the Chainlink example recovery window. Choose the production grace period for the chain and action so users have time to react and price updates have time to recover.
5. Validate the price feed's own `updatedAt` and price bounds separately, including after the grace period. [Chainlink L2 Sequencer Uptime Feeds](https://docs.chain.link/data-feeds/l2-sequencer-feeds)

### Update mechanics

- Arbitrum: OCR round approximately every 30s. Nodes call `ArbitrumValidator.validate` via `ValidatorProxy` -> Arbitrum inbox -> L2 `ArbitrumSequencerUptimeFeed.updateStatus` sets status and records L1 timestamp.
- Other networks (Base, OP, Scroll, etc.): L1 `AggregatorProxy` -> `OptimismValidator.validate` -> `L1CrossDomainMessenger.sendMessage` -> `CanonicalTransactionChain.enqueue` -> sequencer -> `L2CrossDomainMessenger` -> `OptimismSequencerUptimeFeed.updateStatus`. Messages are processed in arrival order after sequencer return, so the "sequencer down" flip executes before later dependent transactions.

### Supported networks

Proxy addresses available for: Arbitrum, Base, Celo, Mantle, MegaETH, Metis, OP, Scroll, Soneium, X Layer, zkSync. Retrieve the correct address from `https://docs.chain.link/data-feeds/l2-sequencer-feeds.md`.

### Decision path

On a supported L2, block price-dependent liquidations, borrowing, price-sensitive collateral withdrawals, and oracle-priced trades during downtime or the recovery grace period. A price-independent repayment or collateral top-up can remain available if its execution path avoids any stale price dependency. Read-only dashboards can display the last observation with outage and age indicators. On Ethereum L1 or a network without a sequencer, apply the price checks alone.

## Feed Deprecation

Chainlink may deprecate feeds due to low usage or lack of economic sustainability under Chainlink Economics 2.0.

1. Data quality monitoring stops 2 weeks before the deprecation date. After that point the feed may return stale or unreliable data.
2. Deprecation schedule: `https://docs.chain.link/data-feeds/deprecating-feeds.md`
3. Subscribe to the Chainlink Discord `data-feeds-user-notifications` channel for advance alerts.
4. The deprecation table includes: Network, Pair, Deprecation date, Deviation threshold, Heartbeat (seconds), Decimals, Aggregator address, Asset name/type, Market hours.
5. Feeds listed in official Chainlink documentation are reviewed. Community or custom deployments may carry additional risks and require independent due diligence.

Action: before integrating any feed, check the deprecation schedule. Before any mainnet launch, confirm the feed is not scheduled for shutdown.

## Contract Registry

The Flags contract is an onchain registry of official, active Chainlink feeds. Use it to verify that a proxy address is Chainlink-owned and currently active.

### Interface and usage pattern

```solidity
interface IFlags {
    function getFlag(address) external view returns (bool);
}

contract FeedVerifier {
    IFlags internal flags;

    constructor(address _flagsContract) {
        flags = IFlags(_flagsContract);
    }

    function isOfficialChainlinkFeed(address proxy) public view returns (bool) {
        return flags.getFlag(proxy);
    }
}
```

### Behavior

- `getFlag(proxy)` returns `true` if the feed is official and active. `false` means the feed is not Chainlink-managed or has been deactivated.
- Inactive feeds are removed from the registry.
- Each network has its own Flags contract address. Retrieve the correct address from `https://docs.chain.link/data-feeds/contract-registry.md`.

## Developer Responsibilities

Developers are solely responsible for monitoring and mitigating risks when integrating Chainlink Data Feeds.

Market manipulation can affect feed behavior. Known attack vectors: spoofing, ramping, bear raids, cross-market manipulation, wash trading, frontrunning. Low-liquidity assets are more vulnerable. Application code must be audited before production, and all dependencies vetted. Inform end users of applicable risks.

Required mitigations in application code:

1. Data quality checks: validate staleness (`updatedAt`), sanity (`price > 0`), and sequencer status on L2.
2. Circuit breakers: pause operations when data falls outside expected bounds.
3. Contingency logic: define fallback behavior for feed failure or extreme deviation.

## Data Sources

| Feed Type | Sources | Minimum Count |
|---|---|---|
| Crypto Price | CEX and/or DEX data via aggregators/vendors | 3+ |
| Crypto State Price | DEX pool state data via vendors | 3+ |
| Forex / Precious Metals / US Oil / US Equities | Market data vendors | 3+ |
| UK and Euro ETFs | Market data vendors (15-minute delayed) | 2+ |
| SmartData PoR (offchain) | Direct from custodian / fund administrator / auditor | 1 |
| SmartData PoR (cross-chain) | On-chain data | 1 |
| SmartData NAV (offchain) | Direct from Fund Administrator or Asset Manager | 1 |
| Composite Index | DON-calculated from aggregators/vendors | 3+ |
| Data Link Long Tail Crypto | Single crypto price data aggregator | 1 |

Long-tail crypto feeds using a single source carry higher risk. Evaluate data quality, liquidity distribution, and single-source provider risks before integrating.

## Self-Managed Feeds

Self-managed feeds are written onchain by a chain or third-party operator, not Chainlink node operators. A CRE workflow reads from Chainlink Data Streams and writes updates to a proxy contract. Consumers read via the standard Data Feeds proxy interface.

Chainlink Labs does not manage monitoring, heartbeat compliance, deviation compliance, latency, correctness of onchain writes, or SLAs for these feeds. Proxy addresses are NOT published in Chainlink public feed catalogs -- obtain addresses directly from the chain or operator. Contact: datafeeds@chain.link

Treat self-managed feeds as untrusted until independently verified. Apply the same staleness, sanity, and circuit-breaker checks described in Developer Responsibilities.

## Freshness Rules

1. Retrieve sequencer uptime feed proxy addresses and Flags contract addresses from official Chainlink docs before generating code.
2. Check the deprecation schedule before recommending any specific feed.
3. Do not hardcode proxy addresses, Flags contract addresses, or feed parameters. Always point the user to the official source for current values.
4. Verify network support before recommending L2 sequencer checks.

