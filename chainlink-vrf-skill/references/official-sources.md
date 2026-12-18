# VRF v2.5 Official Sources

Use these only when embedded references lack a required live detail. Prefer the `.md` endpoint because it returns compact Markdown.

| Topic | Official URL |
|---|---|
| Overview | https://docs.chain.link/vrf.md |
| Subscription consumer | https://docs.chain.link/vrf/v2-5/subscription/get-a-random-number.md |
| Direct-funded consumer | https://docs.chain.link/vrf/v2-5/direct-funding/get-a-random-number.md |
| V2 migration | https://docs.chain.link/vrf/v2-5/migration-from-v2.md |
| Billing | https://docs.chain.link/vrf/v2-5/billing.md |
| Networks, addresses, and key hashes | https://docs.chain.link/vrf/v2-5/supported-networks.md |
| Security | https://docs.chain.link/vrf/v2-5/security.md |
| Subscription UI | https://vrf.chain.link |

Contract sources live in [smartcontractkit/chainlink-evm](https://github.com/smartcontractkit/chainlink-evm). Use an available tagged `contracts-v*` [release](https://github.com/smartcontractkit/chainlink-evm/releases), not `develop`.

Package install:

```bash
npm install @chainlink/contracts
```

Import paths for the current package are in [subscription.md](subscription.md#dependencies).
