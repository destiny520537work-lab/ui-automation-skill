# UI Automation Testing Skill — Architecture Design Document

> **Scope:** OpenClaw-compatible UI Automation Skill (Taobao E-commerce Test)  
> **Date:** 2026-05-13

---

## 1. Overall Architecture Design

### 1.1 系统架构图

```
┌─────────────────────────────────────────────────────────────────────┐
│                        OpenClaw Framework                           │
│                                                                     │
│  ┌──────────────┐     ┌─────────────────────────────────────────┐  │
│  │  Feishu Bot  │────▶│             Skill Entry Point           │  │
│  │  (Webhook)   │     │         taobao_test_skill.py            │  │
│  └──────────────┘     └──────────────────┬──────────────────────┘  │
│                                          │                          │
│            ┌─────────────────────────────▼──────────────────────┐  │
│            │               TaskParserModule                      │  │
│            │   (解析飞书消息 → 结构化 TaskSpec)                   │  │
│            └─────────────────────────────┬──────────────────────┘  │
│                                          │ TaskSpec                 │
│            ┌─────────────────────────────▼──────────────────────┐  │
│            │          BrowserOrchestratorModule                  │  │
│            │                                                     │  │
│            │   ┌─────────────────────────────────────────────┐  │  │
│            │   │            ReAct Agent Loop                  │  │  │
│            │   │                                             │  │  │
│            │   │   Observation (page snapshot)               │  │  │
│            │   │        │                                    │  │  │
│            │   │        ▼                                    │  │  │
│            │   │   LLM Reasoning (GPT-4o / Claude)           │  │  │
│            │   │        │                                    │  │  │
│            │   │        ▼                                    │  │  │
│            │   │   Action (tool call selection)              │  │  │
│            │   │        │                                    │  │  │
│            │   │        ▼                                    │  │  │
│            │   │   AtomicToolsModule (执行)                  │  │  │
│            │   │        │                                    │  │  │
│            │   │        └─────── loop until done ───────────┘  │  │
│            │   └─────────────────────────────────────────────┘  │  │
│            └─────────────────────────────┬──────────────────────┘  │
│                                          │ TestResult               │
│            ┌─────────────────────────────▼──────────────────────┐  │
│            │             ResultReporterModule                    │  │
│            │         (格式化结果 → 回传飞书)                      │  │
│            └─────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────────┘
```

### 1.2 为什么禁止硬编码线性工作流

**硬编码方式的根本缺陷：**

| 问题 | 说明 |
|------|------|
| 页面结构随时变化 | 淘宝 DOM 结构会 A/B 测试，按钮位置随时变动 |
| 条件分支无穷多 | 登录弹窗/验证码/活动遮罩等异常场景无法枚举 |
| 零泛化能力 | 任务换成"京东搜索"就完全失效 |
| 维护成本极高 | 每次页面改版都需要人工重写 step 序列 |

**Agent 动态编排的解法：**

LLM 在每一步观察当前页面真实状态（截图 + DOM 文本），自主推理下一步应该调用哪个原子工具。工作流由 LLM 在运行时生成，不由代码在编写时固化。这使系统天然具备：
- **容错性**：遇到弹窗自动关闭，遇到验证码报告异常
- **泛化性**：同一 Skill 稍改 TaskSpec 即可适配其他电商站点
- **可审计性**：每一步的 Observation → Reasoning → Action 均可记录和回放

### 1.3 设计模式：ReAct（Reason + Act）

```
while not done and steps < MAX_STEPS:
    observation = take_page_snapshot()          # 截图 + 提取 DOM 文本
    thought, action = llm.reason(observation)   # LLM 决策
    result = tools[action.name](**action.args)  # 调用原子工具
    memory.append(thought, action, result)      # 写入上下文
```

---

## 2. Core Module Design

### 2.1 TaskParserModule — 飞书消息解析

**职责：** 接收飞书 Webhook 推送的原始消息，解析出结构化任务描述。

**输入：**
```json
{
  "msg_type": "text",
  "content": {
    "text": "测试任务：搜索索尼耳机，好评率≥99%，加入购物车"
  },
  "open_id": "ou_xxx"
}
```

**输出（TaskSpec）：**
```python
@dataclass
class TaskSpec:
    goal: str            # "搜索索尼耳机，好评率≥99%，加入购物车"
    target_url: str      # "https://www.taobao.com/"
    constraints: dict    # {"min_rating": 0.99, "keyword": "索尼耳机"}
    requester_id: str    # 回传用的飞书 open_id
```

**关键设计：** 使用 LLM 做意图解析而非正则匹配，使模块能处理自然语言变体指令。

---

### 2.2 BrowserOrchestratorModule — LLM 驱动的浏览器编排

**职责：** 维护 ReAct 主循环，管理浏览器会话生命周期，协调 LLM 与原子工具的交互。

**输入：** `TaskSpec`

**输出：**
```python
@dataclass
class TestResult:
    status: Literal["success", "partial", "failed"]
    steps_taken: list[StepRecord]   # 每步的 thought/action/result
    cart_items: list[dict]          # 加入购物车的商品列表
    error_message: str | None
    screenshot_path: str | None     # 最终状态截图
```

**系统提示词（System Prompt）设计要点：**

```
你是一个专业的 UI 自动化测试 Agent。
你的任务是：{task.goal}
当前页面信息将通过 observation 提供。
你必须通过调用工具来操作浏览器。
不要假设页面状态，每次行动前先读取 observation。
任务完成后调用 task_complete 工具。
```

---

### 2.3 AtomicToolsModule — 原子操作工具集

**职责：** 封装所有可被 LLM 调用的浏览器操作，每个工具职责单一、参数自描述。

| 工具名 | 职责 | 关键参数 |
|--------|------|----------|
| `navigate` | 访问 URL | `url: str` |
| `click` | 点击元素 | `description: str`（语义描述，非 CSS 选择器） |
| `input_text` | 向输入框输入文字 | `description: str`, `text: str` |
| `read_page_content` | 提取页面可见文本和结构 | — |
| `take_screenshot` | 截图并返回 base64 | — |
| `scroll` | 滚动页面 | `direction: str`, `amount: int` |
| `extract_elements` | 批量提取符合语义的元素列表 | `query: str` |
| `wait_for_load` | 等待页面加载完成 | `timeout: int` |
| `task_complete` | 声明任务完成，传出结果 | `summary: str`, `items: list` |

**接口规范（OpenClaw Tool Schema）：**
```python
# 每个工具注册为 OpenClaw AtomicTool，LLM 通过 function calling 调用
class ClickTool(AtomicTool):
    name = "click"
    description = "Click a UI element described in natural language"
    parameters = {
        "description": {
            "type": "string",
            "description": "Natural language description of the element to click, e.g. '搜索按钮', '登录弹窗的关闭按钮'"
        }
    }

    async def execute(self, description: str) -> ToolResult:
        locator = await self.page_resolver.find_by_semantic(description)
        await locator.click()
        return ToolResult(success=True, message=f"Clicked: {description}")
```

---

### 2.4 ResultReporterModule — 结果回传飞书

**职责：** 将 `TestResult` 格式化为飞书消息卡片，通过飞书 API 回传给请求方。

**输入：** `TestResult` + `requester_id`

**输出：** 飞书富文本消息卡片（JSON）

**消息卡片结构：**
```json
{
  "msg_type": "interactive",
  "card": {
    "header": { "title": "UI 自动化测试报告 — 索尼耳机" },
    "elements": [
      { "tag": "div", "text": "状态：✅ 成功 | 步骤数：12" },
      { "tag": "div", "text": "加入购物车商品：\n- 索尼WH-1000XM5 ¥2199 好评率:99.2%\n- 索尼WF-1000XM4 ¥1399 好评率:99.5%" },
      { "tag": "img", "img_key": "<final_screenshot_key>" }
    ]
  }
}
```

---

## 3. Technology Stack & Rationale

### 3.1 技术选型表

| 组件 | 选型 | 选择理由 |
|------|------|----------|
| 语言运行时 | Python 3.11+ | asyncio 成熟，LLM SDK 生态最完整 |
| 浏览器自动化 | Playwright (async) | 比 Selenium 启动更快，原生支持异步，CDP 协议更稳定，支持有头/无头切换 |
| LLM 编排 | OpenAI SDK / Anthropic SDK | function calling 支持完善，可无缝切换模型 |
| 飞书集成 | python-lark (lark-oapi) | 飞书官方 Python SDK，支持 Webhook 接收和消息发送 |
| Agent 框架 | OpenClaw Skill API | 任务要求兼容框架，Skill 注册 / Tool 注册 / 上下文管理均走框架标准接口 |
| Cookie 持久化 | Playwright storage_state | 原生支持 Cookie + localStorage 序列化，无需额外依赖 |
| 页面语义理解 | LLM + DOM 文本提取 | 不依赖固定选择器，用语言模型理解页面内容 |

### 3.2 为什么选 Playwright 而非 Selenium

```
Playwright 优势：
  ├── 原生 async/await 支持 → 与 asyncio LLM 调用无缝结合
  ├── 自动等待元素可交互 → 减少显式 wait 代码
  ├── storage_state API → Cookie 持久化一行搞定
  ├── 有头模式更难被检测 → 规避反爬
  └── Page.content() + screenshot() → observation 数据获取简洁
```

---

## 4. Non-Linear Dynamic Orchestration Design

### 4.1 原子工具注册方式（OpenClaw 兼容）

```python
from openclaw import Skill, AtomicTool, register_skill

@register_skill("taobao_ui_test")
class TaobaoTestSkill(Skill):
    tools = [
        NavigateTool, ClickTool, InputTextTool,
        ReadPageContentTool, TakeScreenshotTool,
        ScrollTool, ExtractElementsTool, TaskCompleteTool,
    ]

    async def run(self, task_spec: TaskSpec) -> TestResult:
        orchestrator = BrowserOrchestratorModule(self.tools)
        return await orchestrator.run(task_spec)
```

### 4.2 ReAct 主循环实现

```python
async def run(self, task_spec: TaskSpec) -> TestResult:
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT.format(goal=task_spec.goal)},
    ]
    
    for step in range(MAX_STEPS):
        # Observation: 获取当前页面状态
        page_text = await self.tools.read_page_content()
        screenshot_b64 = await self.tools.take_screenshot()
        
        messages.append({
            "role": "user",
            "content": [
                {"type": "text", "text": f"Step {step+1}. Current page:\n{page_text}"},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{screenshot_b64}"}},
            ]
        })
        
        # Reason + Act: LLM 决策
        response = await llm.chat(messages, tools=self.tool_schemas)
        tool_call = response.tool_calls[0]
        
        if tool_call.name == "task_complete":
            return self._build_result(tool_call.args, messages)
        
        # Execute action
        result = await self.tools.execute(tool_call.name, tool_call.args)
        
        messages.append({
            "role": "tool",
            "tool_call_id": tool_call.id,
            "content": str(result),
        })
    
    return TestResult(status="failed", error_message="Max steps reached")
```

### 4.3 非线性编排的体现

LLM 在运行时根据实际页面状态自主决定调用序列。以下是同一任务可能产生的两种不同执行路径，均属正常：

**路径 A（无验证码）：**
```
navigate → read_page_content → click(登录按钮) → input_text(用户名) 
→ input_text(密码) → click(确认登录) → input_text(搜索框, 索尼耳机) 
→ click(搜索按钮) → extract_elements(商品列表) → click(好评率筛选) 
→ extract_elements(符合条件商品) → click(加入购物车) → task_complete
```

**路径 B（出现滑块验证码）：**
```
navigate → read_page_content → click(登录按钮) → input_text(用户名)
→ input_text(密码) → click(确认登录) → read_page_content(检测到验证码)
→ [上报异常] → task_complete(status=partial, error="captcha_detected")
```

两条路径均由 LLM 在运行时推理生成，代码层面零感知。

---

## 5. Key Technical Challenges

### 5.1 淘宝反爬机制应对

**问题：** 淘宝对自动化浏览器有多层检测（`navigator.webdriver`、鼠标轨迹异常、请求频率等）。

**解决方案：**

```python
# 1. 禁用 headless 模式，使用真实浏览器窗口
browser = await playwright.chromium.launch(headless=False)

# 2. 注入 stealth 脚本，抹去 webdriver 特征
await page.add_init_script("""
    Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
""")

# 3. 随机化 User-Agent
context = await browser.new_context(
    user_agent=random.choice(USER_AGENT_POOL),
    viewport={"width": 1366, "height": 768},
    locale="zh-CN",
)

# 4. 操作间随机延时（由 LLM 调用 wait_for_load 工具来隐式引入）
await asyncio.sleep(random.uniform(0.8, 2.5))
```

### 5.2 登录状态持久化

**问题：** 每次测试重新登录会触发风控，且效率低。

**解决方案：使用 Playwright storage_state Cookie 持久化**

```python
COOKIE_FILE = Path("~/.ui-automation/taobao_session.json").expanduser()

async def get_browser_context(playwright):
    browser = await playwright.chromium.launch(headless=False)
    if COOKIE_FILE.exists():
        # 复用已有 Cookie，跳过登录流程
        context = await browser.new_context(storage_state=str(COOKIE_FILE))
    else:
        context = await browser.new_context()
        # LLM 完成登录后保存
        await context.storage_state(path=str(COOKIE_FILE))
    return context
```

**登录检测逻辑由 LLM 承担：** Agent 每次执行前调用 `read_page_content`，如果检测到已登录状态（页面出现用户名/头像），直接跳过登录步骤。

### 5.3 动态元素定位（语义定位 vs CSS 选择器）

**问题：** 淘宝页面 DOM 类名高度混淆（如 `.tb-main-searchbar-123abc`），且随版本频繁变更。

**解决方案：LLM 语义理解 + Playwright text locator**

```python
async def find_by_semantic(self, description: str) -> Locator:
    """
    不使用固定 CSS 选择器。
    先让 LLM 从页面文本中识别目标元素的文字特征，
    再用 Playwright 的文本/role locator 定位。
    """
    page_content = await self.page.content()
    
    # LLM 分析页面内容，返回元素的文字特征
    selector_hint = await llm.extract_selector_hint(description, page_content)
    # selector_hint 例如: {"text": "加入购物车", "role": "button"}
    
    if selector_hint.get("role"):
        return self.page.get_by_role(selector_hint["role"], name=selector_hint["text"])
    return self.page.get_by_text(selector_hint["text"])
```

### 5.4 好评率提取

**问题：** 淘宝商品列表中好评率的位置和格式不固定，可能在：
- 商品卡片 hover 后才显示的 tooltip
- 商品详情页的独立区块
- 以图片而非文字形式展示

**解决方案：多层语义提取策略**

```python
# AtomicTool: extract_elements
# LLM 调用示例: extract_elements(query="页面中所有商品的名称、价格和好评率")
# 工具内部做两件事:
# 1. 提取页面全部文本块
# 2. 让 LLM 从文本中识别好评率相关字段（支持"99%好评"、"好评率99.2%"等多种表达）

async def extract_elements(self, query: str) -> list[dict]:
    page_text = await self.page.inner_text("body")
    screenshot = await self.page.screenshot()
    
    # 多模态提取：文本 + 截图同时传给 LLM
    items = await llm.extract_structured_data(
        query=query,
        text=page_text,
        image=screenshot,
        schema={"name": str, "price": float, "rating": float},
    )
    return items
```

---

## 6. OpenClaw Skill Registration Example

```python
# taobao_test_skill.py — OpenClaw Skill entry point

from openclaw import register_skill, SkillConfig
from .modules.task_parser import TaskParserModule
from .modules.orchestrator import BrowserOrchestratorModule
from .modules.reporter import ResultReporterModule

@register_skill(
    name="taobao_ui_test",
    version="1.0.0",
    description="LLM-driven UI automation test for Taobao e-commerce flows",
    triggers=["feishu_webhook"],
)
async def taobao_test_skill(raw_event: dict, config: SkillConfig):
    # 1. Parse task from Feishu message
    parser = TaskParserModule(llm_client=config.llm)
    task_spec = await parser.parse(raw_event)

    # 2. Run browser agent
    orchestrator = BrowserOrchestratorModule(
        llm_client=config.llm,
        max_steps=config.get("max_steps", 30),
    )
    result = await orchestrator.run(task_spec)

    # 3. Report back to Feishu
    reporter = ResultReporterModule(feishu_client=config.feishu)
    await reporter.send(result, requester_id=task_spec.requester_id)
```

---

## 7. Security & Configuration

```yaml
# config.yaml — 外部化所有敏感配置，不进代码
feishu:
  app_id: ${FEISHU_APP_ID}
  app_secret: ${FEISHU_APP_SECRET}

llm:
  provider: openai           # 可切换: anthropic / local
  model: gpt-4o
  api_key: ${OPENAI_API_KEY}

browser:
  headless: false            # 淘宝场景必须 false
  cookie_path: ~/.ui-automation/taobao_session.json
  stealth: true

agent:
  max_steps: 30
  step_timeout_seconds: 15
```

---

## 8. Summary

本设计的核心差异化在于三点：

1. **真正的非线性编排**：工作流由 LLM 在运行时推理生成，代码只定义原子工具和终止条件，没有任何 step1→step2 硬编码。

2. **语义定位代替 CSS 选择器**：Agent 用自然语言描述操作目标，通过 LLM 理解页面内容定位元素，对 DOM 结构变化免疫。

3. **OpenClaw 原生兼容**：Skill / AtomicTool / Trigger 均走框架标准接口，任意电商站点的测试任务可通过替换 `target_url` 和 `constraints` 复用同一 Skill。

---

# Designed by: [Architecture Agent]
