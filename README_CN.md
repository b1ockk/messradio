# messradio

messradio 监听 1 条或多条 EVM 链的新区块。
每个新区块里的每笔交易都会检查 `input`。
命中文本规则时，标准输出打印 2 行。

监听使用 [web3.py](https://github.com/ethereum/web3.py) 的 websocket `newHeads` 订阅。
区块头里没有交易 input。
同一条 socket 再用 `eth_getBlockByNumber` 读取完整区块。
ABI 解码使用 [eth-abi](https://github.com/ethereum/eth-abi)。

## 整体流程

启动时连接 `ws://` 或 `wss://`，并订阅 `newHeads`。
然后记录当前区块高度。
这个高度和更早的区块会跳过。
之后每个通知都会拉取对应区块。
socket 断开后，等待 `reconnect_seconds` 再重新订阅。
断开期间漏掉的高度会先补齐。
某条链失败时，其他链继续运行。

```mermaid
flowchart TD
  ws["websocket newHeads"] --> head["新区块高度"]
  head --> tx["读取完整交易"]
  tx --> plain["明文策略"]
  tx --> abi["ABI 字符串策略"]
  plain --> gate{"收款地址代码长度为 0"}
  gate -->|yes| out["打印 2 行"]
  gate -->|no| skip["不打印"]
  abi --> one{"恰好 1 个可读 string"}
  one -->|yes| out
  one -->|no| skip
```

本地发送一笔明文消息的过程如下。

```mermaid
sequenceDiagram
  participant User
  participant Anvil
  participant Messradio
  User->>Anvil: cast send with UTF-8 data
  Anvil->>Messradio: websocket newHeads
  Messradio->>Anvil: eth_getBlockByNumber
  Messradio->>User: print the decoded text
```

## 两类链上消息

分类参考 Input Data Message。
论文是 [Talking Transactions](https://arxiv.org/abs/2505.24724)。
同类扫描器还有 [Ethereham](https://github.com/dafthack/Ethereham) 和 [ethchat](https://github.com/kolyasapphire/ethchat)。

论文把链上消息定义成：收款人是普通账户，`input` 是 UTF-8 文本。
messradio 用下面的数字实现这个定义。

### 明文消息 `plaintext`

整段 `input` 必须是合法 UTF-8。
去掉首尾空白后，长度至少是 `min_chars`。
默认 `min_chars` 是 21。
去掉空白后不超过 20 个字符的内容不打印，例如 `ST`。
字母数量至少是 `min_letters`。
默认 `min_letters` 是 1。
可打印字符占比必须大于或等于 `printable_ratio`。
默认 `printable_ratio` 是 0.98。
总长度必须小于或等于 `max_chars`。
默认 `max_chars` 是 32768。
NUL、C0 控制符、DEL、C1 控制符、双向文本控制符会直接失败。
私有区字符不计入可打印字符。
`plaintext_requires_eoa = true` 时，收款地址的代码长度必须是 0。
合约创建交易没有收款人，所以不打印。
只有表情、没有字母的 `input` 不打印。
以 `data:,` 开头的铭文不打印。
整段内容只是 JSON 对象或数组时不打印。

`cast from-utf8 "gm"` 的结果是 `0x676d`。
这笔交易的 `input` 就是这两个字节。
程序把它解码成 `gm`，然后因为不足 21 个字符而丢弃。
`gm from b1ockk messradio` 有 24 个字符。收款地址没有代码时，输出 `kind=plaintext`。

### ABI 字符串消息 `abi_string`

`input` 的前 4 字节是函数选择子。
剩下的 body 必须刚好是 1 个 ABI `string`。
1 个字符串占用 1 个偏移字、1 个长度字，再加按 32 字节对齐的内容。
body 长度必须等于 `64 + 对齐后的字节数`。
文本规则与明文的长度、字母数、占比、控制符相同。
收款人可以是合约。

`post(string)` 的选择子是 `0x8ee93cf3`。
`hello abi from b1ockk messradio` 有 31 个字节，对齐后是 32 字节。
body 长度是 `64 + 32 = 96`。
整段 `input` 长度是 `4 + 96 = 100`。
这段调用会输出 `kind=abi_string`。

```mermaid
flowchart TD
  input["读取 input"] --> empty{"字节数是 0"}
  empty -->|yes| normal["普通交易"]
  empty -->|no| utf8{"整段是可读 UTF-8"}
  utf8 -->|yes| eoa{"收款地址代码长度是 0"}
  eoa -->|yes| plain["plaintext"]
  eoa -->|no| normal
  utf8 -->|no| single{"body 刚好是 1 个 string"}
  single -->|yes| abi["abi_string"]
  single -->|no| normal
```

### 样例

| 交易 | input | 结果 |
| --- | --- | --- |
| 明文 `gm from b1ockk messradio` | `0x676d2066726f6d2062316f636b6b206d657373726164696f` | 打印 `plaintext` |
| 转账 1 ETH | 空 | 不打印 |
| `transfer(address,uint256)` | 68 字节，含大量 `0x00` | 不打印 |
| `post(string) "hello abi from b1ockk messradio"` | 100 字节，1 个字符串 | 打印 `abi_string` |
| `foo(string,uint256)` | 第 1 个参数后面还有参数 | 不打印 |

`transfer` 作为字符串解码时，eth-abi 抛出 `InvalidPointer`。
策略把这个错误当成不匹配。

## 模块

```mermaid
flowchart LR
  cli["cli.py"] --> config["config.py"]
  cli --> radio["radio.py"]
  radio --> client["client.py"]
  radio --> detector["strategies.py"]
  detector --> text["text.py"]
  radio --> sink["format.py"]
```

- `text.py` 判断一段字符串是否达到文本阈值。
- `strategies.py` 放可替换策略。新规则实现 `extract(tx)`，再注册到 `STRATEGY_TYPES`。
- `client.py` 打开 websocket，订阅 `newHeads`，并缓存 `eth_getCode`。
- `radio.py` 每条链维持 1 个订阅。区块高度回退时，游标回退。同一笔交易哈希只打印 1 次。
- `cli.py` 读取 TOML，并把消息写到标准输出。

## 从 0 部署

先安装一次 [uv](https://docs.astral.sh/uv/) 和 [Foundry](https://book.getfoundry.sh/getting-started/installation)。
`uv sync` 会按 `.python-version` 安装 Python 3.12。
Foundry 提供 `anvil` 和 `cast`。

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
curl -L https://foundry.paradigm.xyz | bash
foundryup
```

克隆仓库，安装锁文件里的依赖，再复制配置。

```bash
git clone https://github.com/b1ockk/messradio.git
cd messradio
uv sync
cp config.example.toml config.toml
cp .env.example .env
```

`uv sync` 读取 `uv.lock`，并创建 `.venv`。
`.env` 留空时，消息只打印在终端。
在这个目录开 3 个终端，再按下面的启动步骤做。

## 配置

复制示例配置即可。

```bash
cp config.example.toml config.toml
```

每条链是一个 `[[chains]]` 表。
`rpc_url` 必须以 `ws://` 或 `wss://` 开头。
`start_block` 表示从这个高度开始，包含该高度。
不写 `start_block` 时，只处理启动之后的新区块。
示例里的 `reconnect_seconds` 是 1。
代码默认值是 1 秒。
这是 socket 断开后、再次连接前的等待时间。

## Telegram

把 `.env.example` 复制为 `.env`。
填写 `TELEGRAM_NOTIFIER_BOT_TOKEN` 和 `TELEGRAM_CHAT_ID` 后，每条消息会发出去。
填写 `TELEGRAM_MESSAGE_THREAD_ID` 则发到对应 topic。
这一项留空则发到群的普通消息。
token 和群 id 都留空则只在终端打印。
发送失败只写日志。终端打印继续。
只有一串网址、没有句号逗号或分号、带有 `ipfs`、`foundforyou.eth`、`foundinthepocket`、`foundinpocket`、`notice6428` 或 `airdrop`，以及包含 `We never ask for keys` 的内容，只在终端打印，不发到 Telegram。
英文只有在所有句号、逗号、分号后面都没有空格时才过滤。有一处带空格就保留。中文标点不需要空格。

## 启动

终端 1 启动本地区块链。
Anvil 在 8545 端口同时提供 HTTP 和 websocket。

```bash
anvil
```

终端 2 启动监听。
先看到 stderr 里的 `chain anvil caught up at block`。
再去终端 3 发交易。

```bash
uv run messradio --config config.toml
```

终端 3 发送明文消息。
收款人是 Anvil 的 0 号账户，也是发送者。
这个地址没有合约代码。
私钥是 Anvil 公开的测试私钥。
`cast` 走 HTTP。监听配置是 `ws://127.0.0.1:8545`。

```bash
cast send 0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266 \
  --private-key 0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80 \
  --rpc-url http://127.0.0.1:8545 \
  --data $(cast from-utf8 "gm from b1ockk messradio")
```

终端 2 打印：

```text
[anvil] block=1 kind=plaintext from=0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266 to=0xf39Fd6e51aad88F6F4ce6aB8827279cffFb92266 tx=0x...
gm from b1ockk messradio
```

再发送 1 个 ABI 字符串。
收款人是 Anvil 的 1 号账户。

```bash
cast send 0x70997970C51812dc3A010C7d01b50e0d17dc79C8 \
  "post(string)" "hello abi from b1ockk messradio" \
  --private-key 0xac0974bec39a17e36ba4a6b4d238ff944bacb478cbed5efcae784d7bf4f2ff80 \
  --rpc-url http://127.0.0.1:8545
```

终端 2 再打印 1 条 `kind=abi_string`，正文是 `hello abi from b1ockk messradio`。

下面两笔是普通交易。
监听端没有新的 `kind=` 行。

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

按 Ctrl+C 停止监听。

## 测试

```bash
uv run pytest
```

集成测试会启动 anvil。
它用 cast 发送上面的 4 笔交易。
标准输出里必须正好有 2 条 `kind=` 记录。
测试里的监听地址是 `ws://`。
