# Chainlink VRF Foundry Starter Kit

Use this complete VRF v2.5 subscription project for working-example, Foundry starter-kit, or runnable-project requests instead of inventing scaffolding.

```text
foundry.toml
remappings.txt
src/VRFConsumerV2Plus.sol
script/VRFConsumerV2Plus.s.sol
test/VRFConsumerV2Plus.t.sol
```

The test and script use `VRFCoordinatorV2_5Mock` from the dependency required by the [official-dependency rule](../../references/security-and-best-practices.md#official-dependency-and-mock-coordinator-api). Install the tagged release below; never vendor selected Chainlink consumer bases, interfaces, libraries, or mock source files.

## Install

```sh
forge install foundry-rs/forge-std
forge install smartcontractkit/chainlink-evm@contracts-v2.0.0
forge install openzeppelin/openzeppelin-contracts@v4.9.6
```

`remappings.txt` expects Chainlink under `lib/chainlink-evm/`, OpenZeppelin v4.9.6 under `lib/openzeppelin-contracts/`, and forge-std under `lib/forge-std/`.

The kit targets `contracts-v2.0.0`. To use `contracts-v1.5.0` with Foundry, install that tag and change the consumer base and client library imports to `vrf/dev/`. The script and test use `vrf/mocks/VRFCoordinatorV2_5Mock.sol` with either tag. See [Dependencies](../../references/subscription.md#dependencies).

## v2.5 Contract Rules

The consumer inherits `VRFConsumerBaseV2Plus`, requests through `VRFV2PlusClient.RandomWordsRequest`, stores its subscription ID as `uint256`, and receives `uint256[] calldata` in `fulfillRandomWords`. Encode `extraArgs` explicitly to select the payment asset. `ExtraArgsV1({nativePayment: false})` selects LINK and `true` selects the native coin. The subscription coordinator interprets empty `extraArgs` as LINK. Fund the subscription with the selected asset.

Before a live deployment, create and fund a subscription at https://vrf.chain.link and add the deployed consumer as an approved consumer. Legacy `VRFConsumerBaseV2`, `uint64` IDs, and positional requests do not compile against current coordinators.

## Default Network

The live branch of the script targets Ethereum Sepolia (`chainid 11155111`) and reads `SUBSCRIPTION_ID` from the environment:

```text
Coordinator: 0x9DdfaCa8183c41ad55329BdeeD9F6A8d53168B1B
500 gwei key hash: 0x787d74caea10b2b357790d5b5247c2f63d1d91572a9846f780606e4d953677ae
```

On every other chain, including local Anvil, the script deploys a mock, creates and funds a subscription, deploys and authorizes the consumer, and is runnable end-to-end. Verify live addresses and key hashes at https://docs.chain.link/vrf/v2-5/supported-networks before deploying.

## Commands

```sh
forge test

# Local dry run with the mock:
forge script script/VRFConsumerV2Plus.s.sol:DeployVRFConsumerV2Plus

# User-run Sepolia deployment with a funded subscription:
SUBSCRIPTION_ID=<your-sub-id> \
  forge script script/VRFConsumerV2Plus.s.sol:DeployVRFConsumerV2Plus \
  --rpc-url $SEPOLIA_RPC_URL --private-key $PRIVATE_KEY --broadcast
```

The tests cover the request path, mock fulfillment, the request event, owner-only access, and two callback invariants: a repeated fulfillment is ignored rather than reverting or overwriting the stored words, and a callback for an unknown `requestId` is ignored. Keep those two when you adapt the template; they are what make the callback safe against the coordinator's non-retrying delivery.

## Adapt the Template

Preserve these protocol requirements:

- The `VRFConsumerBaseV2Plus` base and import path.
- `s_vrfCoordinator.requestRandomWords(VRFV2PlusClient.RandomWordsRequest({...}))`, including `extraArgs` encoded by `VRFV2PlusClient._argsToBytes(VRFV2PlusClient.ExtraArgsV1(...))`.
- `uint256` subscription IDs and the `fulfillRandomWords(uint256, uint256[] calldata)` override.
- Coordinator addresses, key hashes, and dependency pins in `remappings.txt`; copy rather than retype them because a bad EIP-55 checksum does not compile.
- Untrusted fulfillment timing: randomness does not arrive in the request transaction and fulfillment order is not guaranteed.
- For any raffle, lottery, paid draw, or bounded winner selection, load and follow the complete [Paid Raffle Safety Contract](../../references/security-and-best-practices.md#paid-raffle-safety-contract), including its mandatory rejection-sampling algorithm and focused tests.

Replace these illustrative choices when the application differs:

- `RequestStatus`, `s_requests`, `requestIds`, and `lastRequestId`; store a derived winner, trait, or position instead when raw words are unnecessary.
- `RequestSent`, `RequestFulfilled`, `getRequestStatus`, the contract/file names, and `onlyOwner`; use the application's appropriate request authorization.

Tune these placeholders and explain the chosen values:

- `callbackGasLimit = 100_000`: size for the callback from a measured worst case, not a per-word guess; see [Measure and Buffer `callbackGasLimit`](../../references/security-and-best-practices.md#10-measure-and-buffer-callbackgaslimit). Under-sizing loses the fulfillment.
- `numWords = 2`: request only what is consumed, up to `VRFCoordinatorV2_5.MAX_NUM_WORDS`; one word can derive multiple values.
- `requestConfirmations = 3`: raise for greater reorg risk or value at risk. Read the minimum from your subscription coordinator's `s_config()`.

Reducing a word with `%` is biased unless the set size divides the word range; use rejection sampling when that bias matters.
