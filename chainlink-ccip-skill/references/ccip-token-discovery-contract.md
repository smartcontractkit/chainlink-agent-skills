# Read-only CCIP token discovery

For a Solidity discovery request, use the source Router to check the direction and enumerate a bounded page from the Token Admin Registry for that deployment. Return the pool check alongside each token. An empty page is the end of the registry inventory. A zero pool is absent or delisted, and the pool's lane flag establishes only its configured remote-chain support. API status, balances, pool permissions and rate limits can still affect delivery. The portable Router interface has no token enumeration. Legacy `getSupportedTokens(uint64)` is deprecated and should be mentioned only when that specific deployed ABI is confirmed.

```solidity
// SPDX-License-Identifier: MIT
pragma solidity ^0.8.24;

interface IRouterSupport {
    function isChainSupported(uint64 destinationSelector) external view returns (bool);
}

interface ITokenRegistry {
    function getAllConfiguredTokens(uint64 startIndex, uint64 maxCount)
        external view returns (address[] memory);
    function getPool(address token) external view returns (address);
}

interface IPoolSupport {
    function isSupportedChain(uint64 remoteSelector) external view returns (bool);
}

contract CCIPTokenDiscovery {
    error InvalidSourceContracts();
    error UnsupportedDestination(uint64 selector);

    struct TokenStatus {
        address token;
        address pool;
        bool poolSupportsDestination;
    }

    IRouterSupport public immutable router;
    ITokenRegistry public immutable registry;

    constructor(address sourceRouter, address sourceRegistry) {
        if (sourceRouter.code.length == 0 || sourceRegistry.code.length == 0) {
            revert InvalidSourceContracts();
        }
        router = IRouterSupport(sourceRouter);
        registry = ITokenRegistry(sourceRegistry);
    }

    function tokenPage(uint64 destinationSelector, uint64 startIndex, uint64 pageSize)
        external view returns (TokenStatus[] memory results)
    {
        if (!router.isChainSupported(destinationSelector)) {
            revert UnsupportedDestination(destinationSelector);
        }
        address[] memory tokens = registry.getAllConfiguredTokens(startIndex, pageSize);
        results = new TokenStatus[](tokens.length);
        for (uint256 i; i < tokens.length; ++i) {
            address pool = registry.getPool(tokens[i]);
            results[i] = TokenStatus({
                token: tokens[i],
                pool: pool,
                poolSupportsDestination: pool != address(0)
                    && IPoolSupport(pool).isSupportedChain(destinationSelector)
            });
        }
    }
}
```

Start at index zero with a small nonzero page size, advance by the number of returned entries, and keep entries whose pool supports the destination. Use a fixed block for a consistent view across pages. A reverting pool read signals a lookup failure and should be surfaced. Use the deployment's source Router, matching source registry and destination CCIP selector from official sources.

[Router API](https://docs.chain.link/ccip/evm/api-reference/v2.0.0/i-router-client) · [Token Admin Registry](https://docs.chain.link/ccip/evm/api-reference/v2.0.0/token-admin-registry) · [Pool inspection](https://docs.chain.link/ccip/tools/sdk/guides/cct/reference/inspecting-pools) · [Legacy Router API](https://docs.chain.link/ccip/v1/evm/api-reference/v1.5.0/i-router-client)
