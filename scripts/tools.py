"""
Atomic Tool Definitions for LLM Function Calling

Each tool has:
  - A JSON schema entry (BROWSER_TOOLS) that is sent to the LLM.
  - An async implementation function called by execute_tool().
"""

from __future__ import annotations

import json
from typing import Any

from loguru import logger
from playwright.async_api import Page


# ---------------------------------------------------------------------------
# Tool schemas  (OpenAI function-calling format)
# ---------------------------------------------------------------------------

BROWSER_TOOLS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "browser_navigate",
            "description": "Navigate the browser to a URL and wait until the page is loaded.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "Fully-qualified URL to navigate to (e.g. https://www.taobao.com).",
                    }
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_type_text",
            "description": "Find an input field by semantic description and type text into it.",
            "parameters": {
                "type": "object",
                "properties": {
                    "field_description": {
                        "type": "string",
                        "description": "Natural-language description of the input field, e.g. '搜索框', '用户名输入框'.",
                    },
                    "text": {
                        "type": "string",
                        "description": "Text to type into the field.",
                    },
                    "press_enter": {
                        "type": "boolean",
                        "description": "Whether to press Enter after typing. Default false.",
                    },
                },
                "required": ["field_description", "text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_find_and_click",
            "description": (
                "Find a UI element by semantic description and click it. "
                "Use natural language to describe what to click, "
                "e.g. '搜索按钮', '第一个商品的加入购物车按钮'."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "element_description": {
                        "type": "string",
                        "description": "Natural-language description of the element to click.",
                    },
                    "index": {
                        "type": "integer",
                        "description": "0-based index when multiple matching elements exist. Default 0.",
                    },
                },
                "required": ["element_description"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_scroll",
            "description": "Scroll the page up or down by a number of pixels.",
            "parameters": {
                "type": "object",
                "properties": {
                    "direction": {
                        "type": "string",
                        "enum": ["down", "up"],
                        "description": "Scroll direction.",
                    },
                    "pixels": {
                        "type": "integer",
                        "description": "Number of pixels to scroll. Default 600.",
                    },
                },
                "required": ["direction"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_extract_data",
            "description": (
                "Extract structured data from the current page. "
                "Examples: product list with prices and ratings, search result titles, table contents."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "data_description": {
                        "type": "string",
                        "description": "What data to extract, e.g. '商品列表，包含名称、价格、评分'.",
                    },
                    "max_items": {
                        "type": "integer",
                        "description": "Maximum number of items to return. Default 10.",
                    },
                },
                "required": ["data_description"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "browser_screenshot",
            "description": "Take a screenshot of the current page for visual inspection.",
            "parameters": {
                "type": "object",
                "properties": {
                    "save_path": {
                        "type": "string",
                        "description": "Optional file path to save the PNG. If omitted, returns base64.",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "task_complete",
            "description": "Signal that the assigned task is fully complete. Always call this as the final step.",
            "parameters": {
                "type": "object",
                "properties": {
                    "summary": {
                        "type": "string",
                        "description": "Plain-text summary of what was accomplished.",
                    },
                    "items_added": {
                        "type": "integer",
                        "description": "Number of items added to cart (0 if not applicable).",
                    },
                    "success": {
                        "type": "boolean",
                        "description": "True if the task was completed successfully.",
                    },
                },
                "required": ["summary", "success"],
            },
        },
    },
]


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------


async def _navigate(page: Page, url: str) -> dict:
    """Navigate to a URL and return the final URL after redirects."""
    await page.goto(url, wait_until="domcontentloaded", timeout=30_000)
    logger.debug(f"Navigated to {page.url}")
    return {"ok": True, "current_url": page.url}


async def _type_text(
    page: Page, field_description: str, text: str, press_enter: bool = False
) -> dict:
    """Find an input by aria/placeholder/label and type into it."""
    # Try common locator strategies in order of specificity.
    locator = (
        page.get_by_placeholder(field_description, exact=False)
        .or_(page.get_by_label(field_description, exact=False))
        .or_(page.locator(f'input[aria-label*="{field_description}"]'))
        .first
    )
    await locator.fill(text, timeout=10_000)
    if press_enter:
        await locator.press("Enter")
    logger.debug(f"Typed '{text}' into '{field_description}'")
    return {"ok": True, "typed": text}


async def _find_and_click(
    page: Page, element_description: str, index: int = 0
) -> dict:
    """Click an element identified by semantic description."""
    # Attempt role-based lookup first; fall back to text content.
    candidates = [
        page.get_by_role("button", name=element_description, exact=False),
        page.get_by_role("link", name=element_description, exact=False),
        page.get_by_text(element_description, exact=False),
    ]
    for locator in candidates:
        try:
            nth = locator.nth(index)
            if await nth.count() > 0:
                await nth.click(timeout=8_000)
                logger.debug(f"Clicked '{element_description}' (index={index})")
                return {"ok": True, "clicked": element_description}
        except Exception:
            continue
    raise RuntimeError(f"Could not find element: '{element_description}'")


async def _scroll(page: Page, direction: str, pixels: int = 600) -> dict:
    """Scroll the page by a fixed pixel amount."""
    dy = pixels if direction == "down" else -pixels
    await page.evaluate(f"window.scrollBy(0, {dy})")
    return {"ok": True, "scrolled": dy}


async def _extract_data(
    page: Page, data_description: str, max_items: int = 10
) -> dict:
    """Extract structured text data from the page via a JS snippet."""
    # Grab visible text from list-like structures; LLM will re-parse the raw text.
    raw = await page.evaluate(
        """(maxItems) => {
            const items = [];
            const candidates = document.querySelectorAll(
                'li, [class*="item"], [class*="product"], [class*="goods"], tr'
            );
            for (const el of candidates) {
                if (items.length >= maxItems) break;
                const text = el.innerText.trim().replace(/\\s+/g, ' ');
                if (text.length > 10) items.push(text);
            }
            return items;
        }""",
        max_items,
    )
    logger.debug(f"Extracted {len(raw)} items for '{data_description}'")
    return {"ok": True, "description": data_description, "items": raw}


async def _screenshot(page: Page, save_path: str | None = None) -> dict:
    """Capture a screenshot; save to disk or return base64."""
    import base64

    png_bytes: bytes = await page.screenshot(full_page=False)
    if save_path:
        with open(save_path, "wb") as f:
            f.write(png_bytes)
        return {"ok": True, "saved_to": save_path}
    return {"ok": True, "base64_png": base64.b64encode(png_bytes).decode()}


async def _task_complete(
    summary: str, success: bool, items_added: int = 0
) -> dict:
    """Simply return the completion payload; caller handles it."""
    return {
        "ok": True,
        "summary": summary,
        "success": success,
        "items_added": items_added,
    }


# ---------------------------------------------------------------------------
# Dispatcher
# ---------------------------------------------------------------------------

_TOOL_MAP = {
    "browser_navigate": lambda args, page: _navigate(page, **args),
    "browser_type_text": lambda args, page: _type_text(page, **args),
    "browser_find_and_click": lambda args, page: _find_and_click(page, **args),
    "browser_scroll": lambda args, page: _scroll(page, **args),
    "browser_extract_data": lambda args, page: _extract_data(page, **args),
    "browser_screenshot": lambda args, page: _screenshot(page, **args),
    "task_complete": lambda args, _page: _task_complete(**args),
}


async def execute_tool(tool_name: str, tool_args: dict[str, Any], page: Page) -> dict:
    """
    Route a tool call from the LLM to the matching implementation.

    Args:
        tool_name: Name matching one of the BROWSER_TOOLS entries.
        tool_args: Parsed JSON arguments from the LLM.
        page:      Active Playwright Page object (ignored for task_complete).

    Returns:
        A dict with at least {"ok": bool, ...result fields}.

    Raises:
        ValueError: If tool_name is not registered.
    """
    handler = _TOOL_MAP.get(tool_name)
    if handler is None:
        raise ValueError(f"Unknown tool: '{tool_name}'")
    logger.info(f"Executing tool '{tool_name}' args={json.dumps(tool_args, ensure_ascii=False)}")
    return await handler(tool_args, page)
