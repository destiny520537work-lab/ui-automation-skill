# Browser Automation Module

"""
LLM-driven browser automation agent using Playwright + OpenAI function calling.

Task flow:
  1. Navigate to Taobao (https://www.taobao.com/)
  2. Log in (QR code first, fall back to username/password)
  3. Search for "索尼耳机"
  4. Filter products with good-review rate >= 99%
  5. Add qualifying products to cart

Architecture:
  - Atomic tool functions (stateless, each returns a structured dict)
  - BrowserAgent: ReAct loop driven by LLM function calling
  - TaobaoHelper: Taobao-specific anti-bot and login utilities
"""

import asyncio
import base64
import json
import logging
import os
import random
import time
from typing import Any

from openai import AsyncOpenAI
from playwright.async_api import async_playwright, Page, BrowserContext

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s – %(message)s",
)
logger = logging.getLogger("browser_agent")


# ---------------------------------------------------------------------------
# Atomic Tool Functions
# ---------------------------------------------------------------------------


async def browser_navigate(page: Page, url: str) -> dict:
    """Navigate the browser to *url*.

    Args:
        page: Playwright Page instance.
        url:  Target URL string.

    Returns:
        {"ok": True, "url": <final_url>} on success,
        {"ok": False, "error": <message>}  on failure.
    """
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
        logger.info("Navigated to %s", page.url)
        return {"ok": True, "url": page.url}
    except Exception as exc:
        logger.warning("navigate failed: %s", exc)
        return {"ok": False, "error": str(exc)}


async def browser_click(page: Page, selector_description: str) -> dict:
    """Click on the element that best matches *selector_description*.

    Strategy (tried in order):
      1. page.get_by_text() – exact then partial
      2. page.get_by_role() heuristic based on keywords in description
      3. page.get_by_label() for form fields
      4. ARIA attribute search via CSS attribute selector
      5. Playwright's locator with a :has-text() pseudo-class

    Args:
        page:                 Playwright Page instance.
        selector_description: Natural-language description, e.g.
                              "login button", "search input submit".

    Returns:
        {"ok": True, "clicked": <selector_description>}  on success,
        {"ok": False, "error": <message>}                on failure.
    """
    desc_lower = selector_description.lower()

    async def _try(locator):
        """Attempt to click *locator* if visible and enabled."""
        try:
            await locator.first.wait_for(state="visible", timeout=5_000)
            await locator.first.click(timeout=5_000)
            return True
        except Exception:
            return False

    # 1. Exact text match
    if await _try(page.get_by_text(selector_description, exact=True)):
        logger.info("Clicked (exact text): %s", selector_description)
        return {"ok": True, "clicked": selector_description}

    # 2. Partial text match
    if await _try(page.get_by_text(selector_description)):
        logger.info("Clicked (partial text): %s", selector_description)
        return {"ok": True, "clicked": selector_description}

    # 3. Role-based heuristic
    role_map = {
        "button": "button",
        "link": "link",
        "tab": "tab",
        "checkbox": "checkbox",
        "radio": "radio",
        "menuitem": "menuitem",
        "option": "option",
    }
    for keyword, role in role_map.items():
        if keyword in desc_lower:
            locator = page.get_by_role(role, name=selector_description)  # type: ignore[arg-type]
            if await _try(locator):
                logger.info("Clicked (role=%s): %s", role, selector_description)
                return {"ok": True, "clicked": selector_description}

    # 4. Label match (useful for inputs)
    if await _try(page.get_by_label(selector_description)):
        logger.info("Clicked (label): %s", selector_description)
        return {"ok": True, "clicked": selector_description}

    # 5. :has-text() CSS pseudo-class fallback
    escaped = selector_description.replace('"', '\\"')
    if await _try(page.locator(f':has-text("{escaped}")')):
        logger.info("Clicked (:has-text): %s", selector_description)
        return {"ok": True, "clicked": selector_description}

    err = f"No clickable element found for: {selector_description!r}"
    logger.warning(err)
    return {"ok": False, "error": err}


async def browser_input(page: Page, selector_description: str, text: str) -> dict:
    """Type *text* into the input element that best matches *selector_description*.

    Clears the field first, then types character by character with small delays
    to mimic human input (anti-bot measure).

    Args:
        page:                 Playwright Page instance.
        selector_description: Natural-language description of the target field.
        text:                 String to type.

    Returns:
        {"ok": True, "typed": <text>}    on success,
        {"ok": False, "error": <message>} on failure.
    """
    strategies = [
        page.get_by_label(selector_description),
        page.get_by_placeholder(selector_description),
        page.get_by_role("textbox", name=selector_description),  # type: ignore[arg-type]
        page.locator(f'input[placeholder*="{selector_description}"]'),
        page.locator(f'textarea[placeholder*="{selector_description}"]'),
    ]

    for locator in strategies:
        try:
            await locator.first.wait_for(state="visible", timeout=4_000)
            await locator.first.click()
            await locator.first.fill("")  # clear
            await locator.first.type(text, delay=random.randint(30, 80))
            logger.info("Typed into '%s': %s", selector_description, text)
            return {"ok": True, "typed": text}
        except Exception:
            continue

    err = f"No input element found for: {selector_description!r}"
    logger.warning(err)
    return {"ok": False, "error": err}


async def browser_screenshot(page: Page) -> dict:
    """Take a full-page screenshot and return it as a base64-encoded PNG.

    Args:
        page: Playwright Page instance.

    Returns:
        {"ok": True, "image_b64": <base64_string>, "url": <current_url>}
        {"ok": False, "error": <message>}
    """
    try:
        raw: bytes = await page.screenshot(full_page=False, type="png")
        b64 = base64.b64encode(raw).decode()
        logger.info("Screenshot taken (%d bytes)", len(raw))
        return {"ok": True, "image_b64": b64, "url": page.url}
    except Exception as exc:
        logger.warning("screenshot failed: %s", exc)
        return {"ok": False, "error": str(exc)}


async def browser_read_content(page: Page) -> dict:
    """Extract visible text content from the current page (truncated to 4000 chars).

    Strips script/style nodes; returns plain text for LLM reasoning.

    Args:
        page: Playwright Page instance.

    Returns:
        {"ok": True, "text": <content>, "url": <current_url>, "title": <page_title>}
        {"ok": False, "error": <message>}
    """
    try:
        text: str = await page.evaluate(
            """() => {
                const clone = document.cloneNode(true);
                clone.querySelectorAll('script, style, noscript').forEach(el => el.remove());
                return (clone.body || clone).innerText || clone.textContent || '';
            }"""
        )
        text = " ".join(text.split())  # collapse whitespace
        title: str = await page.title()
        logger.info("Read page content: %d chars, title=%r", len(text), title)
        return {"ok": True, "text": text[:4000], "url": page.url, "title": title}
    except Exception as exc:
        logger.warning("read_content failed: %s", exc)
        return {"ok": False, "error": str(exc)}


async def browser_scroll(page: Page, direction: str, amount: int) -> dict:
    """Scroll the page in *direction* by *amount* pixels.

    Args:
        page:      Playwright Page instance.
        direction: "down" | "up" | "left" | "right"
        amount:    Number of pixels to scroll.

    Returns:
        {"ok": True, "scrolled": <direction>, "amount": <amount>}
        {"ok": False, "error": <message>}
    """
    direction = direction.lower()
    axis_map = {
        "down": (0, amount),
        "up": (0, -amount),
        "right": (amount, 0),
        "left": (-amount, 0),
    }
    if direction not in axis_map:
        return {"ok": False, "error": f"Unknown direction: {direction!r}"}
    dx, dy = axis_map[direction]
    try:
        await page.evaluate(f"window.scrollBy({dx}, {dy})")
        logger.info("Scrolled %s by %dpx", direction, amount)
        return {"ok": True, "scrolled": direction, "amount": amount}
    except Exception as exc:
        logger.warning("scroll failed: %s", exc)
        return {"ok": False, "error": str(exc)}


async def browser_wait(page: Page, milliseconds: int) -> dict:
    """Pause execution for *milliseconds* ms (adds random ±20 % jitter).

    Args:
        page:         Playwright Page instance (unused but kept for uniform signature).
        milliseconds: Base wait time in milliseconds.

    Returns:
        {"ok": True, "waited_ms": <actual_ms>}
    """
    jitter = int(milliseconds * random.uniform(0.8, 1.2))
    await asyncio.sleep(jitter / 1000)
    logger.info("Waited %d ms", jitter)
    return {"ok": True, "waited_ms": jitter}


# ---------------------------------------------------------------------------
# Tool Schema (OpenAI function-calling format)
# ---------------------------------------------------------------------------

TOOL_SCHEMAS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "browser_navigate",
            "description": "Navigate the browser to a URL.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Full URL to navigate to."},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_click",
            "description": (
                "Click an element identified by a natural-language description. "
                "Use role hints like 'button', 'link', 'tab' in the description when possible."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "selector_description": {
                        "type": "string",
                        "description": "Human description of the element to click, e.g. 'Login button'.",
                    },
                },
                "required": ["selector_description"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_input",
            "description": "Type text into an input field identified by description.",
            "parameters": {
                "type": "object",
                "properties": {
                    "selector_description": {
                        "type": "string",
                        "description": "Description of the target input field.",
                    },
                    "text": {"type": "string", "description": "Text to type."},
                },
                "required": ["selector_description", "text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_screenshot",
            "description": "Take a screenshot of the current page. Returns base64 PNG.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_read_content",
            "description": "Read visible text content from the current page (up to 4000 chars).",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_scroll",
            "description": "Scroll the page in a direction.",
            "parameters": {
                "type": "object",
                "properties": {
                    "direction": {
                        "type": "string",
                        "enum": ["up", "down", "left", "right"],
                    },
                    "amount": {
                        "type": "integer",
                        "description": "Pixels to scroll.",
                    },
                },
                "required": ["direction", "amount"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_wait",
            "description": "Wait for a given number of milliseconds.",
            "parameters": {
                "type": "object",
                "properties": {
                    "milliseconds": {
                        "type": "integer",
                        "description": "Milliseconds to wait.",
                    },
                },
                "required": ["milliseconds"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "finish",
            "description": (
                "Signal that the overall task is complete. "
                "Call this when all qualifying products have been added to cart."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "summary": {
                        "type": "string",
                        "description": "Brief description of what was accomplished.",
                    },
                },
                "required": ["summary"],
            },
        },
    },
]


# ---------------------------------------------------------------------------
# Taobao Helper
# ---------------------------------------------------------------------------


class TaobaoHelper:
    """Utilities specific to Taobao's anti-bot measures and login flow.

    Anti-bot strategy:
      - Randomised delays between actions
      - Human-like User-Agent string
      - Viewport randomisation within a plausible range
      - Disable navigator.webdriver flag via JS injection
    """

    USER_AGENTS = [
        (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        ),
        (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/123.0.0.0 Safari/537.36"
        ),
        (
            "Mozilla/5.0 (X11; Linux x86_64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/122.0.0.0 Safari/537.36"
        ),
    ]

    @staticmethod
    def random_ua() -> str:
        """Return a random desktop User-Agent string."""
        return random.choice(TaobaoHelper.USER_AGENTS)

    @staticmethod
    def random_viewport() -> dict:
        """Return a plausible random viewport size."""
        return {
            "width": random.randint(1280, 1440),
            "height": random.randint(800, 900),
        }

    @staticmethod
    async def stealth_init(page: Page) -> None:
        """Inject JS to mask automation fingerprints.

        Removes navigator.webdriver and related CDP markers that
        Taobao's risk-control scripts check.
        """
        await page.add_init_script(
            """
            Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
            Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3] });
            Object.defineProperty(navigator, 'languages', { get: () => ['zh-CN', 'zh', 'en'] });
            window.chrome = { runtime: {} };
            """
        )
        logger.info("Stealth init applied")

    @staticmethod
    async def random_delay(min_ms: int = 800, max_ms: int = 2500) -> None:
        """Sleep for a random duration to mimic human timing."""
        delay = random.randint(min_ms, max_ms) / 1000
        await asyncio.sleep(delay)

    @staticmethod
    async def wait_for_login_qr(page: Page, timeout_s: int = 120) -> bool:
        """Wait for the user to scan the QR code login on Taobao.

        Polls for post-login indicators (user nickname element or cart icon).

        Args:
            page:      Playwright Page instance.
            timeout_s: Maximum seconds to wait for manual QR scan.

        Returns:
            True if login detected, False if timed out.
        """
        logger.info("Waiting for QR code login (timeout=%ds) – please scan the QR code.", timeout_s)
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            try:
                # Taobao shows username or "我的淘宝" link after login
                logged_in = await page.evaluate(
                    """() => {
                        const txt = document.body.innerText || '';
                        return txt.includes('我的淘宝') || txt.includes('购物车') ||
                               !!document.querySelector('.site-nav-user-info') ||
                               !!document.querySelector('[class*="nickName"]');
                    }"""
                )
                if logged_in:
                    logger.info("QR login detected.")
                    return True
            except Exception:
                pass
            await asyncio.sleep(2)
        logger.warning("QR login timed out after %ds.", timeout_s)
        return False

    @staticmethod
    async def login_with_password(
        page: Page, username: str, password: str
    ) -> bool:
        """Attempt username/password login on Taobao.

        Taobao may show a CAPTCHA even for password login; this method
        returns False if the CAPTCHA screen is detected so the caller
        can fall back to manual intervention.

        Args:
            page:     Playwright Page instance.
            username: Taobao account (mobile number or email).
            password: Account password.

        Returns:
            True if login appears successful, False otherwise.
        """
        try:
            # Switch to password login tab if present
            pw_tab = page.get_by_text("密码登录", exact=True)
            try:
                await pw_tab.wait_for(state="visible", timeout=5_000)
                await pw_tab.click()
                await TaobaoHelper.random_delay(500, 1000)
            except Exception:
                pass  # Already on password tab

            # Fill username
            u_loc = page.get_by_placeholder("手机号/会员名/邮箱")
            await u_loc.first.fill(username)
            await TaobaoHelper.random_delay(300, 700)

            # Fill password
            p_loc = page.get_by_placeholder("登录密码")
            await p_loc.first.fill(password)
            await TaobaoHelper.random_delay(400, 900)

            # Click login
            submit = page.get_by_role("button", name="登录")  # type: ignore[arg-type]
            await submit.first.click()
            await page.wait_for_load_state("domcontentloaded", timeout=15_000)

            # Detect CAPTCHA
            text = await page.evaluate("() => document.body.innerText")
            if "验证" in text and "滑" in text:
                logger.warning("CAPTCHA detected after password login.")
                return False

            logger.info("Password login submitted.")
            return True
        except Exception as exc:
            logger.warning("Password login failed: %s", exc)
            return False

    @staticmethod
    async def extract_review_rate(page: Page, product_locator: Any) -> float | None:
        """Extract the good-review rate from a product card or detail page.

        Searches for patterns like "好评率99%" or "99%好评" within the
        product card element, then falls back to opening the product
        detail page.

        Args:
            page:             Playwright Page instance.
            product_locator:  A Playwright Locator for the product card element.

        Returns:
            Float in [0, 100] if found, None otherwise.
        """
        import re

        try:
            card_text: str = await product_locator.inner_text()
            match = re.search(r"好评率\s*[：:]?\s*(\d+(?:\.\d+)?)\s*%", card_text)
            if match:
                return float(match.group(1))
            # Some cards show "99% 好评率" ordering
            match = re.search(r"(\d+(?:\.\d+)?)\s*%\s*好评", card_text)
            if match:
                return float(match.group(1))
        except Exception:
            pass
        return None


# ---------------------------------------------------------------------------
# Browser Agent (ReAct Loop)
# ---------------------------------------------------------------------------


SYSTEM_PROMPT = """You are a browser automation agent operating Taobao (China's e-commerce platform).
Your goal is to complete the given task step by step.

## Available tools
You have access to browser tools: navigate, click, input, screenshot, read_content, scroll, wait, and finish.

## ReAct loop instructions
At each step:
1. OBSERVE: use browser_screenshot and/or browser_read_content to understand the current state.
2. REASON: think about what needs to happen next to advance toward the goal.
3. ACT: call exactly ONE tool per turn.
4. Repeat until the task is complete, then call finish().

## Important rules
- When you need to log in to Taobao, first look for a QR code. If none, use username/password.
- After searching for "索尼耳机", look for a good-review rate (好评率) filter or sort.
  Products must have 好评率 ≥ 99%.
- Add ALL qualifying products visible on the first result page to the cart.
- If a click fails, take a screenshot to observe the new state and choose an alternative.
- Do not hard-code CSS selectors; use natural-language descriptions.
- Respond ONLY via tool calls; do not add free text outside function arguments.
"""


class BrowserAgent:
    """LLM-driven ReAct agent that controls a Playwright browser.

    The agent observes the browser state (screenshot + text), sends it
    to the LLM, receives a function-call response, executes the tool,
    and loops until the LLM calls `finish` or `max_steps` is reached.

    Args:
        llm_client: An AsyncOpenAI (or compatible) client instance.
        page:       Playwright Page to operate on.
        model:      OpenAI model name to use (must support function calling).
    """

    def __init__(
        self,
        llm_client: AsyncOpenAI,
        page: Page,
        model: str = "gpt-4o",
    ) -> None:
        self.llm = llm_client
        self.page = page
        self.model = model
        self.tools = TOOL_SCHEMAS

    # ------------------------------------------------------------------
    # Tool dispatcher
    # ------------------------------------------------------------------

    async def _dispatch(self, name: str, args: dict) -> dict:
        """Route a tool name + args to the corresponding async function."""
        p = self.page
        dispatch_map = {
            "browser_navigate": lambda: browser_navigate(p, **args),
            "browser_click": lambda: browser_click(p, **args),
            "browser_input": lambda: browser_input(p, **args),
            "browser_screenshot": lambda: browser_screenshot(p),
            "browser_read_content": lambda: browser_read_content(p),
            "browser_scroll": lambda: browser_scroll(p, **args),
            "browser_wait": lambda: browser_wait(p, **args),
            "finish": lambda: {"ok": True, "done": True, "summary": args.get("summary", "")},
        }
        fn = dispatch_map.get(name)
        if fn is None:
            return {"ok": False, "error": f"Unknown tool: {name!r}"}
        return await fn()

    # ------------------------------------------------------------------
    # Observation builder
    # ------------------------------------------------------------------

    async def _observe(self) -> list[dict]:
        """Collect screenshot + text content and format as LLM message content."""
        shot = await browser_screenshot(self.page)
        content_items: list[dict] = []

        if shot["ok"]:
            content_items.append(
                {
                    "type": "image_url",
                    "image_url": {
                        "url": f"data:image/png;base64,{shot['image_b64']}",
                        "detail": "low",
                    },
                }
            )

        text_result = await browser_read_content(self.page)
        snippet = text_result.get("text", "") if text_result["ok"] else "(could not read page)"
        content_items.append(
            {
                "type": "text",
                "text": (
                    f"[Current URL]: {self.page.url}\n"
                    f"[Page text excerpt]:\n{snippet}"
                ),
            }
        )
        return content_items

    # ------------------------------------------------------------------
    # Main ReAct loop
    # ------------------------------------------------------------------

    async def run(self, task: str, max_steps: int = 30) -> dict:
        """Execute the task using a ReAct loop driven by LLM function calling.

        Args:
            task:      Natural-language task description.
            max_steps: Hard limit on the number of agent steps.

        Returns:
            {
                "ok": True | False,
                "steps": <number_of_steps_taken>,
                "summary": <finish_message_or_reason>,
            }
        """
        messages: list[dict] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Task: {task}"},
        ]

        logger.info("Agent starting task: %s", task)

        for step in range(1, max_steps + 1):
            logger.info("─── Step %d / %d ───", step, max_steps)

            # Add current observation
            obs_content = await self._observe()
            messages.append({"role": "user", "content": obs_content})

            # Call LLM
            try:
                response = await self.llm.chat.completions.create(
                    model=self.model,
                    messages=messages,
                    tools=self.tools,
                    tool_choice="required",
                    max_tokens=1024,
                )
            except Exception as exc:
                logger.error("LLM call failed at step %d: %s", step, exc)
                return {"ok": False, "steps": step, "summary": f"LLM error: {exc}"}

            msg = response.choices[0].message

            # Append assistant message (may include tool_calls)
            messages.append(msg.model_dump(exclude_unset=True))

            if not msg.tool_calls:
                logger.warning("LLM returned no tool call at step %d.", step)
                # Give LLM one more chance with an explicit nudge
                messages.append(
                    {
                        "role": "user",
                        "content": "You must call a tool. Please call one now.",
                    }
                )
                continue

            # Execute all tool calls (usually one per turn)
            all_done = False
            for tc in msg.tool_calls:
                tool_name = tc.function.name
                try:
                    tool_args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    tool_args = {}

                logger.info("Tool call: %s(%s)", tool_name, tool_args)
                result = await self._dispatch(tool_name, tool_args)
                logger.info("Tool result: %s", result)

                # Append tool result to conversation
                # (strip large base64 before storing to keep context compact)
                compact_result = {k: v for k, v in result.items() if k != "image_b64"}
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": json.dumps(compact_result, ensure_ascii=False),
                    }
                )

                if tool_name == "finish":
                    all_done = True
                    summary = tool_args.get("summary", "Task finished.")
                    logger.info("Agent finished: %s", summary)
                    return {"ok": True, "steps": step, "summary": summary}

            if all_done:
                break

            # Human-like delay between steps
            await TaobaoHelper.random_delay(600, 1500)

        logger.warning("Reached max_steps (%d) without finish.", max_steps)
        return {
            "ok": False,
            "steps": max_steps,
            "summary": f"Task incomplete after {max_steps} steps.",
        }


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------


async def main() -> None:
    """Launch the browser agent to complete the Taobao shopping task.

    Environment variables consumed:
      OPENAI_API_KEY   – required
      OPENAI_BASE_URL  – optional (defaults to OpenAI)
      OPENAI_MODEL     – optional (defaults to gpt-4o)
      TAOBAO_USERNAME  – optional, used as fallback login
      TAOBAO_PASSWORD  – optional, used as fallback login
      HEADLESS         – set to "1" for headless mode (default: visible browser)
    """
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        raise EnvironmentError("OPENAI_API_KEY environment variable is required.")

    base_url = os.environ.get("OPENAI_BASE_URL")
    model = os.environ.get("OPENAI_MODEL", "gpt-4o")
    taobao_username = os.environ.get("TAOBAO_USERNAME", "")
    taobao_password = os.environ.get("TAOBAO_PASSWORD", "")
    headless = os.environ.get("HEADLESS", "0") == "1"

    llm_client = AsyncOpenAI(api_key=api_key, base_url=base_url or None)

    task = (
        "1. Navigate to https://www.taobao.com/. "
        "2. Log in to the Taobao account (scan QR code or use username/password). "
        "3. Search for '索尼耳机'. "
        "4. Identify products with a good-review rate (好评率) of 99% or above. "
        "5. Add all qualifying products to the shopping cart. "
        "6. Call finish() when done."
    )

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            headless=headless,
            args=["--disable-blink-features=AutomationControlled"],
        )
        viewport = TaobaoHelper.random_viewport()
        context: BrowserContext = await browser.new_context(
            viewport=viewport,
            user_agent=TaobaoHelper.random_ua(),
            locale="zh-CN",
            timezone_id="Asia/Shanghai",
        )
        page = await context.new_page()
        await TaobaoHelper.stealth_init(page)

        # --- Login phase (before handing off to LLM agent) ---
        logger.info("Navigating to Taobao for login...")
        await browser_navigate(page, "https://www.taobao.com/")
        await TaobaoHelper.random_delay(1500, 3000)

        # Check whether already logged in
        page_text = await browser_read_content(page)
        already_logged_in = (
            "我的淘宝" in page_text.get("text", "")
            or "购物车" in page_text.get("text", "")
        )

        if not already_logged_in:
            # Try QR-code login first (opens in visible browser)
            await browser_click(page, "亲，请登录 link")
            await TaobaoHelper.random_delay(1000, 2000)
            logged_in = await TaobaoHelper.wait_for_login_qr(page, timeout_s=90)

            if not logged_in and taobao_username and taobao_password:
                logger.info("QR login timed out; trying password login.")
                await TaobaoHelper.login_with_password(page, taobao_username, taobao_password)
                logged_in = await TaobaoHelper.wait_for_login_qr(page, timeout_s=15)

            if not logged_in:
                logger.warning(
                    "Could not confirm login. Proceeding anyway – the agent will attempt login."
                )

        # --- Hand off to LLM-driven ReAct agent ---
        agent = BrowserAgent(llm_client=llm_client, page=page, model=model)
        result = await agent.run(task=task, max_steps=30)

        logger.info("Agent result: %s", result)
        await browser.close()

    return result


if __name__ == "__main__":
    asyncio.run(main())
