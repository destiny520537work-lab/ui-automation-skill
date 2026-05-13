# Feishu Integration Module
"""
Feishu (Lark) integration for the UI automation testing skill.

Responsibilities:
  - FeishuSender  : push test results to a Feishu group via custom-bot Webhook
  - FeishuReceiver: receive task instructions from Feishu via FastAPI Webhook
  - parse_task_with_llm: extract structured TaskSpec from natural-language messages
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Optional

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class TestResult:
    """Outcome produced by the UI automation runner."""
    success: bool
    task_description: str          # original natural-language instruction
    search_keyword: str
    items_found: int               # total products that matched the filter
    items_added: int               # how many were added to cart
    products: list[dict]           # [{"name": ..., "price": ..., "good_rate": ..., "url": ...}]
    screenshot_url: Optional[str]  # public URL of the result screenshot, or None
    elapsed_seconds: float
    error_message: Optional[str] = None


@dataclass
class TaskSpec:
    """Structured representation of a test task extracted from a Feishu message."""
    site_url: str                  # e.g. "taobao.com"
    task_description: str          # original raw text from user
    search_keyword: str            # e.g. "索尼耳机"
    filter_criteria: dict          # e.g. {"good_rate_min": 99, "price_max": None}
    feishu_webhook: str            # Webhook URL to reply back to
    task_id: str = field(default_factory=lambda: str(uuid.uuid4()))


# ---------------------------------------------------------------------------
# FeishuSender
# ---------------------------------------------------------------------------

class FeishuSender:
    """
    Sends messages to a Feishu group via the custom-bot Webhook API.

    Usage:
        sender = FeishuSender("https://open.feishu.cn/open-apis/bot/v2/hook/<id>")
        await sender.send_text("hello world")
        await sender.send_test_result(result)
    """

    def __init__(self, webhook_url: str) -> None:
        self.webhook_url = webhook_url

    # ------------------------------------------------------------------
    # Public methods
    # ------------------------------------------------------------------

    async def send_text(self, text: str) -> bool:
        """Send a plain-text message to the Feishu group."""
        payload = {
            "msg_type": "text",
            "content": {"text": text},
        }
        return await self._post(payload)

    async def send_card(self, title: str, content: dict) -> bool:
        """
        Send an interactive card message.

        Args:
            title  : Card header text.
            content: A dict that follows the Feishu card element schema.
                     Caller is responsible for constructing well-formed elements.
        """
        payload = {
            "msg_type": "interactive",
            "card": {
                "header": {
                    "title": {"tag": "plain_text", "content": title},
                    "template": "blue",
                },
                **content,
            },
        }
        return await self._post(payload)

    async def send_test_result(self, result: TestResult) -> bool:
        """
        Send a formatted card message summarising the test result.

        Card layout:
          - Header : ✅/❌ + status line
          - Section: task description
          - Section: statistics (items found / added)
          - Section: product list (name, price, good_rate, link)
          - Section: screenshot (if available)
          - Section: elapsed time + task timestamp
        """
        status_icon = "✅" if result.success else "❌"
        status_text = "测试任务完成" if result.success else "测试任务失败"
        header_color = "green" if result.success else "red"

        elements: list[dict] = []

        # ── Task description ──────────────────────────────────────────
        elements.append(_md_section(f"**任务描述**\n{result.task_description}"))
        elements.append(_divider())

        # ── Statistics ────────────────────────────────────────────────
        elements.append(_md_section(
            f"**执行结果统计**\n"
            f"- 搜索关键词：`{result.search_keyword}`\n"
            f"- 符合条件商品：**{result.items_found}** 件\n"
            f"- 已加入购物车：**{result.items_added}** 件"
        ))
        elements.append(_divider())

        # ── Error message (when failed) ───────────────────────────────
        if not result.success and result.error_message:
            elements.append(_md_section(f"**错误信息**\n```\n{result.error_message}\n```"))
            elements.append(_divider())

        # ── Product list ──────────────────────────────────────────────
        if result.products:
            lines = ["**商品列表**"]
            for i, p in enumerate(result.products[:10], start=1):  # cap at 10 to avoid card overflow
                name      = p.get("name", "—")
                price     = p.get("price", "—")
                good_rate = p.get("good_rate", "—")
                url       = p.get("url", "")
                if url:
                    lines.append(f"{i}. [{name}]({url})  ¥{price}  好评率 {good_rate}%")
                else:
                    lines.append(f"{i}. {name}  ¥{price}  好评率 {good_rate}%")
            elements.append(_md_section("\n".join(lines)))
            elements.append(_divider())

        # ── Screenshot ────────────────────────────────────────────────
        if result.screenshot_url:
            elements.append({
                "tag": "img",
                "img_key": result.screenshot_url,  # caller must upload image and pass back the key
                "alt": {"tag": "plain_text", "content": "执行截图"},
                "mode": "fit_horizontal",
            })
            elements.append(_divider())

        # ── Footer: elapsed time + timestamp ─────────────────────────
        ts = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
        elements.append(_md_section(
            f"⏱ 执行耗时：**{result.elapsed_seconds:.1f}s**　　🕐 完成时间：{ts}"
        ))

        card = {
            "msg_type": "interactive",
            "card": {
                "header": {
                    "title": {
                        "tag": "plain_text",
                        "content": f"{status_icon} {status_text}",
                    },
                    "template": header_color,
                },
                "elements": elements,
            },
        }
        return await self._post(card)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _post(self, payload: dict) -> bool:
        """Send a JSON payload to the Webhook URL and return True on success."""
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                resp = await client.post(self.webhook_url, json=payload)
            resp.raise_for_status()
            body = resp.json()
            if body.get("code", 0) != 0:
                logger.error("Feishu API error: %s", body)
                return False
            return True
        except Exception as exc:
            logger.exception("Failed to send Feishu message: %s", exc)
            return False


# ---------------------------------------------------------------------------
# Card element helpers (keep markup logic out of business code)
# ---------------------------------------------------------------------------

def _md_section(text: str) -> dict:
    """Return a Feishu card `div` element with a single markdown text node."""
    return {
        "tag": "div",
        "text": {"tag": "lark_md", "content": text},
    }


def _divider() -> dict:
    return {"tag": "hr"}


# ---------------------------------------------------------------------------
# FeishuReceiver
# ---------------------------------------------------------------------------

class FeishuReceiver:
    """
    Minimal FastAPI server that listens for Feishu event-subscription pushes.

    Feishu challenge handshake (verification_token) and message events are
    both handled here.  On receiving a user message that mentions the bot,
    parse_task() extracts a TaskSpec and fires the registered callback.

    Usage:
        async def handle(task: TaskSpec):
            result = await run_automation(task)
            sender = FeishuSender(task.feishu_webhook)
            await sender.send_test_result(result)

        receiver = FeishuReceiver(port=8080, reply_webhook="https://...")
        receiver.on_task(handle)
        await receiver.start()
    """

    def __init__(self, port: int = 8080, reply_webhook: str = "") -> None:
        self.port = port
        self.reply_webhook = reply_webhook  # default webhook for replies when event has none
        self._task_callback: Optional[Any] = None
        self._app = FastAPI(title="Feishu Webhook Receiver")
        self._register_routes()

    def on_task(self, callback) -> None:
        """Register an async callback(task: TaskSpec) invoked when a task arrives."""
        self._task_callback = callback

    async def parse_task(self, event: dict) -> Optional[TaskSpec]:
        """
        Extract a TaskSpec from a raw Feishu event dict.

        Expected event shape (simplified):
          {
            "schema": "2.0",
            "event": {
              "message": {
                "content": '{"text":"去淘宝搜索索尼耳机…"}',
                "chat_id": "..."
              }
            }
          }
        Returns None if the event is not a text message.
        """
        try:
            msg_obj = event.get("event", {}).get("message", {})
            raw_content = msg_obj.get("content", "{}")
            text = json.loads(raw_content).get("text", "").strip()
            if not text:
                return None

            # Use LLM if available; fall back to rule-based parsing.
            # In production, inject an llm_client via constructor or env var.
            return _rule_based_parse(text, self.reply_webhook)
        except Exception as exc:
            logger.exception("parse_task failed: %s", exc)
            return None

    async def start(self) -> None:
        """Start the Uvicorn server (blocking)."""
        import uvicorn  # lazy import – not always installed in test environments
        config = uvicorn.Config(self._app, host="0.0.0.0", port=self.port, log_level="info")
        server = uvicorn.Server(config)
        await server.serve()

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _register_routes(self) -> None:
        app = self._app

        @app.post("/feishu/event")
        async def feishu_event(request: Request) -> JSONResponse:
            body = await request.json()

            # ── Challenge handshake (Feishu verification) ─────────────
            if "challenge" in body:
                return JSONResponse({"challenge": body["challenge"]})

            # ── Message event ─────────────────────────────────────────
            task = await self.parse_task(body)
            if task and self._task_callback:
                asyncio.create_task(self._task_callback(task))

            return JSONResponse({"code": 0})


# ---------------------------------------------------------------------------
# Rule-based fallback parser (no LLM dependency)
# ---------------------------------------------------------------------------

_SITE_KEYWORDS = {
    "淘宝": "taobao.com",
    "京东": "jd.com",
    "拼多多": "pinduoduo.com",
    "天猫": "tmall.com",
}


def _rule_based_parse(text: str, reply_webhook: str) -> TaskSpec:
    """
    Best-effort extraction without an LLM.

    Handles patterns like:
      "去淘宝搜索索尼耳机，好评率≥99%，加入购物车"
      "在京东搜 AirPods，价格不超过800，加购"
    """
    site_url = "taobao.com"  # default
    for kw, url in _SITE_KEYWORDS.items():
        if kw in text:
            site_url = url
            break

    # Extract search keyword: text after "搜索" / "搜" up to next punctuation
    import re
    kw_match = re.search(r"搜[索]?\s*(.+?)(?:[，,。、\s]|好评|价格|$)", text)
    search_keyword = kw_match.group(1).strip() if kw_match else text[:10]

    # Extract good_rate_min
    good_rate_min: Optional[int] = None
    gr_match = re.search(r"好评率[≥>=＞]{1,2}\s*(\d+)", text)
    if gr_match:
        good_rate_min = int(gr_match.group(1))

    # Extract price_max
    price_max: Optional[float] = None
    pm_match = re.search(r"价格[不超过]{2,4}(\d+(?:\.\d+)?)", text)
    if pm_match:
        price_max = float(pm_match.group(1))

    return TaskSpec(
        site_url=site_url,
        task_description=text,
        search_keyword=search_keyword,
        filter_criteria={"good_rate_min": good_rate_min, "price_max": price_max},
        feishu_webhook=reply_webhook,
    )


# ---------------------------------------------------------------------------
# LLM-powered task parser
# ---------------------------------------------------------------------------

async def parse_task_with_llm(message: str, llm_client) -> TaskSpec:
    """
    Use an LLM to extract a structured TaskSpec from a natural-language message.

    Args:
        message   : Raw text from the Feishu user, e.g.
                    "去淘宝搜索索尼耳机，找好评率大于99%的，加入购物车"
        llm_client: Any client with an async `chat` / `complete` method that accepts
                    a list of messages and returns a string.  Compatible with the
                    Anthropic SDK, OpenAI SDK, or a thin wrapper.

    Returns:
        TaskSpec with fields populated from the LLM's JSON output.
        Falls back to rule-based parsing if the LLM response is malformed.
    """
    system_prompt = (
        "You are a task-extraction assistant for a UI automation system. "
        "Given a user instruction in Chinese, output a JSON object with these fields:\n"
        "  site_url        (string, e.g. 'taobao.com')\n"
        "  search_keyword  (string)\n"
        "  good_rate_min   (integer or null)\n"
        "  price_max       (float or null)\n"
        "Return ONLY valid JSON, no markdown fences."
    )

    try:
        raw = await llm_client.chat([
            {"role": "system", "content": system_prompt},
            {"role": "user",   "content": message},
        ])
        data = json.loads(raw)
        return TaskSpec(
            site_url=data.get("site_url", "taobao.com"),
            task_description=message,
            search_keyword=data.get("search_keyword", ""),
            filter_criteria={
                "good_rate_min": data.get("good_rate_min"),
                "price_max":     data.get("price_max"),
            },
            feishu_webhook="",  # caller injects the correct Webhook after construction
        )
    except Exception as exc:
        logger.warning("LLM parse failed (%s), falling back to rule-based parser.", exc)
        return _rule_based_parse(message, reply_webhook="")


# ---------------------------------------------------------------------------
# Quick smoke-test (run directly: python feishu_integration.py)
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import os

    async def _smoke_test() -> None:
        webhook = os.getenv("FEISHU_WEBHOOK", "")
        if not webhook:
            print("Set FEISHU_WEBHOOK env var to run the smoke test.")
            return

        sender = FeishuSender(webhook)

        # Text message
        ok = await sender.send_text("🤖 Feishu integration smoke-test — text message")
        print(f"send_text: {'OK' if ok else 'FAIL'}")

        # Fake test result
        result = TestResult(
            success=True,
            task_description="去淘宝搜索索尼耳机，好评率≥99%，加入购物车",
            search_keyword="索尼耳机",
            items_found=3,
            items_added=1,
            products=[
                {"name": "索尼 WH-1000XM5 耳机", "price": "2199", "good_rate": "99.2",
                 "url": "https://item.taobao.com/item.htm?id=123456"},
                {"name": "索尼 WF-1000XM4", "price": "1299", "good_rate": "99.5", "url": ""},
            ],
            screenshot_url=None,
            elapsed_seconds=12.4,
        )
        ok = await sender.send_test_result(result)
        print(f"send_test_result: {'OK' if ok else 'FAIL'}")

        # Rule-based parser
        spec = _rule_based_parse(
            "去淘宝搜索索尼耳机，好评率≥99%，价格不超过800，加入购物车",
            reply_webhook=webhook,
        )
        print(f"Parsed TaskSpec: {spec}")

    asyncio.run(_smoke_test())
