# Skill: ui-automation-tester

## Metadata

- **name**: ui-automation-tester
- **version**: 1.0.0
- **category**: testing
- **author**: Xinyu Zuo
- **tags**: [ui, automation, e-commerce, browser, testing, shopping-cart, feishu]

---

## Description

`ui-automation-tester` is a reusable Agent Skill for end-to-end UI automation on e-commerce websites. Given a natural-language task (e.g., "search for Sony headphones on Taobao, filter by good-review rate ≥ 99%, add to cart"), it autonomously navigates the browser, applies the specified filters, performs cart operations, and reports structured results back via Feishu (Lark). The Skill is site-agnostic and filter-agnostic: the same Skill handles Taobao, JD.com, Tmall, or any other supported storefront with no code changes.

---

## Capabilities

### Can Do
- Navigate to any e-commerce URL and handle login (username/password or skip if already authenticated)
- Execute keyword search on the target site
- Apply one or more filter criteria: good-review rate threshold, price range, brand, seller rating, shipping type, etc.
- Add N items to the shopping cart and verify each addition
- Capture screenshots at every major step for audit/debugging
- Send a structured result message (items found, items added, error summary, screenshot links) to a Feishu webhook
- Retry transiently failing steps (element not found, network timeout) up to a configurable limit
- Handle pagination when the target items are not on the first result page

### Cannot Do
- Complete checkout / payment — the Skill stops at "add to cart" and does not proceed to payment
- Solve image-based CAPTCHA autonomously (will pause and surface an `intervention_required` status)
- Operate on native mobile apps — browser automation only
- Log in via OAuth / third-party SSO (WeChat, Alipay QR scan) without a pre-authenticated session cookie
- Guarantee price or inventory accuracy — data reflects the page state at execution time

---

## Input Schema

```json
{
  "$schema": "http://json-schema.org/draft-07/schema#",
  "title": "UIAutomationTesterInput",
  "type": "object",
  "required": ["site_url", "task_description", "feishu_webhook"],
  "properties": {
    "site_url": {
      "type": "string",
      "format": "uri",
      "description": "Base URL of the e-commerce site, e.g. https://www.taobao.com or https://www.jd.com"
    },
    "task_description": {
      "type": "string",
      "description": "Natural-language description of the full task. Used by the Agent to resolve ambiguity and generate a step plan. Example: 'Search for Sony wireless headphones, filter good-review rate >= 99%, add the first 2 qualifying items to cart.'"
    },
    "search_keyword": {
      "type": "string",
      "description": "Explicit search keyword. If omitted, the Agent extracts it from task_description."
    },
    "login_credentials": {
      "type": "object",
      "description": "Optional. If the site requires login before searching.",
      "properties": {
        "username": { "type": "string" },
        "password": { "type": "string" },
        "session_cookie": {
          "type": "string",
          "description": "Pre-authenticated session cookie string. Use this to skip interactive login."
        }
      }
    },
    "filter_criteria": {
      "type": "object",
      "description": "Structured filter conditions to apply on the search result page.",
      "properties": {
        "good_rate_min": {
          "type": "number",
          "minimum": 0,
          "maximum": 100,
          "description": "Minimum good-review rate (%). E.g. 99 means ≥ 99%."
        },
        "price_min": {
          "type": "number",
          "description": "Minimum price in CNY (or site default currency)."
        },
        "price_max": {
          "type": "number",
          "description": "Maximum price."
        },
        "brand": {
          "type": "string",
          "description": "Brand name filter, e.g. 'Sony', 'Apple'."
        },
        "sort_by": {
          "type": "string",
          "enum": ["default", "sales_desc", "price_asc", "price_desc", "rating_desc"],
          "default": "default",
          "description": "Sort order to apply after search."
        },
        "custom_filters": {
          "type": "array",
          "items": { "type": "string" },
          "description": "Additional filter labels to click verbatim, e.g. ['天猫', '包邮']."
        }
      }
    },
    "max_items_to_add": {
      "type": "integer",
      "minimum": 1,
      "default": 1,
      "description": "Maximum number of items to add to cart. Stops after reaching this count."
    },
    "feishu_webhook": {
      "type": "string",
      "format": "uri",
      "description": "Feishu (Lark) incoming webhook URL for result delivery."
    },
    "screenshot_dir": {
      "type": "string",
      "description": "Optional. Local or remote path to save screenshots. Defaults to a temp directory."
    },
    "timeout_seconds": {
      "type": "integer",
      "default": 120,
      "description": "Maximum wall-clock time for the entire Skill execution."
    },
    "retry_limit": {
      "type": "integer",
      "default": 3,
      "description": "Number of retries for any single transient-failure step."
    }
  }
}
```

---

## Output Schema

```json
{
  "$schema": "http://json-schema.org/draft-07/schema#",
  "title": "UIAutomationTesterOutput",
  "type": "object",
  "required": ["status", "items_found", "items_added"],
  "properties": {
    "status": {
      "type": "string",
      "enum": ["success", "partial", "failure", "intervention_required"],
      "description": "'success': all items added as requested. 'partial': some items added but not all. 'failure': no items added due to error. 'intervention_required': CAPTCHA or manual login needed."
    },
    "items_found": {
      "type": "integer",
      "description": "Number of items on the result page that matched all filter criteria."
    },
    "items_added": {
      "type": "integer",
      "description": "Number of items actually added to the cart in this run."
    },
    "details": {
      "type": "array",
      "description": "Per-item result list.",
      "items": {
        "type": "object",
        "properties": {
          "item_title": { "type": "string" },
          "item_url":   { "type": "string", "format": "uri" },
          "price":      { "type": "number" },
          "good_rate":  { "type": "number" },
          "cart_status": {
            "type": "string",
            "enum": ["added", "skipped", "failed"],
            "description": "'added': successfully in cart. 'skipped': did not meet filter. 'failed': click succeeded but cart confirmation not detected."
          }
        }
      }
    },
    "screenshots": {
      "type": "array",
      "items": { "type": "string" },
      "description": "Ordered list of screenshot file paths captured during execution."
    },
    "feishu_delivered": {
      "type": "boolean",
      "description": "Whether the result message was successfully sent to the Feishu webhook."
    },
    "error_message": {
      "type": "string",
      "description": "Human-readable error description. Populated only when status is 'failure' or 'intervention_required'."
    },
    "execution_time_seconds": {
      "type": "number",
      "description": "Total wall-clock time consumed by this Skill run."
    }
  }
}
```

---

## Tools Required

| Tool | Purpose |
|---|---|
| `browser_navigate` | Open URLs, handle redirects and page-load waits |
| `browser_click` | Click buttons, links, filter chips, and cart icons |
| `browser_input` | Type into search boxes and login credential fields |
| `browser_read_dom` | Extract text content, attributes, and product metadata from the live DOM |
| `browser_screenshot` | Capture full-page or viewport screenshots at key checkpoints |
| `browser_wait_for_element` | Poll until a selector is visible (handles lazy-load and dynamic SPAs) |
| `browser_scroll` | Scroll to reveal lazy-loaded product cards or filter panels |
| `browser_get_cookies` / `browser_set_cookies` | Read/inject session cookies for pre-authenticated login |
| `feishu_send_message` | POST the structured result card to the Feishu webhook |

> All browser tools operate on a shared headless browser session managed by the openclaw runtime. No additional browser installation is required by the caller.

---

## Execution Strategy

The Skill follows a **dynamic, non-linear execution model** rather than a fixed script. The Agent re-evaluates the current page state after each tool call and decides the next action accordingly.

### Phase Overview

```
[Receive Task]
      │
      ▼
[1. Parse & Plan]          ← Decompose task_description into a step graph
      │
      ▼
[2. Login / Session]       ← Skip if session_cookie provided or site is public
      │
      ▼
[3. Search]                ← Navigate to site_url, locate search bar, submit keyword
      │
      ▼
[4. Apply Filters]         ← Loop over filter_criteria, apply each one;
      │                       re-read DOM after each filter to confirm effect
      ▼
[5. Scan Results]          ← Paginate as needed; extract item list;
      │                       score each item against filter_criteria
      ▼
[6. Add to Cart]           ← For each qualifying item up to max_items_to_add:
      │                       click Add-to-Cart, wait for confirmation modal/badge
      ▼
[7. Report]                ← Build Output, send to feishu_webhook, return Output
```

### Non-Linear Behaviors

- **Adaptive filter detection**: The Agent reads the filter panel DOM first to locate the correct element for each criterion rather than hard-coding CSS selectors. This makes it resilient to site redesigns.
- **Pagination loop**: If `items_found` after filtering is less than `max_items_to_add`, the Agent navigates to page 2, 3, … until enough qualifying items are collected or no more pages exist.
- **Retry with backoff**: Any step that raises `ElementNotFound` or `Timeout` is retried up to `retry_limit` times with 2-second exponential backoff before the step is marked failed.
- **CAPTCHA escape hatch**: If a CAPTCHA is detected (image challenge, slider, SMS OTP), the Agent immediately sets `status = intervention_required`, captures a screenshot, delivers the partial result to Feishu, and halts — it does not guess or loop endlessly.
- **Cart confirmation verification**: After clicking "Add to Cart," the Agent reads the cart badge count or confirmation toast. If the count did not increase, the item is marked `cart_status: failed` rather than silently assumed added.

---

## Usage Examples

### Example 1 — Original task (Taobao, Sony headphones, good-rate ≥ 99%)

```json
{
  "site_url": "https://www.taobao.com",
  "task_description": "Search for Sony wireless headphones on Taobao. Filter by good-review rate >= 99%. Add the first qualifying item to cart. Report results to Feishu.",
  "search_keyword": "索尼耳机",
  "login_credentials": {
    "session_cookie": "<your_taobao_session_cookie>"
  },
  "filter_criteria": {
    "good_rate_min": 99,
    "sort_by": "sales_desc"
  },
  "max_items_to_add": 1,
  "feishu_webhook": "https://open.feishu.cn/open-apis/bot/v2/hook/xxxx"
}
```

**Expected output (abbreviated)**:
```json
{
  "status": "success",
  "items_found": 14,
  "items_added": 1,
  "details": [
    {
      "item_title": "索尼WH-1000XM5头戴式无线降噪耳机",
      "price": 2399.00,
      "good_rate": 99.2,
      "cart_status": "added"
    }
  ],
  "feishu_delivered": true
}
```

---

### Example 2 — JD.com, AirPods, good-rate ≥ 98%, price cap 2000 CNY

```json
{
  "site_url": "https://www.jd.com",
  "task_description": "Go to JD.com, search for AirPods, filter good-review rate >= 98% and price <= 2000 CNY, add the top 2 items to cart.",
  "search_keyword": "AirPods",
  "filter_criteria": {
    "good_rate_min": 98,
    "price_max": 2000,
    "sort_by": "sales_desc"
  },
  "max_items_to_add": 2,
  "feishu_webhook": "https://open.feishu.cn/open-apis/bot/v2/hook/yyyy"
}
```

---

### Example 3 — Tmall, custom brand filter + shipping type

```json
{
  "site_url": "https://www.tmall.com",
  "task_description": "Search for Bose noise-cancelling headphones on Tmall. Filter brand = Bose, free shipping only. Add 1 item to cart.",
  "search_keyword": "Bose降噪耳机",
  "filter_criteria": {
    "brand": "Bose",
    "custom_filters": ["包邮"],
    "sort_by": "rating_desc"
  },
  "max_items_to_add": 1,
  "feishu_webhook": "https://open.feishu.cn/open-apis/bot/v2/hook/zzzz"
}
```

---

## Constraints & Limitations

1. **Authentication scope**: The Skill supports username/password login and session cookies only. QR-code or biometric login requires a pre-authenticated cookie.
2. **Good-review rate availability**: Not all sites expose a numeric good-review rate on the search result page. When unavailable, the Skill reads it from the product detail page (one extra navigation per item), which increases execution time.
3. **Dynamic selectors**: Sites frequently update their frontend. If the Skill cannot locate a filter element after `retry_limit` attempts, it marks that filter step as `failed` and continues with remaining criteria rather than aborting the entire run.
4. **Rate limiting**: Rapid automated requests may trigger the site's bot-detection. Use `timeout_seconds` generously (≥ 60 s) and avoid running concurrent instances against the same site from the same IP.
5. **No payment**: The Skill deliberately stops at cart addition. It does not read, transmit, or act on payment information.
6. **Screenshot storage**: Screenshots are saved to `screenshot_dir`. The caller is responsible for managing storage quotas and access permissions.
7. **Feishu message size**: The payload sent to Feishu is capped at 4 KB. If `details` is very large, only the first 20 items and a summary are included; full results remain in the Skill output object.

---

## Error Handling

| Error Condition | Behavior | Output `status` |
|---|---|---|
| Login failed (wrong credentials) | Halt immediately, report error | `failure` |
| CAPTCHA detected | Capture screenshot, halt, surface to caller | `intervention_required` |
| Search bar not found | Retry × `retry_limit`, then halt | `failure` |
| No results after filtering | Report `items_found: 0`, skip cart step | `partial` |
| Add-to-cart click succeeds but confirmation absent | Mark item `cart_status: failed`, continue | `partial` (if ≥1 added) or `failure` |
| Feishu webhook unreachable | Log error, set `feishu_delivered: false`, still return output | `success` / `partial` (unaffected) |
| Overall `timeout_seconds` exceeded | Flush current results, send partial report to Feishu, halt | `partial` |
| Unhandled exception | Capture screenshot, set full error message, attempt Feishu delivery | `failure` |

All errors include a human-readable `error_message` in the output and an accompanying screenshot when the browser session is still active at the time of failure.
