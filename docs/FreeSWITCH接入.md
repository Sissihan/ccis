# FreeSWITCH / ESL 可选接入说明

> 当前提交的核心演示使用 `/api/call` 模拟 SIP 裁决，原因是本机没有 Docker/FreeSWITCH，无法完成真实 SIP 联调。以下内容是可选的接入方案，**未在本机验证**，不应在申报材料中写成“已完成 FreeSWITCH 实测”。

## 1. 目标映射

真实接入时，FreeSWITCH 只承担“呼叫通道”，置信度服务仍然由 CCIS 提供：

```text
SIP INVITE
  → FreeSWITCH 收到呼叫
  → ESL 控制器读取主叫号码
  → HTTP 查询 CCIS /api/query/{number}
  → 按白名单/号段/全局/公共库裁决
  → 拦截：respond 603 Decline
  → 接续：bridge 到被叫分机
  → 将 P-Spam-Indicator 写入 SIP 头域或通道变量
```

## 2. 分机规划

| 分机 | 用途 |
|---|---|
| `1000` | 被叫测试分机 |
| `2000` | 正常主叫测试分机 |
| `2001` | 疑似/垃圾主叫测试分机 |
| `2002` | 备用测试分机 |

软电话可用 Zoiper、Linphone 或 MicroSIP 注册。

## 3. Docker 部署建议

如果目标机器有 Docker，可用 Host 网络模式规避 SIP/RTP 的 NAT 端口映射：

```yaml
services:
  freeswitch:
    image: <你的 FreeSWITCH 镜像>
    network_mode: host
    volumes:
      - ./conf:/etc/freeswitch
    restart: unless-stopped
```

不建议在 bridge 网络下直接跑 SIP/RTP；如必须使用 bridge，需要显式映射 5060/udp、5060/tcp 和 RTP 端口段，并处理 NAT。

## 4. ESL 控制器伪代码

```python
# 仅示意裁决顺序，不是可直接运行的完整 ESL 客户端
def on_channel_create(event):
    caller = event.headers["Caller-Caller-ID-Number"]
    cloud = http_get(f"/api/query/{caller}")          # state, score, version

    if caller in whitelist:
        decision = "ALLOW"
    elif any(caller.startswith(p) for p in segment_allow):
        decision = "ALLOW"
    elif global_mode == "block_all_suspect" and cloud["state"] == "SUSPECT":
        decision = "BLOCK"
    elif cloud["state"] == "BLOCKED":
        decision = "BLOCK"
    elif cloud["state"] == "SUSPECT":
        decision = "WARN"
    else:
        decision = "ALLOW"

    set_channel_var("ccis_decision", decision)
    set_channel_var("ccis_header", cloud["sip_header"])

    if decision == "BLOCK":
        respond(603)
    elif decision == "WARN":
        play_prompt("疑似号码，请注意防范")
        bridge("user/1000")
    else:
        bridge("user/1000")
```

## 5. 真实联调验收清单

- [ ] FreeSWITCH 能注册 `1000/2000/2001` 三个分机；
- [ ] `2001 → 1000` 能触发 ESL `CHANNEL_CREATE`；
- [ ] 控制器能查询 `/api/query/2001` 并拿到 `state/version`；
- [ ] `BLOCKED` 时返回 603，软电话显示拒接；
- [ ] `NORMAL` 时 bridge 成功，双向音频正常；
- [ ] 申诉后再次呼叫能接通；
- [ ] SIP 抓包中能看到 `P-Spam-Indicator`，或至少能在通道变量中看到；
- [ ] 记录版本号、时间、节点缓存变化，作为联调证据。

## 6. 答辩口径

如果评委问“为什么没有真实运营商网络”：

> 专利保护的是云端置信度晋升与被叫侧信令协同的方法。竞赛原型在本地用 FreeSWITCH/SIP 语义复现同一裁决路径，验证的是机制，不是运营商现网规模。现网部署需要运营商侧信令权限、号码资源与合规审批，不属于学生作品的可控实验范围。

如果评委问“FreeSWITCH 是否已联调”：

> 当前提交版本以本地 SIP 决策模拟为主，FreeSWITCH/ESL 是可选接入层，未在本机完成联调；申报材料中已如实标注。核心闭环（去重、晋升、回滚、版本失效）已通过自动化测试和真实 HTTP 流程验证。
