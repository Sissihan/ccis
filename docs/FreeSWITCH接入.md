# FreeSWITCH / ESL 接入说明

> 服务器已安装 FreeSWITCH 1.11.5，ESL 只监听 `127.0.0.1:8021`。`freeswitch/esl_controller.py` 已用 loopback 呼叫验证：`2001 → 1000` 得到 `BLOCK / 603 / CALL_REJECTED`，`2000 → 1000` 得到 `ALLOW` 并转回拨号计划。软电话注册、双向音频和运营商中继尚未验收，申报材料中不能写成“已完成真实通话实测”。

## 1. 目标映射

FreeSWITCH 只承担呼叫通道，裁决仍由 CCIS 提供：

```text
SIP INVITE 或 loopback 呼叫 1000
  → 拨号计划先 park
  → ESL 控制器读取主叫号码
  → HTTP POST /api/call
  → 按白名单/号段/全局/公共库裁决
  → 拦截：respond 603，并以 CALL_REJECTED 结束
  → 接续：transfer 回 1000，再走默认分机拨号计划
  → 将 P-Spam-Indicator 写入通道变量 sip_h_P-Spam-Indicator
```

## 2. 分机规划

| 分机 | 用途 |
|---|---|
| `1000` | 被叫测试分机 |
| `2000` | 正常主叫测试分机 |
| `2001` | 疑似/垃圾主叫测试分机 |
| `2002` | 备用测试分机 |

软电话可用 Zoiper、Linphone 或 MicroSIP 注册。当前实验床的 SIP 也只绑在本机回环地址。

## 3. 本机文件

| 文件 | 作用 |
|---|---|
| `freeswitch/esl_controller.py` | 入站 ESL 控制器 |
| `freeswitch/00_ccis.xml` | 插入 `conf/dialplan/default.xml` 的 default 上下文开头 |
| `freeswitch/start-controller.cmd` | 启动控制器 |
| `freeswitch/test_controller.py` | loopback 验收 |

不要把 `00_ccis.xml` 存成单独的 `conf/dialplan/00_ccis.xml`。同名 `default` 上下文不会合并。

这台 Windows 版 FreeSWITCH 没有 `uuid_respond` API。拦截时控制器执行 `uuid_broadcast <uuid> respond::603 aleg`，再 `uuid_kill <uuid> CALL_REJECTED`。

## 4. 已验证的 loopback 结果

在服务器本机执行 `python freeswitch/test_controller.py`：

- `2001` 当前为 `BLOCKED`，控制器记录 `decision=BLOCK sip=603`，呼叫以 `CALL_REJECTED` 结束；
- `2000` 当前为白名单号码，控制器记录 `decision=ALLOW sip=200`，`uuid_transfer` 成功；
- 因为 `1000` 尚未用软电话注册，放行后的 bridge 以 `NO_ROUTE_DESTINATION` 结束。这只说明分机未注册，不说明裁决失败。

## 5. 真实联调验收清单

- [x] FreeSWITCH 已安装，ESL 可认证并执行 `api status`；
- [x] 未裁决的 `1000` 会先 park，控制器能查询 `/api/call`；
- [x] `BLOCKED` 时呼叫被拒绝；
- [x] `NORMAL` / 白名单时呼叫被转回拨号计划；
- [ ] FreeSWITCH 能注册 `1000/2000/2001` 三个分机；
- [ ] 软电话上 `2001 → 1000` 显示拒接；
- [ ] 软电话上 `2000 → 1000` bridge 成功，双向音频正常；
- [ ] 申诉后再次呼叫能接通；
- [ ] SIP 抓包中能看到 `P-Spam-Indicator`。

## 6. 答辩口径

如果评委问“为什么没有真实运营商网络”：

> 专利保护的是云端置信度晋升与被叫侧信令协同的方法。竞赛原型在本地用 FreeSWITCH/SIP 语义复现同一裁决路径，验证的是机制，不是运营商现网规模。现网部署需要运营商侧信令权限、号码资源与合规审批，不属于学生作品的可控实验范围。

如果评委问“FreeSWITCH 是否已联调”：

> 本地实验床已经装好 FreeSWITCH，ESL 控制器能按 CCIS 裁决拦截或放行 loopback 呼叫。软电话注册和双向音频还没有做完，所以不能把它说成完整通话实测。核心闭环（去重、晋升、回滚、版本失效）仍以自动化测试和 HTTP 流程为准。
