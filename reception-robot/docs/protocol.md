# 协议

七类消息，一类都不许多。需要传额外数据就塞进对应 payload 的上一个可选字段。

## 通用信封

```json
{
  "v": 1,
  "id": "uuid4",
  "trace_id": "uuid4",
  "ts": 1764130000.123,
  "type": "skill.call",
  "from": "gateway",
  "to": "leaf:navigation",
  "payload": {}
}
```

- `v` —— 版本。收到不认识的版本**必须报错并断开**，不做静默兼容。
- `trace_id` —— 一次完整请求链上保持不变，日志拼接和重放靠它。
- `to` —— `gateway` / `leaf:<name>` / `all` / `*`

## 七类

### 1. conv.utterance（叶子/控制台 → 网关）

```json
{"speaker_id": "p1", "text": "带我去有三个屏幕的工位",
 "is_final": true, "t_start": 1764130000.1, "t_end": 1764130001.9}
```

### 2. conv.speak（网关 → dialogue 叶子）

```json
{"conv_id": "c1", "addressee": "p1", "call_id": "k7",
 "text": "好，跟我来", "prompt": null,
 "gesture_hint": "POINT_DIR", "ttl_s": 8.0}
```

`text` 有值就照本宣科；为空时由叶子根据 `prompt` 生成（接真模型后用）。

`call_id` 让这段语音和普通技能一样被取消、被追踪——**语音也是一种技能**，
只是它带会话上下文，所以走 `conv.speak` 而不是 `skill.call`。

### 3. skill.call（网关 → 叶子）

```json
{"call_id": "k7", "conv_id": "c1", "skill": "navigate_to",
 "args": {"landmark": "three_monitor_desk"},
 "addressee": "p1", "deadline_s": 120}
```

### 4. skill.feedback（叶子 → 网关）

```json
{"call_id": "k7", "state": "running", "progress": 0.42, "detail": "已到走廊中段"}
```

`state ∈ {accepted, running, completed, failed, aborted}`

### 5. skill.cancel（网关 → 叶子）

```json
{"call_id": "k7", "reason": "user_interrupt"}
```

`reason ∈ {user_interrupt, preempt, timeout, degraded}`

### 6. scene.update（网关 → all）

```json
{"people": [{"id": "p1", "bearing_deg": 12.0, "distance_m": 1.4,
             "facing_robot": true, "last_addressed_at": 1764130005.0}],
 "group_facts": ["电梯在左手边"],
 "body_mode": "LOCOMOTION", "battery_pct": 82, "floor_owner": "c1",
 "task_stack": [], "leaves": {}, "conversations": {}}
```

`task_stack` / `leaves` / `conversations` 是扩展字段，**只给可视化用**，
业务逻辑不得依赖。

### 7. health（全体 → 网关）

```json
{"service_id": "leaf:navigation", "alive": true, "queue_depth": 0}
```

每 500ms 一次。超过 2 秒没收到就判定离线。

## 一次完整往返

```
console  --conv.utterance(p1,"带我去打印间")-->  gateway
gateway  --conv.speak("好，...跟我来")-------->  dialogue
dialogue --skill.feedback(accepted/running/completed)--> gateway
gateway  --skill.call(navigate_to)------------>  navigation
navigation --skill.feedback(running 0.42)----->  gateway     (每 tick)
p1       --conv.utterance("等一下")----------->  gateway
gateway  --skill.cancel(user_interrupt)------->  navigation
gateway  --conv.speak("刚才有听到什么吗")----->  dialogue   (1.5s 后)
gateway  --skill.call(navigate_to, resume_from=0.42)--> navigation
```

## 传输层握手（不属于七类业务消息）

客户端 TCP 连上之后，第一行发：

```json
{"v": 1, "service_id": "leaf:navigation"}
```

之后每一行是一条信封 JSON。

## 校验规则

| 情况 | 处理 |
|---|---|
| `v` 不等于 1 | 报错并断开 |
| `type` 不在七类内 | 报错并断开 |
| `payload` 不是对象 | 报错并断开 |
| 技能未注册 | 拒绝，写 trace |
| 必填参数缺失 | 拒绝，写 trace |
| 出现未知参数 | 拒绝（宁严勿松：拼错的参数名要当场炸） |
| 枚举取值非法 | 拒绝 |
| 电量低于技能要求 | 拒绝，不排队 |
