# FreeSWITCH / ESL 接入

本目录提供可运行的入站 ESL 控制器和软电话实验床脚本。FreeSWITCH 负责呼叫通道，裁决仍由 CCIS `/api/call` 完成。

在线实验床已开放软电话注册。分机 `1000`、`2000`、`2001`、`2002` 可注册到服务器公网 `5060`。`2000` 呼叫 `1000` 在放行后可以接通并交换双向 RTP；`2001` 在确认拦截时返回 `603`。运营商中继仍未验收。

## 文件

| 文件 | 作用 |
|---|---|
| `esl_controller.py` | 连接 `127.0.0.1:8021`，处理 park 到 `1000` 的呼叫 |
| `00_ccis.xml` | 插入 `conf/dialplan/default.xml` 的 default 上下文开头，让未裁决的 `1000` 先 park |
| `lab_extensions.xml` | 让 `2000/2001/2002` 也能被拨打 |
| `directory_user.xml` | 实验分机目录模板 |
| `enable_softphone.ps1` | 打开 SIP/RTP、NAT、实验分机和拨号计划 |
| `start-controller.cmd` | 启动控制器；口令优先读 `FS_ESL_PASSWORD`，否则读本机 `event_socket.conf.xml` |
| `test_controller.py` | 用 loopback 发起 `2001` / `2000` 呼叫并核对控制器日志 |
| `sip_lab_ua.py` | 注册软电话分机，检查放行接通、双向 RTP 和 603 拦截 |

不要把 `00_ccis.xml` 存成 `conf/dialplan/00_ccis.xml`。同名 `default` 上下文不会合并，后面的分机都会变成 `NO_ROUTE_DESTINATION`。也不要只放进 `conf/dialplan/default/`：那里的加载顺序晚于 `Local_Extension`，`1000` 会被直接 bridge。

`ccis_handled` 已经为 `true` 时，park 分机必须匹配失败，否则 `Local_Extension` 不会桥接，主叫会得到 `404`。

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
$env:FS_PUBLIC_IP = "服务器公网地址"
$env:FS_PRIVATE_IP = "服务器网卡地址"
$env:FS_LAB_PASSWORD = "实验分机口令"
powershell -ExecutionPolicy Bypass -File freeswitch\enable_softphone.ps1
freeswitch\start-controller.cmd
python freeswitch\test_controller.py
$env:SIP_SERVER = $env:FS_PUBLIC_IP
$env:SIP_DOMAIN = $env:FS_PUBLIC_IP
$env:SIP_PASSWORD = $env:FS_LAB_PASSWORD
python freeswitch\sip_lab_ua.py
```

loopback 测试地址使用 `loopback/1000/default`。写成 `loopback/1000/default/XML/default` 时，FreeSWITCH 会把拨号计划解析成 `XML/default` 并直接 `NO_ROUTE_DESTINATION`。

ESL 继续只监听本机。分机口令和 ESL 口令都从环境变量或本机配置读取，不写入仓库。

完整映射见 `../docs/FreeSWITCH接入.md`。
