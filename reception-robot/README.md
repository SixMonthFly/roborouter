# 校园接待机器人 · 系统骨架

六人分散开发、星形拓扑的接待机器人"神经系统"。**不接机器人、不接真大模型**，
只把多人对话、发言权、打断、恢复、降级这套逻辑先跑通并且可测。

跨机器联调走 ZeroTier 虚拟局域网：网关那台就是服务器，地址钉死在 `10.147.106.10`，
队友在宿舍、家里、别的城市都能连上，不依赖校园网的 AP 隔离策略。

完整规格见上级目录的 [系统骨架构建任务书.md](../系统骨架构建任务书.md)。

---

## 三条命令

```bash
make test     # 跑 38 条测试（12 条验收场景 + 单元 + 传输）
make demo     # 起网关 + 五个叶子 + 控制台
```

零依赖：只用 Python 3.9+ 标准库，不需要 pip install。

## 手动演示

在 `make demo` 出来的控制台里依次输入：

```
p1: 你好
p1: 电梯在哪
p1: 带我去打印间
p1: 等一下
```

会依次看到：欢迎 + 挥手 → 指路 → 压栈打断 → 1.5 秒后自动恢复。

多人演示：

```
p1: 带我去打印间
p2: 等一下
```

`p2` 不是当前对话对象，它的"等一下"不会打断机器人，只会排队——
这是防止在开放日大厅里被路人一句话定住的那条规则。

## 目录

```
protocol/      七类消息的唯一权威定义
gateway/       网关：仲裁器、发言权、任务栈、反射弧、降级、trace
leaves/        五个 mock 叶子（对话/导航/感知/动作/操作）
console/       控制台：模拟访客 + 显示状态
tests/         单元 + 传输 + 12 条验收场景
docs/          架构、协议、验收记录、演示脚本、接入指南（发给队友）
```

## 跨网联调（ZeroTier）

> **这一节是给网关那台机器看的。** 要把步骤直接发给队友，发
> [docs/接入指南.md](docs/接入指南.md)——五步，只验"能不能连上"，可以整段甩到群里。

网关那台就是服务器。它的地址写在 `config.json` 里，是全组唯一的权威来源：

```json
"connect_host": "10.147.106.10"
```

这是 ZeroTier 网络 `cf719fd540f75d1d` 里给网关固定分配的地址，**不在校园网段上**——
所以队友不管在宿舍、家里还是别的城市，只要能加入这个网络就能连上。

### 每台机器两步

```bash
curl -s https://install.zerotier.com | sudo bash
```

```bash
sudo zerotier-cli join cf719fd540f75d1d
```

**然后在 my.zerotier.com 上勾授权**（Networks → `reception_bot` → Members →
找到自己的 Address → 勾 Auth）。准入由网络所有者控制，所以每加一台都要由网关的主人在网页上勾一次。
不勾的话 `zerotier-cli listnetworks` 会一直显示 `ACCESS_DENIED`，`zt` 网卡上也不会有地址。

macOS 上 `zerotier-cli` 要 root，因为它读 `/Library/Application Support/ZeroTier/One/authtoken.secret`。
想免掉每次 sudo，把那份令牌复制一份到自己目录：

```bash
sudo mkdir -p "$HOME/Library/Application Support/ZeroTier/One" && sudo cp "/Library/Application Support/ZeroTier/One/authtoken.secret" "$HOME/Library/Application Support/ZeroTier/One/" && sudo chown "$(whoami)" "$HOME/Library/Application Support/ZeroTier/One/authtoken.secret"
```

### 加入之后

直接跑，不需要任何环境变量：

```bash
python3 -m leaves.navigation.main
```

叶子连不上网关会自动重试，所以谁先起谁后起都无所谓。

### 先验一条命令，再干活

```bash
nc -vz 10.147.106.10 8788
```

- `succeeded` → 通了
- `Connection refused` → 包到了，但端口没监听：网关没起，或 `ROBOT_PORT` 两边不一致
- 超时 / `No route to host` → 包没到：先查有没有真的加入网络（`zerotier-cli listnetworks`
  要看到 `OK`），再查 macOS 防火墙（系统设置 → 网络 → 防火墙，放行 Python 接收入站）

ping 通不代表 TCP 通，这两件事由不同规则管，`nc -vz` 才是判据。

### 所有人在同一个校园网内的临时方案

跳过 ZeroTier，直接用校园网地址（网关不用改，它监听 `0.0.0.0`，叶子改一行）：

```bash
CONNECT_HOST=10.4.169.196 python3 -m leaves.navigation.main
```

只当临时用。校园网常见 AP 隔离，ICMP 通但 TCP 可能被拦；而且 IP 由 DHCP 发放，会变。

## 端到端冒烟

网关和叶子都起来之后，另开一个终端：

```bash
python3 scripts/smoke.py
```

真连 TCP 走一遍"问候 + 带路 + 打断 + 恢复"，判据来自网关的 trace 文件
（`skill.cancel` 是发给叶子的，控制台本来就看不到）。

## 端口被占怎么办

默认端口 8788。被占了就用环境变量覆盖，不用改文件：

```bash
ROBOT_PORT=8899 make demo
```

（顺便说一句：8765 在你机器上被两个 `http.server` 占着，所以默认端口避开了它。）

## 自己测自己的模块

不连网关，跑本地脚本：

```bash
python3 -m leaves.navigation.main --standalone tests/fixtures/nav.json
```

## 两条不能破的规矩

1. **上层只能请求，下层只能执行并汇报。** 没有人跨层调用。
2. **不能断的东西放网关，可以断的东西放叶子。** 任何叶子消失只能导致降级。

具体见 [docs/architecture.md](docs/architecture.md)。

## 已知偏离任务书的地方

| 任务书 | 本实现 | 原因 |
|---|---|---|
| WebSocket + JSON | TCP + 换行分隔 JSON | 系统 Python 无 `websockets`；`nc` 一样能看流量 |
| `registry.yaml` | `registry.json` | 系统 Python 无 `PyYAML`，结构一一对应 |
| pytest | `unittest` | 无 `pytest`，`unittest` 是标准库 |
| `rich` 可视化 | ANSI + 命令行面板 | 同上 |
| Python 3.11+ | Python 3.9+ | 机器上就是 3.9.6 |

这些都不影响任何一条验收标准。
