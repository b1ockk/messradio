# messradio

messradio watches new blocks on 1 or more EVM chains.
It reads every transaction in each new block.
A matching text input prints 2 lines on stdout.

Listening uses a websocket `newHeads` subscription from [web3.py](https://github.com/ethereum/web3.py).
The block header does not include transaction input.
The same socket loads the full block with `eth_getBlockByNumber`.
ABI decoding uses [eth-abi](https://github.com/ethereum/eth-abi).

## Flow

Startup opens `ws://` or `wss://` and subscribes to `newHeads`.
The current block number is then stored.
Blocks at or below that number are skipped.
Each later notification loads that block.
If the socket drops, the task waits `reconnect_seconds` and subscribes again.
Heights missed during the gap are loaded before the next wait.
One chain's failure does not stop the other chains.

```mermaid
flowchart TD
  ws["websocket newHeads"] --> head["new block number"]
  head --> tx["load full transactions"]
  tx --> plain["plaintext strategy"]
  tx --> abi["abi_string strategy"]
  plain --> gate{"recipient code size is 0"}
  gate -->|yes| out["print 2 lines"]
  gate -->|no| skip["skip"]
  abi --> one{"exactly 1 readable string"}
  one -->|yes| out
  one -->|no| skip
```

Sending one plaintext memo locally looks like this.

```mermaid
sequenceDiagram
  participant User
  participant Anvil
  participant Messradio
  User->>Anvil: cast send with UTF-8 data
  Anvil->>Messradio: newHeads on the websocket
  Messradio->>Anvil: eth_getBlockByNumber
  Messradio->>User: print the decoded text
```

## Two kinds of on-chain messages

The classifier follows Input Data Messages.
The paper is [Talking Transactions](https://arxiv.org/abs/2505.24724).
Related scanners are [Ethereham](https://github.com/dafthack/Ethereham) and [ethchat](https://github.com/kolyasapphire/ethchat).

That paper defines an on-chain message as UTF-8 input sent to an account with no code.
messradio implements that definition with the numbers below.

### Plaintext, kind `plaintext`

The whole `input` must be valid UTF-8.
After trimming, its length must be at least `min_chars`.
The default `min_chars` is 21.
A memo of 20 characters or fewer, such as `ST`, is skipped.
The letter count must be at least `min_letters`.
The default `min_letters` is 1.
The printable share must be at least `printable_ratio`.
The default `printable_ratio` is 0.98.
The length must be at most `max_chars`.
The default `max_chars` is 32768.
NUL, C0 controls, DEL, C1 controls, and bidi overrides fail immediately.
Private-use characters do not count as printable.
When `plaintext_requires_eoa` is true, the recipient code size must be 0.
Contract creation has no recipient, so it is skipped.
Input that has emoji and zero letters is skipped.
Calldata that starts with `data:,` is an inscription, so it is skipped.
A payload that is only a JSON object or array is skipped.

`cast from-utf8 "gm"` returns `0x676d`.
Those bytes are the transaction input.
The watcher decodes them to `gm`, then skips the memo because it is shorter than 21 characters.
`gm from b1ockk messradio` has 24 characters, so a recipient with code size 0 prints `kind=plaintext`.

### ABI string, kind `abi_string`

The first 4 bytes are the function selector.
The remaining body must be exactly one ABI `string`.
One string uses an offset word, a length word, and 32-byte padded data.
The body length must equal `64 + padded byte count`.
The text limits match the plaintext rules above.
The recipient may be a contract.

The selector for `post(string)` is `0x8ee93cf3`.
`hello abi from b1ockk messradio` is 31 bytes, which pads to 32 bytes.
The body length is `64 + 32 = 96`.
The full input length is `4 + 96 = 100`.
That call prints `kind=abi_string`.

```mermaid
flowchart TD
  input["read input"] --> empty{"byte count is 0"}
  empty -->|yes| normal["normal transaction"]
  empty -->|no| utf8{"whole input is readable UTF-8"}
  utf8 -->|yes| eoa{"recipient code size is 0"}
  eoa -->|yes| plain["plaintext"]
  eoa -->|no| normal
  utf8 -->|no| single{"body is exactly 1 string"}
  single -->|yes| abi["abi_string"]
  single -->|no| normal
```

### Samples

| Transaction | input | Result |
| --- | --- | --- |
| Plaintext `gm from b1ockk messradio` | `0x676d2066726f6d2062316f636b6b206d657373726164696f` | print `plaintext` |
| Transfer 1 ETH | empty | skip |
| `transfer(address,uint256)` | 68 bytes, many `0x00` | skip |
| `post(string) "hello abi from b1ockk messradio"` | 100 bytes, 1 string | print `abi_string` |
| `foo(string,uint256)` | more arguments after the string | skip |

Decoding `transfer` as a string raises `InvalidPointer`.
The strategy treats that error as a non-match.

## Modules

```mermaid
flowchart LR
  cli["cli.py"] --> config["config.py"]
  cli --> radio["radio.py"]
  radio --> client["client.py"]
  radio --> detector["strategies.py"]
  detector --> text["text.py"]
  radio --> sink["format.py"]
```

- `text.py` checks a string against the numeric text limits.
- `strategies.py` holds replaceable classifiers. Add `extract(tx)`, then register it in `STRATEGY_TYPES`.
- `client.py` opens the websocket, subscribes to `newHeads`, and caches `eth_getCode`.
- `radio.py` follows one subscription per chain. A lower head rewinds the cursor. One transaction hash is printed once.
- `cli.py` reads TOML and writes messages to stdout.

## Deploy

Install [uv](https://docs.astral.sh/uv/) and [Foundry](https://book.getfoundry.sh/getting-started/installation) once.
uv installs Python 3.12 from `.python-version` during sync.
Foundry provides `anvil` and `cast`.

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
curl -L https://foundry.paradigm.xyz | bash
foundryup
```

Clone the repo, install the locked dependencies, and copy the config.

```bash
git clone https://github.com/b1ockk/messradio.git
cd messradio
uv sync
cp config.example.toml config.toml
cp .env.example .env
```

`uv sync` reads `uv.lock` and creates `.venv`.
Leave `.env` empty to print messages only in the terminal.
Open 3 terminals in this directory, then follow Run.

## Config

Copy the example file.

```bash
cp config.example.toml config.toml
```

Each chain is one `[[chains]]` table.
`rpc_url` must start with `ws://` or `wss://`.
`start_block` is an inclusive first height.
Without `start_block`, only blocks after startup are read.
`reconnect_seconds` in the example is 1.
The code default is 1 second.
That is the wait before a dropped websocket is opened again.

## Telegram

Copy `.env.example` to `.env`.
Set `TELEGRAM_NOTIFIER_BOT_TOKEN` and `TELEGRAM_CHAT_ID` to send each memo.
Set `TELEGRAM_MESSAGE_THREAD_ID` to post into one forum topic.
Leave that value empty to send to the group's general chat.
Leave both token and chat id empty to print locally only.
A send failure is logged. The watcher keeps printing locally.
A lone URL, text with no sentence punctuation, an `ipfs` reference, `foundforyou.eth`, `foundinthepocket`, `foundinpocket`, `notice6428`, `airdrop`, and `We never ask for keys` are printed locally and not sent.
English text is skipped only when every period, comma, and semicolon lacks a following space.
One mark with a space is enough. Chinese punctuation needs no space.

## Run

Terminal 1 starts a local chain.
Anvil listens on port 8545 for both HTTP and websocket.

```bash
anvil
```

Terminal 2 starts the watcher.
Wait for `chain anvil caught up at block` on stderr.
Then send transactions from terminal 3.

```bash
uv run messradio --config config.toml
```

Terminal 3 sends a plaintext memo.
The recipient is Anvil account 0, which is also the sender.
That address has code size 0.
The key is Anvil's published test key.
`cast` uses the HTTP port. The watcher uses `ws://127.0.0.1:8545`.

```bash
cast send 0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266 \
  --private-key 0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80 \
  --rpc-url http://127.0.0.1:8545 \
  --data $(cast from-utf8 "gm from b1ockk messradio")
```

Terminal 2 prints:

```text
[anvil] block=1 kind=plaintext from=0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266 to=0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266 tx=0x...
gm from b1ockk messradio
```

This command sends one ABI string.
The recipient is Anvil account 1.

```bash
cast send 0x70997970C51812dc3A010C7d01b50e0d17dc79C8 \
  "post(string)" "hello abi from b1ockk messradio" \
  --private-key 0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80 \
  --rpc-url http://127.0.0.1:8545
```

Terminal 2 prints one `kind=abi_string` line and the text `hello abi from b1ockk messradio`.

These two transactions produce no `kind=` line.

```bash
cast send 0x70997970C51812dc3A010C7d01b50e0d17dc79C8 \
  --value 1ether \
  --private-key 0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80 \
  --rpc-url http://127.0.0.1:8545

cast send 0x70997970C51812dc3A010C7d01b50e0d17dc79C8 \
  "transfer(address,uint256)" 0x70997970C51812dc3A010C7d01b50e0d17dc79C8 1 \
  --private-key 0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80 \
  --rpc-url http://127.0.0.1:8545
```

Press Ctrl+C to stop the watcher.

## Tests

```bash
uv run pytest
```

The integration test starts anvil.
It sends the 4 `cast` transactions above.
Stdout must contain exactly 2 `kind=` records.
The watcher in that test connects with `ws://`.
