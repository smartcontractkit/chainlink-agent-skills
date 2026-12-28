# CCIP data-only messaging example

Use this example on a **CCIP 2.0 EVM testnet lane** when the integration sends data to a single destination chain and pays fees in native currency. Pin `@chainlink/contracts-ccip@2.0.0`. It uses native fees, exact payment and full finality with a Router-authenticated receiver and one authorized source-selector-and-sender pair. The owner selects the destination receiver at send time. For a pre-2.0 lane, use the lane's documented legacy encoding and compatible receiver version.

```solidity
// SPDX-License-Identifier: MIT
pragma solidity 0.8.24;

import {IRouterClient} from "@chainlink/contracts-ccip/contracts/interfaces/IRouterClient.sol";
import {CCIPReceiver} from "@chainlink/contracts-ccip/contracts/applications/CCIPReceiver.sol";
import {Client} from "@chainlink/contracts-ccip/contracts/libraries/Client.sol";
import {ExtraArgsCodec} from "@chainlink/contracts-ccip/contracts/libraries/ExtraArgsCodec.sol";

contract OneLaneSender {
    error InvalidConfiguration();
    error Unauthorized();
    error WrongFee(uint256 expected);

    event MessageSent(bytes32 indexed messageId);

    address public immutable owner = msg.sender;
    IRouterClient public immutable router;
    uint64 public immutable destinationSelector;
    uint32 public immutable destinationGasLimit;

    constructor(address sourceRouter, uint64 selector, uint32 gasLimit) {
        if (sourceRouter == address(0) || selector == 0 || gasLimit == 0) {
            revert InvalidConfiguration();
        }
        router = IRouterClient(sourceRouter);
        destinationSelector = selector;
        destinationGasLimit = gasLimit;
    }

    function quote(address receiver, bytes calldata payload) external view returns (uint256) {
        return router.getFee(destinationSelector, _message(receiver, payload));
    }

    function send(address receiver, bytes calldata payload) external payable returns (bytes32 id) {
        if (msg.sender != owner) revert Unauthorized();
        Client.EVM2AnyMessage memory message = _message(receiver, payload);
        uint256 fee = router.getFee(destinationSelector, message);
        if (msg.value != fee) revert WrongFee(fee);
        id = router.ccipSend{value: fee}(destinationSelector, message);
        emit MessageSent(id);
    }

    function _message(address receiver, bytes calldata payload)
        private view returns (Client.EVM2AnyMessage memory)
    {
        if (receiver == address(0) || !router.isChainSupported(destinationSelector)) {
            revert InvalidConfiguration();
        }
        return Client.EVM2AnyMessage({
            receiver: abi.encode(receiver),
            data: payload,
            tokenAmounts: new Client.EVMTokenAmount[](0),
            feeToken: address(0),
            extraArgs: ExtraArgsCodec._getBasicEncodedExtraArgsV3BlockDepth(destinationGasLimit, 0)
        });
    }
}

contract OneLaneReceiver is CCIPReceiver {
    error InvalidSource();
    event MessageReceived(bytes32 indexed messageId, bytes payload);

    uint64 public immutable sourceSelector;
    address public immutable sourceSender;

    constructor(address destinationRouter, uint64 selector, address sender)
        CCIPReceiver(destinationRouter)
    {
        if (selector == 0 || sender == address(0)) revert InvalidSource();
        sourceSelector = selector;
        sourceSender = sender;
    }

    function _ccipReceive(Client.Any2EVMMessage memory message) internal override {
        if (message.sourceChainSelector != sourceSelector || message.sender.length != 32
            || abi.decode(message.sender, (address)) != sourceSender || message.destTokenAmounts.length != 0) {
            revert InvalidSource();
        }
        emit MessageReceived(message.messageId, message.data);
    }
}
```

Configure the source sender first with its Router, destination selector and tested callback gas limit. Configure the receiver with its own Router, the source selector and the deployed sender contract address. Quote with the exact receiver and payload. Pay the quoted amount in native currency from the owner wallet and requote if it changes. Track the message ID through the CCIP API (or the Explorer link for humans) and confirm the receiver event. Close the user's source answer with the wallet footer from the main boundary.

[Arbitrary data tutorial](https://docs.chain.link/ccip/evm/tutorials/application-developers/send-arbitrary-data) · [Extra args](https://docs.chain.link/ccip/concepts/architecture/message-configuration-extraargs) · [CCIPReceiver](https://docs.chain.link/ccip/evm/api-reference/v2.0.0/ccip-receiver)
