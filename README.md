# 置信铃盾 CCIS · 本地可演示原型

**技术名**：置信协同拦截系统 / Confidence-based Collaborative Interception System  
**英文简写**：CCIS  
**产品化简称**：置信铃盾  
**一句话释义**：以“置信度晋升”为核心判据，以“网络侧信令协同”为执行路径，对垃圾电话进行隐私保护下的协同拦截。

> 本项目是“挑战杯”科技发明制作 B 类可演示原型的本地实现，不接入真实运营商网络。界面和日志中出现的号码均为本地测试号码（1000 / 2000 / 2001 / 2002）。

在线演示：http://114.55.232.117/CCIS/  
源码：https://github.com/Sissihan/ccis

![看板](docs/ui-dashboard.png)

## 1. 这个原型演示什么

原型把专利文本中最有辨识度的两个机制做成可操作、可观察的闭环：

1. **含匿名令牌摘要的去重纠偏**：同一令牌在同一号码/类型/时间窗重复上报，只保留一条独立标记；不同来源令牌才增加独立数。
2. **申诉回滚后的版本化失效同步**：申诉成立后版本号递增、号码进入冷却期、已消费摘要与版本绑定、被叫侧本地规则被失效广播清除。

核心状态机：`NORMAL → SUSPECT → BLOCKED → COOLDOWN → NORMAL`。  
三项晋升判据同时满足才进入 `BLOCKED`：独立标记数 ≥ 5、信誉分 ≤ 40、交叉验证通过（至少一维归一化熵 ≥ 0.55 且类型一致比例 ≥ 0.70）。

## 2. 快速启动

```powershell
cd ccis
python -m pip install -r requirements.txt
.\run.ps1
```

如果 PowerShell 阻止脚本执行：

```powershell
powershell -ExecutionPolicy Bypass -File .\run.ps1
```

然后打开：

```text
http://127.0.0.1:8000
```

也可以直接：

```powershell
python -u serve.py
```

说明：默认入口 `serve.py` 用标准库 WSGI 服务器桥接 FastAPI，避免个别 Windows Python 环境中 uvicorn 的原生崩溃；普通环境仍可尝试 `uvicorn app.main:app`。首次启动会在 `data/ccis.db` 创建 SQLite 演示库。

## 3. 五分钟演示路径

### 第 1 幕：合法分散标记 → 确认拦截

1. 打开“标记上报”页。
2. 确认会话令牌为 `20 / 20`；没有就点“生成/补齐令牌”。
3. 点“合法分散”场景。系统用 6 个不同来源令牌上报 `2001`（诈骗），归属地分别为枣庄、济南、青岛、烟台、潍坊、临沂。
4. 回到“演示台”，应看到：
   - `2001` 状态从 `NORMAL` 变为 `SUSPECT`，再变为 `BLOCKED`；
   - 独立数至少为 5；
   - 信誉分降到 40 以下；
   - 事件流出现“疑似 → 确认拦截”。

### 第 2 幕：同一令牌重复 → 去重纠偏

1. 点“集中刷标”场景（同一令牌重复 10 次）。
2. 观察独立数没有按 10 增加；审计记录仍然写入，但 `counted=0`。
3. 讲解点：如果去重键不含令牌摘要，这 10 次会被错误计为 10 个独立用户。

### 第 3 幕：呼叫拦截

1. 打开“呼叫拦截”页，主叫选 `2001`，被叫 `1000`。
2. 点“发起呼叫”。
3. 结果应为 `BLOCK / SIP 603`；下方显示：
   ```text
   P-Spam-Indicator: state=BLOCKED; score=...; ver=1
   ```
4. 被叫侧节点缓存出现 `2001 → v1`。

### 第 4 幕：申诉回滚与版本失效

1. 打开“申诉与版本”页，选择 `2001`。
2. 点“模拟申诉成立”。
3. 应看到：
   - 状态变为 `COOLDOWN`；
   - 版本从 `v1` 变为 `v2`；
   - 关联已消费摘要 6 个；
   - 节点动作 `REMOVED`，本地 `v1` 规则被清除。
4. 回到“呼叫拦截”，再呼叫一次，结果应为 `ALLOW`（或按全局设置提示），并回退云端实时状态。

### 第 5 幕：冷却期重刷不计数

1. 回到“标记上报”，点“冷却重刷”。
2. 复用旧令牌继续上报 `2001`。
3. 观察独立数保持 0 或远低于阈值；冷却期内只写审计、不计数。
4. 点“快进冷却期”再查询，状态回到 `NORMAL`；旧令牌仍不能复用，必须换新令牌并重新满足三项判据。

### 第 6 幕：周期审计 / 实验数据

- “演示台 → 本地规则缓存 → 周期审计”：清除落后版本规则。
- “实验数据”页：展示专利说明书中的仿真数据，页面明确标注“专利仿真 / 非运营商实测”，与原型运行数据分区。

## 4. 三个模块

![架构](docs/architecture.svg)

### 模块 A：云端置信度服务（`app/core/`）

| 能力 | 实现位置 |
|---|---|
| 令牌摘要注册、会话配额、一次性消费 | `app/core/tokens.py` |
| 组合哈希去重、信誉分、交叉验证、状态机 | `app/core/confidence.py` |
| 申诉回滚、冷却、版本递增、摘要绑定 | `app/core/confidence.py` |
| SQLite 表结构 | `app/db.py` |
| 演示种子 | `app/core/seed.py` |

### 模块 B：被叫侧信令拦截（本地模拟）

`/api/call` 完成与 FreeSWITCH/ESL 控制器等价的裁决路径：

```text
主叫 → 查询云端 state/score/version
     → 本地缓存版本比对
     → 白名单 > 号段放行 > 全局设置 > 公共库状态
     → ALLOW(200) / WARN(180) / BLOCK(603)
     → 生成 P-Spam-Indicator 头域
```

`app/core/node.py` 维护被叫侧本地规则缓存、失效广播、版本比对、周期审计和日志。`freeswitch/esl_controller.py` 已在在线实验床验证同一裁决路径；软电话可以注册，放行后可接通并交换双向音频。映射方式见 `docs/FreeSWITCH接入.md`。

### 模块 C：标记端（`static/`）

单页前端，浏览器生成随机令牌，只把 SHA-256 摘要注册到云端；上报字段包括号码、类型、粗化时间窗、令牌摘要、粗化归属地、运营商，明确不包含标记者号码、IMEI、精确位置、通话时长、接通状态。

## 5. API 一览

### 5.1 原型演示接口

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/health` | 健康检查 |
| GET | `/api/dashboard` | 看板聚合数据 |
| GET/POST | `/api/settings` | 全局拦截模式、白名单、号段放行（演示接口） |
| POST | `/api/tokens/register` | 注册令牌摘要（每会话最多 20 个） |
| POST | `/api/report` | 标记上报 |
| GET | `/api/query/{number}` | 云端号码状态查询 |
| GET | `/api/numbers/{number}` | 号码详情与标记审计 |
| POST | `/api/appeal` | 模拟申诉成立，触发回滚（演示接口） |
| POST | `/api/call` | 本地 SIP 裁决模拟 |
| POST | `/api/node/invalidate` | 被叫侧接收失效广播 |
| GET | `/api/node/cache` | 本地规则缓存快照 |
| POST | `/api/node/audit` | 周期版本审计 |
| POST | `/api/demo/reset` | 重置演示数据 |
| POST | `/api/demo/fast-forward/{number}` | 快进冷却期 |
| GET | `/api/experiments` | 专利仿真数据（静态展示） |

### 5.2 产品化 MVP 接口

| 方法 | 路径 | 角色 / 鉴权 | 用途 |
|---|---|---|---|
| POST | `/api/complaints` | 公开 | 手机端提交投诉，生成工单号 |
| GET | `/api/complaints/{ticket_no}` | 公开 | 查询投诉进度 |
| POST | `/api/appeals` | 公开 | 号码持有人提交申诉 |
| GET | `/api/appeals/{appeal_no}` | 公开 | 查询申诉进度 |
| POST | `/api/admin/login` | 账号密码 | 管理员 / 客服登录，返回会话 Token |
| GET | `/api/admin/overview` | Bearer Token | 运营概览 |
| GET/POST | `/api/admin/tickets...` | Bearer Token | 工单列表、详情、受理、维持、驳回、回滚 |
| GET/POST | `/api/admin/appeals...` | admin Bearer Token | 申诉复核、通过回滚、驳回 |
| GET/PUT | `/api/admin/settings` | admin Bearer Token | 策略配置 |
| GET | `/api/admin/audit` | Bearer Token | 审计日志 |
| GET/POST/DELETE | `/api/admin/webhooks...` | admin Bearer Token | Webhook 订阅、测试、删除、立即投递 |
| GET | `/api/admin/webhook-deliveries` | Bearer Token | 出站投递日志 |
| GET/POST/PUT | `/api/admin/billing...` | Bearer Token / admin | 用量、套餐、账单生成与支付标记 |
| GET | `/api/admin/qa` | Bearer Token | 质检列表 |
| POST | `/api/admin/qa/{ticket_no}/run` | Bearer Token | 重跑工单质检 |
| POST | `/api/admin/tickets/{ticket_no}/verify` | Bearer Token | 重跑证据核验 |
| GET | `/openapi/v1/tickets` | `X-API-Key` | 客服系统读取工单队列 |
| GET | `/openapi/v1/tickets/{ticket_no}` | `X-API-Key` | 客服系统读取工单详情 |
| POST | `/openapi/v1/tickets/{ticket_no}/update` | `X-API-Key` | 客服系统更新工单状态 / 备注 |
| POST | `/openapi/v1/tickets/{ticket_no}/resolve` | `X-API-Key` | 维持、驳回、调查、关闭；回滚需 admin Key |
| POST | `/openapi/v1/numbers/{number}/rollback` | admin `X-API-Key` | 带 `expected_version` 的人工回滚 |
| GET | `/openapi/v1/audit` | `X-API-Key` | 审计查询 |
| GET | `/openapi/v1/billing/usage` | `X-API-Key` | 当前套餐与本月用量 |

产品化 MVP 页面：

- `/admin.html`：管理员 / 客服登录、工单、申诉、策略、审计。
- `/complaint.html`：手机端投诉、申诉、进度查询。
- `/cs.html`：外部客服系统接入演示（`X-API-Key`）。

首次部署会自动创建 `admin`、`cs` 两个账号和客服 API Key，并写入 `data/admin-credentials.txt`、`data/openapi-key.txt`；这两个文件不在 Web 静态目录，公网不能直接访问。正式上线前应修改初始密码、启用 HTTPS、限制后台来源 IP，并关闭或收紧演示接口。

详细字段和示例见 `docs/接口说明.md`，产品化接口另见 `docs/产品化接口说明.md`。

### 5.3 产品化 MVP 能力边界

本轮实现的是“单租户 MVP + 集成/计费/核验/质检扩展”，不是完整九域产品：

- 已实现：管理员 / 客服账号与会话、RBAC（admin / cs）、投诉工单、申诉复核、号码回滚、版本冲突保护、审计日志、策略配置、客服开放 API、手机端入口、节点失效联动。
- 本轮新增：Webhook 订阅与 HMAC 签名投递、按量计费与账单状态、自动证据规则核验、工单规则质检与质检告警。
- 复用原型：置信度晋升、令牌去重、状态机、COOLDOWN、被叫侧版本缓存。
- 仍未实现：多租户隔离、SSO、节点集群、策略灰度发布、真实支付/发票、OCR/第三方身份核验、大模型质检。Webhook 采用应用层 HMAC，不是 mTLS；计费不接支付通道；证据核验与质检均为 `rule-v1` 规则引擎，结果用于辅助人工复核，不作为自动处罚依据。

关键状态口径：

```text
号码：NORMAL → SUSPECT → BLOCKED → COOLDOWN → NORMAL
投诉：NEW → TRIAGED → INVESTIGATING → RESOLVED / REJECTED
申诉：SUBMITTED → REVIEWING → APPROVED / REJECTED
工单：OPEN → TRIAGED → INVESTIGATING → RESOLVED / REJECTED / CLOSED
```

回滚必须带 `expected_version`；版本不一致返回 `409 VERSION_CONFLICT`。客服角色只能维持、驳回、调查、关闭；号码回滚和申诉通过只能由管理员执行。

新增能力的实现口径：

- **Webhook**：事件先写入 `webhook_deliveries` 出站队列，`serve.py` 后台线程每 10 秒投递；接收端用 `X-CCIS-Signature: sha256=HMAC(secret, body)` 校验。失败按指数退避重试，5 次后进入 `DEAD`；后台可手动“立即投递”或重试。
- **计费**：`usage_meter` 记录 API 调用、投诉、申诉、回滚等计量；套餐包含量与超额单价生成月度账单，账单状态支持 `ISSUED / PAID / VOID`。不接真实支付。
- **证据核验**：检查描述完整性、场景关键词、时间线索、联系方式格式、同号码交叉印证，输出 0–100 分与 `PASS / WARN / FAIL`。
- **智能质检**：按 SLA、证据核验、处理备注、审计可追溯、状态闭环五维评分；低于阈值打标并发出 `qa.flagged` 事件。



## 6. 目录

```text
ccis-demo/
├─ app/
│  ├─ main.py            # FastAPI 入口
│  ├─ api.py             # 原型 API 路由
│  ├─ api_admin.py       # 管理后台 / 客服工作台
│  ├─ api_public.py      # 手机端投诉 / 申诉
│  ├─ api_open.py        # 开放 API（X-API-Key）
│  ├─ config.py          # 品牌与阈值
│  ├─ db.py              # SQLite
│  ├─ schemas.py         # Pydantic 模型
│  └─ core/
│     ├─ auth.py         # 账号、会话、API Key
│     ├─ product.py      # 工单、申诉、审计、策略
│     ├─ confidence.py   # 去重/交叉验证/状态机/回滚
│     ├─ tokens.py       # 令牌摘要注册
│     ├─ node.py         # 被叫侧缓存与版本
│     └─ seed.py         # 演示与产品化种子
├─ static/               # 演示台 + 管理后台 + 手机端 + 客服工作台
├─ tests/                # 端到端测试
├─ scripts/              # 演示流程 / 截图脚本
├─ docs/                 # 演示脚本、接口、测试、FreeSWITCH
├─ freeswitch/           # ESL 控制器、拨号计划和软电话验收
├─ serve.py              # 自包含启动入口
├─ run.ps1 / run.sh
└─ requirements.txt
```

## 7. 设计取舍与能力边界

申报书和答辩中应如实说明以下边界，避免把“原型”写成“运营商实测”：

1. **本地实验床，不是运营商网络实测。** 网页演示仍可用 `/api/call` 输出 SIP 语义和 `P-Spam-Indicator` 头域。FreeSWITCH ESL 控制器已验证拦截/放行，软电话可以注册并完成双向通话。
2. **令牌方案是“客户端生成 + 摘要注册”，用于模拟盲签发语义。** 云端只保存摘要、签发时刻、会话和消费状态，不保存令牌原文，也不能由摘要反推原文；但这不是完整 RSA/BBS+ 盲签名实现。完整盲签名对应专利权利要求 2。
3. **单节点演示。** 失效广播只演示一个被叫侧节点；多节点一致性、网络分区、广播重试不在本原型范围。
4. **PPCA 是可选扩展。** 当前只在“实验数据”页展示专利仿真数据，不进入主演示流程；分布式设备农场攻击的 PPCA 增强需要后续单独实现和录制。
5. **仿真数据与原型日志分区。** “实验数据”页的误拦率、刷标晋升率、计数偏差来自专利说明书，不是本原型运行统计。
6. **个人贡献标注。** 云端置信度引擎（熵、去重、状态机、版本管理）建议作为个人主导部分；SIP/ESL/前端如引入协作，按模块在 README 和代码注释中标注贡献比例。

## 8. 测试

```powershell
python -m pytest -q
```

当前测试覆盖：

- 同令牌同上下文重复只计 1 次；
- 6 个不同归属地/时间窗令牌触发 `BLOCKED`；
- 呼叫返回 `603` 并生成 `P-Spam-Indicator`；
- 申诉后版本 `v1 → v2`、状态 `COOLDOWN`、节点缓存 `REMOVED`；
- 申诉后再次呼叫 `ALLOW`；
- 冷却期复用旧令牌 `counted=false`、独立数保持 0；
- 白名单号码优先放行；
- 信誉分回升后，确认拦截降为疑似，版本号不变；
- 产品化 MVP：管理员登录、投诉工单、客服角色边界、申诉通过回滚、开放 API、策略更新、审计、限流。

当前结果：`9 passed`。

真实服务流程可跑：

```powershell
python scripts\demo_flow.py
```

## 9. 申报材料建议

- **申报书、软著、答辩 PPT** 使用技术名“置信协同拦截系统”，首次出现时附英文全称和 CCIS。
- **视频片头、演示界面、Logo** 使用“置信铃盾”，降低记忆成本。
- 演示视频字幕建议标注“本地原型环境 / 非运营商实测”；实验数据画面标注“专利仿真数据”。
- 若申报个人作品：韩睿茜应为第一发明人，个人承担 60% 以上研究工作；合作者均为学生且不超过 2 人，教师只能作为指导教师。
- 参赛材料中不要直接把专利申请文件当作作品提交；需准备在读证明、校内推荐、专利受理号/权属、作品完成时间证明、可运行原型、测试报告和应用证明。
