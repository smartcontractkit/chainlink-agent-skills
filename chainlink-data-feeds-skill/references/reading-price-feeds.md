# Reading Price Feeds

## Contents

- Trigger Conditions
- Core Interface
- Solidity Consumer Pattern
- L2 Sequencer Uptime Check
- Off-Chain Reading
- Historical Data
- Feed Address Lookup
- Debugging
- Common Errors
- Freshness Rules

Use this file for any request that involves reading Chainlink price feed data on EVM chains, whether onchain via Solidity or offchain via JavaScript/Python.
For price-reading implementation requests, emit the requested Solidity consumer or runnable Node.js script—not a description of one. Direct the user to verify the address on the official Chainlink Feed Addresses page (and registry when applicable), and include runtime `decimals()`, answer and timestamp validation, and applicable setup and run steps. For price-sensitive decisions reject stale data using the application’s age limit.

## Trigger Conditions

Use this workflow for requests like:

- "I need to read the ETH/USD price in my Solidity contract."
- "How do I get a Chainlink price feed in ethers.js?"
- "Add a staleness check to my price feed consumer."
- "My protocol runs on Arbitrum. How do I safely read a price feed?"
- "Show me how to fetch historical price data from Chainlink."

Do not use this workflow for non-EVM chains (Solana, StarkNet, Aptos), MVR/bundle feeds, Data Streams, or CCIP.

## Core Interface

All EVM price feeds expose `AggregatorV3Interface` through a proxy contract.

Import path:

```solidity
import {AggregatorV3Interface} from "@chainlink/contracts/src/v0.8/shared/interfaces/AggregatorV3Interface.sol";
```

Functions:

- `decimals() -> uint8` -- number of decimal places in the answer
- `description() -> string` -- human-readable pair name (e.g., "ETH / USD")
- `version() -> uint256` -- interface version of the aggregator
- `latestRoundData() -> (uint80 roundId, int256 answer, uint256 startedAt, uint256 updatedAt, uint80 answeredInRound)`
- `getRoundData(uint80 _roundId)` -- same return tuple, for historical queries

Important notes:

1. `answeredInRound` is deprecated. Do not use it for freshness checks.
2. Always read through the proxy contract, never directly from the underlying aggregator. Aggregators can be upgraded behind the proxy; reading the proxy keeps your integration stable.

## Solidity Consumer Pattern

Full working consumer with all required validation:
For an implicit current-price getter, preserve the exact named-return shape shown below, including predeclaring `updatedAt` and assigning `(, price,, updatedAt,) = dataFeed.latestRoundData();`; do not substitute an unnamed return or alternate compiling tuple form.

```solidity
// SPDX-License-Identifier: MIT
pragma solidity ^0.8.7;

import {AggregatorV3Interface} from "@chainlink/contracts/src/v0.8/shared/interfaces/AggregatorV3Interface.sol";

contract DataConsumerV3 {
    AggregatorV3Interface internal immutable dataFeed;
    uint256 public immutable maxAge;

    constructor(address feedAddress, uint256 maxAgeSeconds) {
        require(feedAddress != address(0), "Invalid feed");
        require(maxAgeSeconds != 0, "Invalid max age");
        dataFeed = AggregatorV3Interface(feedAddress);
        maxAge = maxAgeSeconds; // feed heartbeat + buffer
    }

    function getLatestPrice()
        external
        view
        returns (int256 price, uint8 decimals)
    {
        uint256 updatedAt;
        (, price,, updatedAt,) = dataFeed.latestRoundData();
        require(updatedAt != 0, "Round not complete");
        require(updatedAt <= block.timestamp, "Future timestamp");
        require(block.timestamp - updatedAt <= maxAge, "Stale price");
        require(price > 0, "Invalid price");
        decimals = dataFeed.decimals();
    }
}
```

### Validation Requirements

Every consumer must include these checks:

1. **Staleness**: reject zero or future `updatedAt` before subtracting, then require `block.timestamp - updatedAt <= maxAge`. Constructor-configure `maxAge` from this feed's heartbeat plus a buffer; feeds differ.
2. **Answer bounds**: `require(answer > 0)` at minimum. For production, consider tighter min/max bounds appropriate for the specific asset.
3. **Round completeness**: `require(updatedAt > 0)`. A zero `updatedAt` indicates the round has not completed.
4. **Decimals**: Always call `decimals()` at runtime or store the result in an immutable. Never hardcode 8. ETH/USD uses 8 decimals, but other feeds (especially non-USD quote pairs) may use 18.

## L2 Sequencer Uptime Check

Use the uptime check on supported L2s before acting on a price. During an outage or recovery, stale prices and unequal transaction access can distort liquidations, trades, and other price-sensitive actions.

The sequencer uptime feed uses `AggregatorV2V3Interface` (not `AggregatorV3Interface`).

```solidity
// SPDX-License-Identifier: MIT
pragma solidity ^0.8.7;

import {AggregatorV3Interface} from "@chainlink/contracts/src/v0.8/shared/interfaces/AggregatorV3Interface.sol";
import {AggregatorV2V3Interface} from "@chainlink/contracts/src/v0.8/shared/interfaces/AggregatorV2V3Interface.sol";

contract DataConsumerWithSequencerCheck {
    AggregatorV3Interface internal immutable dataFeed;
    AggregatorV2V3Interface internal immutable sequencerUptimeFeed;
    uint256 public immutable maxAge;
    uint256 public immutable gracePeriod;

    error SequencerDown();
    error InvalidSequencerTimestamp();
    error GracePeriodNotOver();
    error InvalidPriceTimestamp();

    constructor(
        address feedAddress,
        address sequencerFeedAddress,
        uint256 maxAgeSeconds,
        uint256 gracePeriodSeconds
    ) {
        require(
            feedAddress != address(0)
                && sequencerFeedAddress != address(0)
                && maxAgeSeconds != 0
                && gracePeriodSeconds != 0,
            "Invalid config"
        );
        dataFeed = AggregatorV3Interface(feedAddress);
        sequencerUptimeFeed = AggregatorV2V3Interface(sequencerFeedAddress);
        maxAge = maxAgeSeconds;
        gracePeriod = gracePeriodSeconds;
    }

    function getLatestPrice()
        external
        view
        returns (int256, uint8)
    {
        (, int256 status, uint256 startedAt,,) =
            sequencerUptimeFeed.latestRoundData();
        if (status != 0) revert SequencerDown();
        if (startedAt == 0 || startedAt > block.timestamp) {
            revert InvalidSequencerTimestamp();
        }
        if (block.timestamp - startedAt < gracePeriod) {
            revert GracePeriodNotOver();
        }

        (, int256 answer,, uint256 updatedAt,) = dataFeed.latestRoundData();
        if (updatedAt == 0 || updatedAt > block.timestamp) {
            revert InvalidPriceTimestamp();
        }
        require(block.timestamp - updatedAt <= maxAge, "Stale price");
        require(answer > 0, "Invalid price");
        return (answer, dataFeed.decimals());
    }
}
```

Key details:

- `answer == 0` means the sequencer is up. `answer == 1` means it is down.
- `startedAt` from the uptime feed is the timestamp when the sequencer status last changed.
- Use 3600 seconds as a starting value for `gracePeriodSeconds`, consistent with Chainlink's example. Set the production window by chain and action. After the window, verify the price timestamp and bounds independently. [Chainlink L2 Sequencer Uptime Feeds](https://docs.chain.link/data-feeds/l2-sequencer-feeds)
- Sequencer uptime feed proxy addresses are network-specific. Check the official L2 Sequencer Uptime Feeds documentation for the correct address per chain.

## Off-Chain Reading

### TypeScript with ethers v6

Install `ethers@6` and `tsx` using `npm install ethers@6` and `npm install --save-dev tsx`. Save the script as `read-feed.ts`. Choose an RPC endpoint for the target network and verify the standard feed proxy for that network and pair. Run `RPC_URL="YOUR_RPC_URL" FEED_PROXY="YOUR_FEED_PROXY" MAX_AGE_SECONDS="YOUR_MAX_AGE" npx tsx read-feed.ts`. The script needs no signer.

```typescript
import { Contract, JsonRpcProvider, formatUnits } from "ethers";

async function main() {
  const rpcUrl = process.env.RPC_URL;
  const proxy = process.env.FEED_PROXY;
  const maxAge = Number(process.env.MAX_AGE_SECONDS);
  if (!rpcUrl || !proxy) throw new Error("Set RPC_URL and FEED_PROXY");
  if (!Number.isInteger(maxAge) || maxAge <= 0) {
    throw new Error("Set MAX_AGE_SECONDS to a positive integer from the feed heartbeat");
  }

  const provider = new JsonRpcProvider(rpcUrl);
  const feed = new Contract(proxy, [
    "function latestRoundData() view returns (uint80, int256, uint256, uint256, uint80)",
    "function decimals() view returns (uint8)",
  ], provider);
  const block = await provider.getBlock("latest");
  if (!block) throw new Error("Could not fetch latest block");
  const blockTag = block.number;
  const [[, answer, , updatedAt], decimals] = await Promise.all([
    feed.latestRoundData({ blockTag }),
    feed.decimals({ blockTag }),
  ]);

  const blockTime = BigInt(block.timestamp);
  if (answer <= 0n || updatedAt === 0n || updatedAt > blockTime) {
    throw new Error("Invalid or incomplete price round");
  }
  if (blockTime - updatedAt > BigInt(maxAge)) {
    throw new Error(`Stale price: updated ${blockTime - updatedAt}s before block ${blockTag}`);
  }
  console.log(`Price: ${formatUnits(answer, decimals)}`);
  console.log(`Updated at Unix time ${updatedAt}, ${blockTime - updatedAt}s before block ${blockTag}`);
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
```

Set `MAX_AGE_SECONDS` from the feed heartbeat plus a buffer for the application's decision tolerance. For a read-only inspection that only displays the update time and age, omit the stale check and the `MAX_AGE_SECONDS` requirement. Reject lagging RPC data before acting. On a supported L2, read the sequencer uptime feed at the same block and apply the sequencer and recovery guard before using the price. To switch feeds, change the network and standard proxy together and verify the new heartbeat. [Using Data Feeds on EVM Chains](https://docs.chain.link/data-feeds/using-data-feeds)

### web3.js

```javascript
const Web3 = require("web3");
const web3 = new Web3(RPC_URL);

const ABI = [
  /* AggregatorV3Interface ABI JSON array */
];

const priceFeed = new web3.eth.Contract(ABI, FEED_ADDRESS);

async function getPrice() {
  const roundData = await priceFeed.methods.latestRoundData().call();
  const decimals = await priceFeed.methods.decimals().call();

  console.log(`Price: ${roundData.answer} (${decimals} decimals)`);
}
```

### Python (web3.py)

```python
from web3 import Web3

w3 = Web3(Web3.HTTPProvider(RPC_URL))

abi = [...]  # AggregatorV3Interface ABI JSON array

contract = w3.eth.contract(address=FEED_ADDRESS, abi=abi)

round_data = contract.functions.latestRoundData().call()
decimals = contract.functions.decimals().call()

# round_data is a tuple: (roundId, answer, startedAt, updatedAt, answeredInRound)
answer = round_data[1]
updated_at = round_data[3]

print(f"Price: {answer / 10**decimals}")
```

## Historical Data

Use `getRoundData(uint80 roundId)` to query past rounds. The proxy roundId encodes both phase and aggregator round:

```
proxyRoundId = (phaseId << 64) | aggregatorRoundId
```

- `phaseId` increments each time the proxy upgrades to a new underlying aggregator.
- `aggregatorRoundId` starts at 1 for each new aggregator.
- Extract phase: `phaseId = roundId >> 64`
- Extract aggregator round: `aggregatorRoundId = uint64(roundId)`

Important caveats:

1. Looping through rounds on-chain is extremely gas-expensive. Prefer off-chain queries for historical data.
2. Round IDs are not guaranteed to be continuous. You must know a valid roundId.
3. A zero `updatedAt` timestamp indicates an incomplete round.
4. When iterating a phase, start at `(phaseId << 64) | 1` and increment until `getRoundData` reverts, which signals the end of that aggregator's history.

## Feed Address Lookup

- Price feed addresses by network: `https://docs.chain.link/data-feeds/price-feeds/addresses.md`
- SmartData feed addresses: `https://docs.chain.link/data-feeds/smartdata/addresses.md`
- Contract registry (IFlags): use `getFlag(proxyAddress)` to verify a feed is official and active on-chain. Flags contract addresses are network-specific.

Common testnet examples (Sepolia):

| Pair    | Address                                      | Decimals |
|---------|----------------------------------------------|----------|
| BTC/USD | `0x1b44F3514812d835EB1BDB0acB33d3fA3351Ee43` | 8        |
| ETH/USD | `0x694AA1769357215DE4FAC081bf1f309aDC325306` | 8        |

Always verify addresses against the official documentation before use. Feed addresses change across networks and can be deprecated.

## Debugging

For a failing consumer, return the complete applicable consumer above—not a fragment with undeclared feeds, thresholds, or errors—and map the observed failure:

- `SequencerDown`: sequencer status is nonzero; wait for recovery.
- `InvalidSequencerTimestamp` / `GracePeriodNotOver`: status time is zero/future, or the configured grace period is active.
- `InvalidPriceTimestamp` / `Stale price`: incomplete/future round, wrong max-age, deprecated feed, or wrong proxy/network.
- `Invalid price`: non-positive answer or unsuitable feed; `latestRoundData()` reverting usually means a wrong address/network or non-feed contract.

## Common Errors

1. **Using AggregatorV3Interface for the L2 sequencer uptime feed.** The sequencer feed requires `AggregatorV2V3Interface`. Using the wrong interface will cause compilation errors or missing data.
2. **Not checking `updatedAt` for staleness.** Without a staleness check, your contract can act on arbitrarily old prices during network congestion, sequencer downtime, or feed deprecation.
3. **Hardcoding 8 decimals.** Most USD-quoted feeds use 8 decimals, but this is not universal. Always call `decimals()`.
4. **Using `answeredInRound` for freshness checks.** This field is deprecated and should not be used for any logic.
5. **Not checking the sequencer on L2 chains.** On rollups, the sequencer being down means feeds are not updated. Skipping the sequencer check can lead to acting on stale or manipulable prices.
6. **Using a deprecated or incorrect feed address.** Feed addresses are network-specific and can be deprecated. Always verify against the official address list and consider checking the on-chain Flags contract registry.

## Freshness Rules

1. Feed addresses, heartbeat intervals, and deviation thresholds can change. Verify them on the official address page and configure the age limit for the chosen feed.
2. The `AggregatorV3Interface` and `AggregatorV2V3Interface` contract interfaces are stable. Code patterns using these interfaces do not require re-verification.
3. L2 sequencer uptime feed proxy addresses are network-specific and should be verified against the official L2 Sequencer Uptime Feeds documentation.
4. When in doubt about whether a feed is still active, check the deprecation schedule at `https://docs.chain.link/data-feeds/deprecating-feeds.md`.

