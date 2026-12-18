# VRF v2.5 Security and Best Practices

## Contents

- 1. Match Every Fulfillment by `requestId`
- 2. Choose Confirmations from Value at Risk
- 3. Forbid Rerolls
- 4. Freeze Outcome-Changing Inputs Before Requesting
- 5. Make `fulfillRandomWords` Non-reverting
- 6. Preserve Coordinator Authentication
- 7. Avoid ERC-4337 Accounts for Subscription Management
- 8. Maintain a Balance Buffer
- 9. Never Substitute Block Data
- 10. Measure and Buffer `callbackGasLimit`
- Paid Raffle Safety Contract
- Unbiased Winner Indices
- Focused Raffle Tests
- Official Dependency and Mock Coordinator API

Apply all ten guardrails. They protect different failure modes and are not optional substitutes for one another.

## 1. Match Every Fulfillment by `requestId`

Always bind each fulfillment to its originating commitment with `requestId`; never assume FIFO. Validators control transaction ordering, so requests A, B, C may fulfill C, A, B. Do not let arrival order drive user-significant behavior.

## 2. Choose Confirmations from Value at Risk

Set `requestConfirmations` high enough that a chain rewrite costs more than the application outcome. A validator cannot predict a VRF value but can attempt a reorg to obtain a fresh one. Higher confirmation counts improve reorg resistance at the cost of latency; there is no chain-independent universal value.

## 3. Forbid Rerolls

Never let any party repeat a randomness request for the same commitment or choose between results. Discarding an unfavorable result and trying again creates selection bias. Paid raffles must follow the complete [Paid Raffle Safety Contract](#paid-raffle-safety-contract).

## 4. Freeze Outcome-Changing Inputs Before Requesting

Record all inputs that can affect an outcome, close that input phase, and only then call `requestRandomWords`. Accept no further outcome-changing input until fulfillment; otherwise a reorg can pair the rerolled value with attacker-chosen inputs.

Snapshot the size of the outcome set too, not just its members. If selection reads a live array length or a mutable parameter, an observer who sees the pending fulfillment can change it in the same block and shift the outcome.

## 5. Make `fulfillRandomWords` Non-reverting

Keep the callback to bounded storage updates and events. VRF does not retry a reverted callback, so a revert loses the fulfillment. Move winner selection, payouts, and other complex or external work to a separate transaction or Chainlink Automation path.

A failed callback does not revert the fulfillment transaction. The coordinator calls the consumer through a low-level call with exactly `callbackGasLimit` gas, records the boolean result, and still charges the subscription. The fulfillment transaction succeeds and emits `RandomWordsFulfilled(requestId, outputSeed, subId, payment, nativePayment, success, onlyPremium)` with `success == false`. So an out-of-gas or reverting callback costs the request fee, leaves the request permanently unfulfilled, and is visible only through that event or the consumer's own state. Monitor `success` rather than assuming a fulfilled request means the consumer received the words.

```solidity
function fulfillRandomWords(uint256 requestId, uint256[] calldata randomWords)
    internal
    override
{
    RequestStatus storage request = s_requests[requestId];
    if (!request.exists || request.fulfilled || randomWords.length == 0) return;
    request.fulfilled = true;
    request.randomWords = randomWords;
    emit RandomnessFulfilled(requestId);
}
```

## 6. Preserve Coordinator Authentication

Inherit `VRFConsumerBaseV2Plus` for subscription consumers and implement only `fulfillRandomWords`. Its raw entry point is `rawFulfillRandomWords`, which verifies the caller is `s_vrfCoordinator`; never override it or bypass that check. The wrapper base uses the same `rawFulfillRandomWords` name and checks the wrapper address.

## 7. Avoid ERC-4337 Accounts for Subscription Management

Use an EOA or standard multisig. A pre-signed ERC-4337 `UserOperation` may be submitted by any bundler until expiry; if it executes inside a fulfillment callback, a subscription-management operation can no-op and delay or prevent the intended change.

## 8. Maintain a Balance Buffer

Keep the subscription balance well above its minimum, especially with concurrent consumers. A request is not balance-checked when it is made: if the balance is below the minimum, the request stays pending for up to 24 hours and then expires, and it processes automatically once you top up before expiry. Alert and refill before the balance approaches the minimum.

## 9. Never Substitute Block Data

Never use `block.prevrandao`, `block.difficulty`, `blockhash`, `block.timestamp`, or sender-derived hashes as randomness or a fallback. These sources are validator-influenceable. If VRF is unavailable, wait or revert.

RANDAO (`block.prevrandao`) is biasable because a proposer can skip a slot: https://stackoverflow.com/questions/73938799/chainlink-vrf-or-randao

## 10. Measure and Buffer `callbackGasLimit`

Measure the real callback on a testnet, add a 20–30% buffer, and keep the callback small. Too little gas makes it revert permanently; larger limits increase cost exposure. The maximum is 2,500,000, subject to the target network's live configuration at https://docs.chain.link/vrf/v2-5/supported-networks.md.

Measure with a Foundry test that fulfills through `VRFCoordinatorV2_5Mock` at the worst-case state. You cannot estimate the callback directly, because only the coordinator can call it. Budget from EVM costs: a cold zero-to-nonzero `SSTORE` is 22,100 gas, a warm clean zero-to-nonzero write is 20,000, and a warm clean nonzero-to-nonzero write is 2,900. Storing two words plus bookkeeping in a fresh mapping measures about 72,000 gas of callback body, so the common 100,000 default covers it with margin. For a loop, budget N fresh slots at roughly N × 22,100 gas.

The two funding methods differ in what an oversized limit costs. A subscription bills actual callback gas after fulfillment, so headroom is nearly free. Direct funding bills the full configured limit upfront, so every unused gas unit is money spent.

## Paid Raffle Safety Contract

A paid raffle must satisfy this entire contract:

1. Lock a nonempty, duplicate-free entrant set and every paid commitment before making exactly one randomness request for the round.
2. Bind the request ID to that locked round. Fulfillment ignores unknown, empty, repeated, or terminal-round callbacks and otherwise records the committed word with bounded, non-reverting state updates; winner selection and payouts happen later.
3. Select the winner with [`uniformIndex`](#unbiased-winner-indices) outside the callback, using the committed word and its deterministic expansion only. Never use raw modulo reduction, request replacement randomness, or let any party choose between outcomes.
4. Set a fixed timeout before requesting. After it expires, provide one terminal recovery path only while no random word is recorded or otherwise usable: cancel the whole round, or enter a state in which each player pulls their own refund. Make that path permissionless so anyone can trigger it once the deadline passes. Record the terminal state before external transfers, ensure all paid participants can recover their funds, and ignore late fulfillment.
5. Once randomness is recorded or otherwise usable, disable cancellation and refunds and finalize only the committed outcome. The operator must never re-request, reroll, or cancel after learning an outcome.
6. Derive the prize from a recorded per-round total, never from `address(this).balance`, which anyone can change with dust and which may hold funds reserved for refunds or other rounds. Credit the prize to a withdrawable balance and let the winner pull it, so a reverting or gas-griefing recipient cannot block settlement.

## Unbiased Winner Indices

Every winner-selection example must reduce a VRF word with rejection sampling outside the callback; a raw `word % entrantCount` is biased unless the entrant count divides $2^{256}$. Validate a nonzero bound first, lock a duplicate-free entrant set before requesting, and use the same committed word even when rejection requires deterministic expansion:

```solidity
error InvalidWinnerRange();

function uniformIndex(uint256 word, uint256 upperBound) internal pure returns (uint256) {
    if (upperBound == 0) revert InvalidWinnerRange();
    uint256 threshold = (type(uint256).max - upperBound + 1) % upperBound;
    uint256 nonce;
    while (word < threshold) {
        word = uint256(keccak256(abi.encode(word, nonce++)));
    }
    return word % upperBound;
}

uint256 winnerIndex = uniformIndex(storedRandomWord, entrants.length);
```

This derives one deterministic outcome from the original fulfillment; it is not a new VRF request or an operator-selectable reroll.

## Focused Raffle Tests

Generated raffle tests must separately cover empty `randomWords` without settlement or state corruption, invalid configuration, duplicate entries, a winner index outside the entrant range, repeated fulfillment, every reroll or replacement-request attempt, and the selected timeout cancellation or per-player pull-refund path. Prove paid participants cannot remain locked after the timeout, late fulfillment cannot revive a terminal round, and recovery cannot activate after randomness is recorded or otherwise usable.

## Official Dependency and Mock Coordinator API

Use the normal official `@chainlink/contracts` dependency or a tagged `smartcontractkit/chainlink-evm` contracts release for consumer bases, client libraries, interfaces, and mocks. Never vendor selected Chainlink source files. The subscription-consumer mock is:

```solidity
import {VRFCoordinatorV2_5Mock} from "@chainlink/contracts/src/v0.8/vrf/mocks/VRFCoordinatorV2_5Mock.sol";

// constructor(baseFee, gasPriceLink, weiPerUnitLink)
VRFCoordinatorV2_5Mock coordinator =
    new VRFCoordinatorV2_5Mock(0.1 ether, 1 gwei, 4113797966605025);
uint256 subId = coordinator.createSubscription();
coordinator.fundSubscription(subId, 10 ether);
coordinator.addConsumer(subId, address(consumer));
uint256 requestId = consumer.requestRandomWords(false);
coordinator.fulfillRandomWords(requestId, address(consumer));
```

Any `bytes32` key hash works with the mock. `fulfillRandomWords(requestId, consumer)` performs local fulfillment synchronously. This mock is for subscription consumers; direct-funding wrapper mocks are in the tagged [chainlink-evm](https://github.com/smartcontractkit/chainlink-evm) sources. The complete Foundry test and its constructor constants live in [`templates/starter-kit/test/VRFConsumerV2Plus.t.sol`](../templates/starter-kit/test/VRFConsumerV2Plus.t.sol).
