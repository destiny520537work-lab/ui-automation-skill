# UI Automation Testing Skill

> LLM-driven e-commerce testing agent: receive a Feishu message → autonomously search, filter, and add to cart on Taobao → report results back to Feishu.
> No hardcoded workflows. No CSS selectors to maintain. Just describe what to test.

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![Playwright](https://img.shields.io/badge/Playwright-1.40%2B-2EAD33?style=flat-square&logo=playwright&logoColor=white)
![OpenAI](https://img.shields.io/badge/OpenAI-Function%20Calling-412991?style=flat-square&logo=openai&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.110%2B-009688?style=flat-square&logo=fastapi&logoColor=white)
![License](https://img.shields.io/badge/License-MIT-yellow?style=flat-square)
![Framework](https://img.shields.io/badge/Framework-openclaw%20compatible-blueviolet?style=flat-square)

---

## Why Not Traditional RPA?

|  | Traditional Selenium Scripts | This Skill |
|--|--|--|
| UI change | Breaks, requires manual fix | Self-adapts via 5-level semantic fallback |
| New platform | Rewrite from scratch | New `TaskSpec` JSON only |
| Task definition | Code | Natural language via Feishu |

---

## Demo

```
$ python scripts/main.py --task "去淘宝搜索索尼耳机，筛选好评率≥99%，加入购物车"

[10:23:01] Task received | keyword: 索尼耳机 | filter: good_rate≥99% | action: add_to_cart
[10:23:02] BrowserAgent starting... (stealth mode ON, UA rotated)
[10:23:04] → navigate("https://www.taobao.com")
[10:23:06] → type_text(element="搜索框", text="索尼耳机")
[10:23:07] → click(element="搜索按钮")
[10:23:09] Observed: 48 products on page
[10:23:10] → apply_filter(criteria="好评率", value="≥99%")
[10:23:12] LLM: "12 products remain after filter. Selecting first match."
[10:23:13] → click(element="第一个商品")
[10:23:15] → click(element="加入购物车")
[10:23:16] task_complete ✓ | added: 索尼 WH-1000XM5 | steps: 7 | duration: 15.2s

[RESULT] status=success | items_found=12 | items_added=1
[FEISHU]  Card message delivered → 200 OK
```

Full end-to-end flow:

```mermaid
sequenceDiagram
    participant F as Feishu
    participant S as FastAPI Server
    participant L as LLM (GPT-4o)
    participant P as Playwright
    participant T as Taobao

    F->>S: POST /webhook {"task": "搜索索尼耳机..."}
    S->>L: parse_task_with_llm(raw_text)
    L-->>S: TaskSpec {keyword, filter, action}

    loop ReAct Loop (max 30 steps)
        S->>P: screenshot + read_dom()
        P-->>L: page_state
        L-->>P: function_call: navigate/click/type/scroll
        P->>T: execute action
    end

    P-->>S: TestResult {status, product, price}
    S->>F: send_card_message(result)
```

---

## Highlights

- **Zero hardcoded selectors** — 5-level semantic fallback (aria-label → data-spm → text match → LLM visual → coordinate click) survives Taobao's UI updates with no code changes
- **Non-linear ReAct orchestration** — LLM observes live page state and decides each next action; same Skill handles Taobao, JD, Tmall, and Pinduoduo without forking code
- **3-tier login resilience** — QR code → password → cookie persistence; survives session expiry without human intervention
- **Hybrid extraction pipeline** — regex fast-path with GPT-4o vision fallback for reliable good-rate parsing, even from JS-rendered elements
- **One `TaskSpec`, multiple platforms** — adding a new e-commerce site requires zero code changes, only a new JSON task definition

---

## Architecture

Anti-bot and selector fallback layers:

```mermaid
flowchart LR
    A[Incoming Request] --> B{Anti-bot Layer}
    B --> C[Stealth JS Injection]
    B --> D[Random UA + Viewport]
    B --> E[Human-paced Delays]
    B --> F[Cookie Persistence]
    C & D & E & F --> G[Taobao Pages]
    G --> H{Selector\n5-Level Fallback}
    H -->|L1| I[aria-label]
    H -->|L2| J[data-spm attr]
    H -->|L3| K[text match]
    H -->|L4| L[LLM visual]
    H -->|L5| M[coordinate]
```

---

## Quick Start

### Prerequisites

- Python 3.10+
- [Playwright](https://playwright.dev/python/) with Chromium
- OpenAI API key
- Feishu custom bot webhook URL

### Installation

```bash
git clone https://github.com/destiny520537work-lab/ui-automation-skill
cd ui-automation-skill
pip install -r requirements.txt
playwright install chromium
```

### Configuration

```bash
export OPENAI_API_KEY=sk-...
export FEISHU_WEBHOOK=https://open.feishu.cn/open-apis/bot/v2/hook/your-token
export TAOBAO_USERNAME=your_mobile       # optional
export TAOBAO_PASSWORD=your_password     # optional, QR fallback used if unset
```

### Run

```bash
# Single task via CLI
python scripts/main.py --task "去淘宝搜索索尼耳机，筛选好评率≥99%，加入购物车"

# Server mode (listens for Feishu webhook events)
python scripts/main.py --server --port 8080
```

---

## Project Structure

```
ui-automation-skill/
├── DESIGN.md               # System architecture & module breakdown
├── SKILL.md                # openclaw-compatible Skill definition (JSON Schema)
├── EVALUATION.md           # Test cases, metrics, limitations, deployment guide
├── requirements.txt
└── scripts/
    ├── main.py             # Entry point: CLI mode + server mode
    ├── browser_agent.py    # LLM-driven ReAct agent (Playwright)
    ├── feishu_integration.py  # Feishu sender/receiver & task parsing
    └── tools.py            # Atomic tool definitions for function calling
```

---

## License

MIT
