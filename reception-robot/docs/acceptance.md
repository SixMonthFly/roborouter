# 验收记录

日期：2026-11-25 ｜ Python 3.9.6 / macOS ｜ 全量：**38 条通过**

```
$ python3 -m unittest discover -s tests -p 'test_*.py' -t .
......................................
Ran 38 tests in 7.863s

OK
```

## 任务书第 11 节的 12 条

| # | 场景 | 对应测试 | 结果 |
|---|---|---|---|
| 1 | 单人完整链路：问候 → 问答 → 带路 → 到达 | `test_flow.Scenario01FullChain.test_full_chain` | ✓ |
| 2 | 三人同时发问，10 次 ≥ 8 次不错乱 | `test_flow.Scenario02MultiPerson.test_no_tangling` | ✓ |
| 3 | 带路途中 addressee 说"等一下"，50ms 内 cancel，恢复时延 < 2s | `test_flow.Scenario03InterruptResume.test_interrupt_and_resume` | ✓ |
| 4 | 非 addressee 插话，**零 cancel**，只更新注意力 | `test_flow.Scenario04NonAddresseeInterrupt.test_bystander_does_not_interrupt` | ✓ |
| 5 | `desk_grasp` 被取消不硬停，走 `SAFE_RETRACT` | `test_flow.Scenario05SoftStop.test_soft_stop` | ✓ |
| 6 | 杀掉 dialogue 叶子，网关切脚本话术，主循环无中断 | `test_degrade.Scenario06DialogueOffline.test_scripted_fallback` | ✓ |
| 7 | 杀掉 navigation 叶子，导航立即失败并播"找不到路" | `test_degrade.Scenario07NavigationOffline.test_navigation_blocked` | ✓ |
| 8 | 心跳丢失 2s 判定离线并反映到广播 | `test_degrade.Scenario08HeartbeatTimeout.test_heartbeat_timeout` | ✓ |
| 9 | 800ms 内连说 5 次"停"，只触发 1 次 cancel | `test_system.Scenario09Debounce`（单元 + 集成两条） | ✓ |
| 10 | 打断后 1.5s 无输入，自动恢复并播提示 | `test_system.Scenario10AutoResume.test_auto_resume` | ✓ |
| 11 | trace replay 结果一致 | `test_system.Scenario11TraceReplay.test_replay` | ✓ |
| 12 | 协议 `v=2` 报错并断开，不静默兼容 | `test_system.Scenario12VersionMismatch`（单元）+ `test_transport.test_bad_version_disconnects` | ✓ |

## 端到端（真起 TCP，非进程内）

```
$ python3 scripts/smoke.py
已连接 127.0.0.1:8788，开始冒烟……

网关记录到的消息：
  conv.speak       4
  conv.utterance   3
  health           70
  scene.update     23
  skill.call       3
  skill.cancel     1
  skill.feedback   158
✓ 打断恰好 1 条 skill.cancel
✓ 五个叶子全部在线

结果：通过
```

## 这次冒烟抓到的一个真问题

第一版跑出来，一次打断在线上发了 **5 条** `skill.cancel`——`_dispatch_env` 把
`to: "*"` 展开成了给每个叶子各发一条。

功能上没坏（别的叶子直接忽略），但这是错的：取消针对的是具体那个技能，
广播既浪费又会让日志误导（看 trace 的人会以为打断了五次）。

改法：`schema.skill_cancel` 增加 `leaf` 参数，网关按 `call.spec.leaf` 精确投递；
只有真正的全局急停才用 `*`。同时在 `Scenario03` 里加了一条线级断言：

```python
wire = h.wire("skill.cancel", reason="user_interrupt")
self.assertEqual(len(wire), 1)
self.assertEqual(wire[0][0], "leaf:navigation")
```

**这类问题单元测试抓不到**——它是进程内测试里 `console` 收不到叶子消息造成的盲区。
真正的端到端跑一遍才发现。

## 还没验证的

- 六台真机同时连一个网关（现在都是本机回环）
- 长时间运行的稳定性（当前最长一次 5 分钟）
- 真实网络抖动下的重连行为（`Client` 写了重连，但没有断网测试）
- trace 重放在**跨机器时钟偏差**下的表现
