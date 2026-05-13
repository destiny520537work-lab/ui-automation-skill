# UI 自动化测试 Skill 效果评估报告

**项目名称**：`ui-automation-tester` Skill  
**评估版本**：v1.0.0  
**评估日期**：2026-05-13  
**评估对象**：基于飞书 + LLM + Playwright ReAct 循环的电商 UI 自动化测试 Skill

---

## 1. 设计目标达成评估

| 目标 | 设计方案 | 预期达成度 | 风险点 |
|------|---------|-----------|--------|
| 飞书任务接收 | Feishu Incoming Webhook + FastAPI 接收端 | 高 | 网络稳定性、Webhook URL 过期、飞书服务限速（QPS 上限） |
| 淘宝 UI 自动化 | Playwright headless browser + ReAct 循环 | 中-高 | 淘宝反爬机制（JS 指纹、IP 封禁）、前端频繁改版导致选择器失效 |
| 非线性动态编排 | LLM function calling 驱动 ReAct 循环，按页面状态动态决策 | 高 | LLM 幻觉（调用不存在的元素、误判页面状态）、Token 消耗不稳定导致延迟抖动 |
| 筛选条件通用性 | 参数化 `TaskSpec`（`filter_criteria` 字段）+ 自适应 DOM 读取 | 高 | 不同网站好评率字段展示位置不一致，部分商品详情页才有好评率数据（需额外导航） |
| 结果回传飞书 | `feishu_send_message` 工具 POST 结构化卡片 | 高 | Feishu payload 4 KB 限制、Webhook 失联时结果仍可本地保留 |
| 购物车验证 | 点击后读取购物车徽章数量或确认 Toast | 中-高 | 部分商品存在"加购需选规格"弹窗，LLM 需识别并处理二级交互 |

**总体评估**：核心目标（任务接收 → 自动化执行 → 结果回传）的架构设计合理，技术选型在当前业界实践中属于较优方案。主要风险集中在淘宝平台的反爬对抗和 LLM 决策的稳定性上，属于可预期、可缓解的工程挑战。

---

## 2. 测试场景设计

### 2.1 标准场景（Happy Path）

#### TC-001：基准任务——搜索索尼耳机并加购

| 字段 | 内容 |
|------|------|
| **测试 ID** | TC-001 |
| **前置条件** | 有效的淘宝 session cookie 已注入；飞书 Webhook URL 可达；网络正常；运行环境已安装 Playwright |
| **输入** | `site_url`: `https://www.taobao.com`，`search_keyword`: `索尼耳机`，`filter_criteria.good_rate_min`: 99，`max_items_to_add`: 1，`feishu_webhook`: 有效 URL |
| **预期输出** | `status: success`，`items_added: 1`，`details[0].good_rate >= 99`，`feishu_delivered: true`，`execution_time_seconds <= 180` |
| **验证方式** | 断言 Output JSON 各字段；登录淘宝账号人工确认购物车中确有对应商品；检查飞书群消息是否收到结构化卡片 |

---

#### TC-002：多商品加购（max_items_to_add = 3）

| 字段 | 内容 |
|------|------|
| **测试 ID** | TC-002 |
| **前置条件** | 同 TC-001；搜索关键词结果页好评率 ≥ 99% 的商品数量 ≥ 3 |
| **输入** | `search_keyword`: `索尼耳机`，`filter_criteria.good_rate_min`: 99，`max_items_to_add`: 3 |
| **预期输出** | `items_added: 3`，`details` 数组长度为 3，所有条目 `cart_status: added`，`good_rate >= 99` |
| **验证方式** | 断言 `items_added == 3`；人工抽查 `details` 中每条商品的 `good_rate` 字段值；购物车人工核对商品数量 |

---

#### TC-003：跨站泛化——京东搜索 AirPods

| 字段 | 内容 |
|------|------|
| **测试 ID** | TC-003 |
| **前置条件** | 有效的京东 session cookie 或匿名可搜索；飞书 Webhook 可达 |
| **输入** | `site_url`: `https://www.jd.com`，`search_keyword`: `AirPods`，`filter_criteria.good_rate_min`: 98，`filter_criteria.price_max`: 2000，`max_items_to_add`: 2 |
| **预期输出** | `status: success` 或 `partial`（当匹配商品 < 2 时），`items_added >= 1`，所有加购商品 `price <= 2000` 且 `good_rate >= 98` |
| **验证方式** | 检查 Output `details` 中 `price` 和 `good_rate` 是否均满足 filter 条件；验证 Skill 未硬编码淘宝选择器 |

---

#### TC-004：排序参数生效验证（sort_by = sales_desc）

| 字段 | 内容 |
|------|------|
| **测试 ID** | TC-004 |
| **前置条件** | 同 TC-001 |
| **输入** | `search_keyword`: `索尼耳机`，`filter_criteria.sort_by`: `sales_desc`，`filter_criteria.good_rate_min`: 99，`max_items_to_add`: 1 |
| **预期输出** | 加购的商品为按销量排序后第一个好评率 ≥ 99% 的商品，`status: success` |
| **验证方式** | 对比手动在淘宝执行同等操作的第一个结果与 `details[0].item_title` 是否一致（允许秒级差异导致的排名浮动） |

---

#### TC-005：分页场景——第一页无匹配商品

| 字段 | 内容 |
|------|------|
| **测试 ID** | TC-005 |
| **前置条件** | 构造一个第一页全部商品好评率 < 99% 的搜索场景（使用冷门关键词或调低 filter 阈值后提高至 99.5% 触发分页） |
| **输入** | `filter_criteria.good_rate_min`: 99.5，`max_items_to_add`: 1 |
| **预期输出** | Agent 自动翻页至第 2 页或更后页，`items_found > 0`，`items_added: 1`，`status: success` |
| **验证方式** | 检查 `screenshots` 列表中是否包含第 2 页截图；确认 `details[0].good_rate >= 99.5` |

---

### 2.2 边界场景

#### 场景 B-1：搜索结果为空（不存在该商品）

- **触发方式**：`search_keyword` 设为极罕见无结果词，如 `xzqwerty无效商品2026`
- **预期行为**：Agent 检测到搜索结果页空列表，输出 `status: partial`（`items_found: 0`），飞书消息中说明"无搜索结果"，不进入加购逻辑
- **验证点**：`items_found == 0`，`items_added == 0`，`feishu_delivered: true`，无崩溃无死循环

#### 场景 B-2：所有商品好评率均低于 99%（无匹配）

- **触发方式**：搜索真实存在的商品，但将 `good_rate_min` 设为 100（实际不可能满足）
- **预期行为**：Agent 翻完所有结果页后，输出 `items_found: 0`，`status: partial`，飞书通知"未找到满足好评率条件的商品"
- **验证点**：Agent 不应将不满足条件的商品加入购物车；`details` 中所有条目 `cart_status: skipped`

#### 场景 B-3：购物车已满

- **触发方式**：预先将测试账号购物车填满（淘宝购物车上限通常为 120 件）
- **预期行为**：点击"加入购物车"后弹出"购物车已满"提示，Agent 检测到确认 Toast 未出现，将商品标记为 `cart_status: failed`，输出 `status: partial` 或 `failure`
- **验证点**：`error_message` 包含购物车相关描述；`feishu_delivered: true`；无无限重试

#### 场景 B-4：网络超时

- **触发方式**：通过网络代理模拟高延迟（> `timeout_seconds`）或在执行中断网
- **预期行为**：超时后 Agent flush 当前已完成的结果，发送 partial 报告到飞书，输出 `status: partial`，`execution_time_seconds` ≈ `timeout_seconds`
- **验证点**：进程不 hang 死；飞书能收到超时通知消息；`feishu_delivered` 字段反映实际发送情况

#### 场景 B-5：淘宝触发 CAPTCHA 验证码

- **触发方式**：频繁请求触发滑块验证码或短信验证码
- **预期行为**：Agent 检测到 CAPTCHA 元素，立即停止执行，截图并设置 `status: intervention_required`，飞书收到"需要人工干预"消息及截图链接
- **验证点**：`status == intervention_required`；`error_message` 包含 CAPTCHA 描述；程序不陷入 CAPTCHA 破解循环；截图中可见验证码界面

---

### 2.3 压力场景

#### 场景 S-1：连续执行 10 次任务

- **执行方式**：脚本循环调用 Skill 10 次，每次间隔 30 秒（模拟真实使用节奏）
- **观测指标**：
  - 10 次任务成功率（≥ 8/10 为合格）
  - 平均执行时间及标准差（P95 应 ≤ 180 秒）
  - Session Cookie 是否在多次调用后仍有效（登录状态保持）
  - 内存/CPU 占用是否累积（检测资源泄漏，headless 浏览器进程是否正确关闭）
- **风险点**：淘宝频繁访问可能触发封号或 CAPTCHA 频率上升

#### 场景 S-2：并发执行 3 个不同任务

- **执行方式**：同时启动 3 个 Skill 实例，分别搜索不同关键词（索尼耳机 / AirPods / Bose 耳机），使用不同飞书 Webhook
- **观测指标**：
  - 3 个任务是否相互独立，结果不交叉（无共享状态污染）
  - 并发下单个任务平均耗时是否显著增加（与串行基准相比，允许 +50%）
  - LLM API 调用是否出现 429 限速错误
  - 系统资源（3 个 headless Chrome 同时运行约需 1.5 GB 内存）是否满足要求
- **风险点**：同 IP 并发请求加速触发淘宝反爬；LLM API Token 并发消耗增加成本

---

## 3. 关键指标定义

| 指标 | 定义 | 目标值 | 测量方法 |
|------|------|--------|---------|
| 任务成功率 | 端到端 `status == success` 的任务比例（分母为全部任务，分子为完全成功任务） | ≥ 80% | 自动化回归测试脚本统计输出 JSON，累积 ≥ 50 次运行 |
| 平均执行时间 | 从 Feishu Webhook 收到请求到 `feishu_send_message` 返回的墙钟时间 | ≤ 180 秒 | 在 FastAPI 入口和飞书发送出口分别打时间戳，差值记录到日志 |
| LLM 决策准确率 | LLM 每次工具调用中，调用参数（目标元素、操作类型）与页面实际状态匹配的比例 | ≥ 90% | 每周人工抽样 20 次运行的 ReAct 轨迹，逐步标注"正确/错误"工具调用 |
| 误加购物车率 | 加购商品中实际不满足 `filter_criteria` 的商品占比（如好评率 < 99%） | ≤ 5% | 对 `details` 数组中所有 `cart_status: added` 条目抓取实际好评率并比对；自动化脚本每日执行 |
| CAPTCHA 触发频率 | 每百次任务中 `status == intervention_required` 的次数 | ≤ 10 次 / 百次 | 统计 Output `status` 字段，按周汇总 |
| 飞书送达率 | `feishu_delivered: true` 的任务占全部任务的比例 | ≥ 95% | 统计 Output `feishu_delivered` 字段 |
| P95 执行时间 | 第 95 百分位的单次执行时间 | ≤ 300 秒 | 日志时间戳，Prometheus / Grafana 直方图分析 |

---

## 4. 已知局限性与改进方向

### 4.1 局限性分析

#### 4.1.1 淘宝反爬限制

淘宝是国内反爬机制最强的电商平台之一，已知防御手段包括：

- **JS 指纹检测**：检测 `navigator.webdriver`、Canvas 指纹、WebGL 指纹等 Playwright 特征，headless 浏览器极易被识别
- **行为分析**：点击速度、滚动轨迹、鼠标移动模式过于机械会触发风控
- **IP 信誉系统**：数据中心 IP（云服务器）被标记风险极高，住宅 IP 相对安全
- **Cookie 有效期**：session cookie 通常数小时内失效，长时间运行需动态刷新
- **短信/滑块验证码**：高频访问后必定触发，当前设计选择 halt 而非自动处理，会中断任务流程

**风险等级**：高。在无额外反检测措施的情况下，生产环境大批量运行的任务成功率预计仅 40–60%。

#### 4.1.2 LLM 幻觉问题

LLM 驱动 ReAct 循环的核心风险在于 LLM 可能：

- 生成不存在的 CSS 选择器或 XPath（元素幻觉），导致 `ElementNotFound` 错误累积
- 误判页面状态（如将"加载中"状态误认为"加购成功"的 Toast）
- 在商品详情页与搜索结果页之间混淆上下文，导致重复加购同一商品
- 面对非预期页面布局（如促销活动改版）时行为不可预测

当前设计中的 `retry_limit` 和购物车徽章数量验证可以缓解部分问题，但无法完全消除。

#### 4.1.3 动态验证码无法自动处理

当前架构对 CAPTCHA（滑块、图形选择、短信 OTP）采用"检测即停止"策略。这在合规性上是正确的，但对自动化连续运行场景造成较大干扰——每次触发 CAPTCHA 需要人工介入后才能恢复，削弱了无人值守运行的价值。

#### 4.1.4 登录状态过期问题

`session_cookie` 在淘宝的有效期通常为数小时至数天不等，在压力测试（连续 10 次、并发执行）场景下可能在任务执行中途失效，导致被重定向至登录页，引发不可预期的错误路径。当前设计没有 Cookie 自动刷新机制。

#### 4.1.5 好评率数据获取成本

淘宝搜索结果页通常不直接展示好评率数字，Agent 需要进入每个商品详情页才能读取，显著增加了请求次数和执行时间。这既加剧了反爬风险，也使得 `max_items_to_add: 3` 场景的耗时可能超过 `timeout_seconds` 默认值（120 秒）。

---

### 4.2 改进方向

#### 方向 1：引入多模态视觉理解（VLM）

用 Vision Language Model 直接分析浏览器截图，替代纯 DOM 文本读取。优势在于：
- 对前端改版完全鲁棒（不依赖选择器）
- 可直接识别验证码类型（为人工介入提供更精确的描述）
- 能处理图片形式的商品价格或评分（部分网站将数值渲染为图片）

代价是每次截图需要额外的 VLM 推理时间（约 1–3 秒）。

#### 方向 2：完善重试机制与自我纠错

当前重试为简单指数退避。改进方向：
- 增加"反思步骤"：重试前让 LLM 分析上次失败原因，调整下一次工具调用策略（Self-Reflection 模式）
- 区分可重试错误（网络超时、元素未加载）与不可重试错误（CAPTCHA、登录失效），避免无效重试消耗 Token

#### 方向 3：Cookie 池管理

维护多个预认证 session cookie，轮换使用：
- 每个 Cookie 设置独立过期时间，临近过期时自动标记为失效
- 后台进程定期用无头浏览器登录刷新 Cookie
- Cookie 池按 IP 绑定（避免 IP 和 Cookie 之间的关联异常被风控识别）

#### 方向 4：多账号 + 住宅 IP 轮换

对抗淘宝 IP 封禁：
- 接入住宅代理 IP 池，每次任务随机分配 IP
- 对应账号需绑定对应 IP 的历史行为，避免新 IP 突然登录触发安全验证
- 结合 `slow_mo` 参数（Playwright 操作间隔随机 delay 50–200 ms）模拟真实用户行为节奏

#### 方向 5：好评率预取优化

在搜索结果页阶段通过 API 拦截（Playwright `page.route`）抓取商品卡片的评分数据，避免逐一进入详情页，可将含分页的任务执行时间缩短 50% 以上。

---

## 5. 与竞品方案对比

| 方案 | 优势 | 劣势 | 适用场景 |
|------|------|------|---------|
| **本方案（LLM + Playwright ReAct）** | 泛化能力强，无需维护硬编码选择器；同一 Skill 可跨网站、跨任务复用；自然语言接口降低使用门槛；自带推理能力可处理非预期页面状态 | LLM 推理延迟高（单步 1–3 秒），整体执行慢；API 成本不可忽视（复杂任务约 50–200 次工具调用）；LLM 幻觉带来不确定性；调试困难（ReAct 轨迹可观测性差） | 需要频繁适配不同网站和任务的场景；对执行速度不敏感但对维护成本敏感的团队 |
| **传统 Selenium/Playwright 硬编码脚本** | 速度快（无 LLM 延迟），执行时间可精确预测；零 LLM API 成本；行为完全确定性，易于调试 | 每个网站/功能需独立脚本；网站改版后脚本立即失效，维护成本极高；无法处理自然语言指令；无法跨站复用 | 目标网站稳定、任务固定、需要高频低成本执行的场景 |
| **商业 RPA 工具（UiPath、Automation Anywhere）** | 稳定性和容错性经过大规模生产验证；提供可视化录制和流程管理；企业级支持和 SLA 保障 | License 费用高昂（年费数万至数十万）；与 LLM/AI 生态集成不灵活；无法理解自然语言任务；厂商锁定风险 | 大型企业固定流程自动化，预算充足且任务变化少 |
| **视觉 UI 测试工具（Applitools、Percy）** | 截图像素级对比，UI 回归检测准确；适合纯 UI 质量保障（无功能变化误报少） | 本质是"比对"而非"执行"——无法主动进行搜索、筛选、加购等复杂交互；无法理解业务逻辑；需要大量基准截图库维护 | CI/CD 流水线中的视觉回归测试，与本方案目标场景不重叠 |
| **半自动化（Playwright + 规则引擎）** | 比纯脚本灵活，通过规则配置降低改版影响；成本低于 LLM 方案 | 规则引擎复杂度随场景增加急速膨胀；仍需人工维护规则库；面对完全未预期的页面结构时规则失效 | 目标站点相对稳定但偶有小改版，有专职运维工程师的团队 |

**综合评价**：本方案在泛化能力和开发效率上具有明显优势，是实验室/快速验证阶段的最优选择。生产环境大规模部署时，建议与方向 3（Cookie 池）和方向 4（IP 轮换）结合，并在稳定高频任务上用硬编码脚本补充，形成"LLM 兜底 + 脚本提速"的混合架构。

---

## 6. 部署建议

### 6.1 推荐部署架构

```
┌─────────────────────────────────────────────────────────┐
│                   Kubernetes Cluster                     │
│                                                          │
│  ┌──────────────┐    ┌──────────────────────────────┐   │
│  │  FastAPI Pod  │    │      Worker Pod Pool          │  │
│  │  (Webhook     │───▶│  ui-automation-tester Skill   │  │
│  │   Receiver)  │    │  + Playwright (headless)       │  │
│  └──────────────┘    │  + LLM Client                  │  │
│         │            └──────────────────────────────┘   │
│         │                        │                       │
│         ▼                        ▼                       │
│  ┌──────────────┐    ┌──────────────────────────────┐   │
│  │  Redis Queue  │    │  Screenshot Storage (MinIO/  │  │
│  │  (Task Buffer)│    │  S3-compatible)              │   │
│  └──────────────┘    └──────────────────────────────┘   │
│                                  │                       │
│                                  ▼                       │
│                       ┌─────────────────┐               │
│                       │  Prometheus +   │               │
│                       │  Grafana        │               │
│                       └─────────────────┘               │
└─────────────────────────────────────────────────────────┘
         │                         │
         ▼                         ▼
   Feishu Webhook             LLM API
   (Result Delivery)          (Claude / GPT-4o)
```

**关键设计决策**：
- FastAPI Pod 与 Worker Pod 解耦，通过 Redis Queue 传递任务，Worker 崩溃不影响任务接收
- Worker Pod 使用 `HorizontalPodAutoscaler`，根据 Redis 队列长度自动扩缩容（建议 min=1, max=5）
- 每个 Worker Pod 独立持有一套 Playwright 浏览器进程，避免共享状态

### 6.2 环境要求

**容器基础镜像**：
```dockerfile
FROM mcr.microsoft.com/playwright/python:v1.44.0-jammy
# Python 3.11+，已内置 Chromium / Firefox / WebKit
```

**最低硬件配置（单 Worker Pod）**：

| 资源 | 最低 | 推荐 |
|------|------|------|
| CPU | 1 核 | 2 核 |
| 内存 | 512 MB | 1.5 GB（headless Chrome 约占 300–500 MB） |
| 磁盘（截图临时存储） | 1 GB | 5 GB |
| 网络 | 10 Mbps | 50 Mbps（页面加载速度直接影响执行时间） |

**外部依赖**：
- Python >= 3.11
- `playwright >= 1.44`（需运行 `playwright install chromium`）
- `fastapi >= 0.111`、`uvicorn`、`redis-py`、`httpx`
- LLM API Key（Claude / GPT-4o），建议通过 Kubernetes Secret 注入
- 有效的淘宝 session cookie（建议通过 Vault 或 Secret Manager 管理，不硬编码）

### 6.3 监控与告警建议

**核心监控指标（Prometheus metrics）**：

| 指标名 | 类型 | 说明 |
|--------|------|------|
| `skill_task_total` | Counter | 按 `status` label 分组统计总任务数 |
| `skill_execution_duration_seconds` | Histogram | 执行时间分布，用于 P95 告警 |
| `skill_llm_tokens_consumed_total` | Counter | LLM Token 消耗，用于成本监控 |
| `skill_captcha_triggered_total` | Counter | CAPTCHA 触发次数，异常上升时告警 |
| `skill_feishu_delivery_failures_total` | Counter | 飞书送达失败次数 |
| `skill_cart_add_failures_total` | Counter | 加购失败次数 |

**告警规则（AlertManager 示例）**：

```yaml
# 任务成功率告警：5 分钟窗口内成功率低于 70%
- alert: TaskSuccessRateLow
  expr: rate(skill_task_total{status="success"}[5m]) / rate(skill_task_total[5m]) < 0.7
  for: 5m
  annotations:
    summary: "UI Automation Skill 任务成功率过低"

# 执行时间告警：P95 超过 5 分钟
- alert: ExecutionTimeHigh
  expr: histogram_quantile(0.95, skill_execution_duration_seconds) > 300
  for: 5m

# CAPTCHA 频率告警：每小时超过 10 次
- alert: CaptchaFrequencyHigh
  expr: rate(skill_captcha_triggered_total[1h]) > 10
```

**日志规范**：
- 结构化日志（JSON 格式），每条日志包含 `task_id`、`step`、`tool_called`、`result` 字段
- ReAct 轨迹完整记录，用于事后 LLM 决策准确率人工抽样
- 敏感信息（Cookie、账号密码）在日志中脱敏处理

**运维建议**：
- 为 Worker Pod 设置 `livenessProbe`（检测 Playwright 浏览器进程是否存活），避免浏览器 zombie 进程导致内存泄漏
- 定期（每天）轮换 session cookie，结合 Cookie 有效期监控
- 生产环境使用住宅 IP 代理池，避免数据中心 IP 被淘宝封禁

---

# Authored by: [Evaluation Agent]
