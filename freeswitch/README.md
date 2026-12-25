# FreeSWITCH / ESL 接入

本目录提供可运行的入站 ESL 控制器。FreeSWITCH 负责呼叫通道，裁决仍由 CCIS `/api/call` 完成。

这是本地实验床代码。服务器 loopback 已验证 `2001` 拦截和 `2000` 放行。软电话互通、双向音频和运营商中继需要另行注册分机后才能验收。放行后如果 `1000` 未注册，呼叫会以 `NO_ROUTE_DESTINATION` 结束。

## 文件

| 文件 | 作用 |
|---|---|
| `esl_controller.py` | 连接 `127.0.0.1:8021`，处理 park 到 `1000` 的呼叫 |
| `00_ccis.xml` | 插入 `conf/dialplan/default.xml` 的 default 上下文开头，让未裁决的 `1000` 先 park |
| `start-controller.cmd` | 启动控制器；口令优先读 `FS_ESL_PASSWORD`，否则读本机 `event_socket.conf.xml` |
| `test_controller.py` | 用 loopback 发起 `2001` / `2000` 呼叫并核对控制器日志 |

不要把 `00_ccis.xml` 存成 `conf/dialplan/00_ccis.xml`。同名 `default` 上下文不会合并，后面的分机都会变成 `NO_ROUTE_DESTINATION`。也不要只放进 `conf/dialplan/default/`：那里的加载顺序晚于 `Local_Extension`，`1000` 会被直接 bridge。

## 裁决

控制器把主叫号码交给 `POST /api/call`，沿用演示页同一优先级：

白名单 / 号段 > 全局疑似拦截 > `BLOCKED` 返回 603 > `SUSPECT` 接续并标记 WARN > 其余放行。

通道变量：

- `ccis_decision`
- `ccis_sip_code`
- `ccis_header`
- `sip_h_P-Spam-Indicator`

CCIS 查询失败时按放行处理，避免实验床把全部来电卡死。

## 运行

```powershell
把 freeswitch\00_ccis.xml 插入 "C:\Program Files\FreeSWITCH\conf\dialplan\default.xml" 中 <context name="default"> 之后
fs_cli -x reloadxml
freeswitch\start-controller.cmd
python freeswitch\test_controller.py
```

loopback 测试地址使用 `loopback/1000/default`。写成 `loopback/1000/default/XML/default` 时，FreeSWITCH 会把拨号计划解析成 `XML/default` 并直接 `NO_ROUTE_DESTINATION`。

完整映射见 `../docs/FreeSWITCH接入.md`。
