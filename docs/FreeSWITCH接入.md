# FreeSWITCH / ESL 接入说明

> 网页演示仍可用 `/api/call` 模拟 SIP 裁决。在线实验床已经完成 FreeSWITCH 软电话注册、确认拦截、放行接通和双向音频验证。运营商中继仍未验收。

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

软电话可用 Zoiper、Linphone 或 MicroSIP 注册。服务器地址和域都填实验床公网地址，端口 `5060`。分机口令由部署环境变量提供，不写在仓库里。

## 3. 本机文件

| 文件 | 作用 |
|---|---|
| `freeswitch/esl_controller.py` | 入站 ESL 控制器 |
| `freeswitch/00_ccis.xml` | 插入 `conf/dialplan/default.xml` 的 default 上下文开头 |
| `freeswitch/enable_softphone.ps1` | 打开 SIP/RTP、NAT 和实验分机 |
| `freeswitch/start-controller.cmd` | 启动控制器 |
| `freeswitch/test_controller.py` | loopback 验收 |
| `freeswitch/sip_lab_ua.py` | 软电话注册、双向音频和 603 验收 |

不要把 `00_ccis.xml` 存成单独的 `conf/dialplan/00_ccis.xml`。同名 `default` 上下文不会合并。

这台 Windows 版 FreeSWITCH 没有 `uuid_respond` API。拦截时控制器执行 `uuid_broadcast <uuid> respond::603 aleg`，再 `uuid_kill <uuid> CALL_REJECTED`。

已裁决的呼叫必须让 park 分机匹配失败，否则默认分机拨号计划不会桥接，主叫会得到 `404`。

## 4. 已验证结果

2026年12月26日在线实验床复测：

- `1000`、`2000`、`2001` 可向公网 `5060` 注册；
- `2001` 当前为确认拦截，控制器记录 `decision=BLOCK sip=603`，呼叫返回 `603`；
- `2000` 当前为白名单号码，控制器记录 `decision=ALLOW sip=200`，`1000` 振铃并接通；
- 接通后双方都能收到对端 RTP 报文。

服务器本机和外部网络复测都得到同一结果。运营商中继未验收。

## 5. 真实联调验收清单

- [x] FreeSWITCH 已安装，ESL 可认证并执行 `api status`；
- [x] 未裁决的 `1000` 会先 park，控制器能查询 `/api/call`；
- [x] `BLOCKED` 时呼叫被拒绝；
- [x] `NORMAL` / 白名单时呼叫被转回拨号计划；
- [x] FreeSWITCH 能注册 `1000/2000/2001` 三个分机；
- [x] 软电话上 `2001 → 1000` 显示拒接；
- [x] 软电话上 `2000 → 1000` bridge 成功，双向音频正常；
- [ ] 申诉后再次呼叫能接通；
- [ ] SIP 抓包中能看到 `P-Spam-Indicator`。

## 6. 答辩口径

如果评委问“为什么没有真实运营商网络”：

> 专利保护的是云端置信度晋升与被叫侧信令协同的方法。竞赛原型在本地用 FreeSWITCH/SIP 语义复现同一裁决路径，验证的是机制，不是运营商现网规模。现网部署需要运营商侧信令权限、号码资源与合规审批，不属于学生作品的可控实验范围。

如果评委问“FreeSWITCH 是否已联调”：

> 在线实验床已经装好 FreeSWITCH，ESL 控制器能按 CCIS 裁决拦截或放行呼叫。软电话可以注册，放行后可以接通并交换双向音频，确认拦截号码返回 603。这仍是实验床验证，不是运营商现网实测。核心闭环（去重、晋升、回滚、版本失效）仍以自动化测试和 HTTP 流程为准。
