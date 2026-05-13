# UI Automation Testing Skill

---

## Deliverables Overview

| File | Description | Lines |
|------|-------------|-------|
| `DESIGN.md` | Architecture design: system diagram, module breakdown, tech stack | 497 |
| `SKILL.md` | openclaw-compatible Skill definition with full JSON Schema | 366 |
| `EVALUATION.md` | Effect evaluation: test cases, metrics, limitations, deployment | 360 |
| `scripts/browser_agent.py` | LLM-driven Playwright ReAct agent (core automation) | 903 |
| `scripts/feishu_integration.py` | Feishu sender/receiver with card messages | 465 |
| `scripts/tools.py` | Atomic tool definitions for LLM function calling | 322 |
| `scripts/main.py` | Entry point: CLI mode + server mode with concurrency control | 254 |
| `requirements.txt` | Python dependencies | 9 |

---

## Core Design Decisions

### 1. Why Non-Linear Orchestration

The key constraint is **no hardcoded linear workflow**. Instead of:
```
step1() → step2() → step3() → ...
```

We use a **ReAct loop** (Reason + Act) where the LLM:
1. Observes current page state (screenshot + text)
2. Decides which atomic tool to call next
3. Executes the tool
4. Repeats until `task_complete` is signaled

This makes the Skill resilient to UI changes and generalizable to other e-commerce sites.

### 2. Architecture Summary

```
Feishu (task input)
    ↓  [FeishuReceiver + parse_task_with_llm]
TaskSpec (structured task)
    ↓  [BrowserAgent.run()]
ReAct Loop:
  observe → LLM function calling → execute tool → observe → ...
    ↓  [task_complete signal]
TestResult
    ↓  [FeishuSender.send_test_result()]
Feishu (card message output)
```

### 3. Tech Stack

- **Playwright** (async): browser automation, stealth mode, semantic locators
- **OpenAI SDK**: function calling for tool dispatch
- **FastAPI**: Feishu webhook server
- **httpx**: async HTTP for Feishu API calls
- **openclaw**: Skill registration via `@register_skill` decorator

---

## Quick Start

```bash
# Install dependencies
pip install -r requirements.txt
playwright install chromium

# Set environment variables
export OPENAI_API_KEY=sk-...
export FEISHU_WEBHOOK=https://open.feishu.cn/open-apis/bot/v2/hook/xxx
export TAOBAO_USERNAME=your_mobile
export TAOBAO_PASSWORD=your_password  # optional, QR fallback

# Run a single task via CLI
python scripts/main.py --task "去淘宝搜索索尼耳机，筛选好评率≥99%，加入购物车"

# Run as Feishu webhook server
python scripts/main.py --server --port 8080
```

---

## Key Technical Challenges Addressed

1. **Taobao anti-bot**: stealth JS injection, random UA/viewport, human-paced delays
2. **Login**: QR code detection → password fallback → cookie persistence
3. **Semantic element selection**: 5-level fallback (no hardcoded CSS selectors)
4. **Good-rate extraction**: regex + LLM multimodal understanding
5. **Generalization**: parameterized TaskSpec works for JD, Tmall, Pinduoduo variants
