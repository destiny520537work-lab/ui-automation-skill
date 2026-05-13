#!/usr/bin/env python3
"""
UI Automation Testing Skill - Main Entry Point

Two operating modes:
  1. CLI mode  : python main.py --task "去淘宝搜索索尼耳机..."
     Executes a single task directly; no Feishu required.
  2. Server mode: python main.py
     Starts a Feishu webhook listener and processes tasks from the queue.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from dataclasses import dataclass, field
from typing import Optional

from dotenv import load_dotenv
from loguru import logger

# Load .env from project root (one level above scripts/)
load_dotenv(dotenv_path=os.path.join(os.path.dirname(__file__), "..", ".env"))


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

@dataclass
class AppConfig:
    """All runtime configuration read from environment variables."""

    openai_api_key: str = field(default_factory=lambda: os.environ["OPENAI_API_KEY"])
    openai_model: str = field(default_factory=lambda: os.getenv("OPENAI_MODEL", "gpt-4o"))
    feishu_app_id: str = field(default_factory=lambda: os.getenv("FEISHU_APP_ID", ""))
    feishu_app_secret: str = field(default_factory=lambda: os.getenv("FEISHU_APP_SECRET", ""))
    feishu_webhook: str = field(default_factory=lambda: os.getenv("FEISHU_WEBHOOK", ""))
    server_host: str = field(default_factory=lambda: os.getenv("SERVER_HOST", "0.0.0.0"))
    server_port: int = field(default_factory=lambda: int(os.getenv("SERVER_PORT", "8080")))
    max_concurrent: int = field(default_factory=lambda: int(os.getenv("MAX_CONCURRENT", "3")))
    headless: bool = field(default_factory=lambda: os.getenv("HEADLESS", "true").lower() == "true")


# ---------------------------------------------------------------------------
# Core task runner
# ---------------------------------------------------------------------------

async def run_ui_test_task(task_spec: dict, config: AppConfig) -> dict:
    """
    Execute one complete UI test task end-to-end.

    Args:
        task_spec: Dict with at least {"task": "<natural-language instruction>"}.
                   Optional keys: "chat_id" (Feishu reply target), "timeout_s" (int).
        config:    Runtime configuration.

    Returns:
        Result dict: {"success": bool, "summary": str, "items_added": int, "error": str|None}
    """
    from playwright.async_api import async_playwright

    # Import sibling modules (other engineers' code).
    # Using lazy imports so CLI mode works even without Feishu configured.
    try:
        from browser_agent import BrowserAgent  # type: ignore
    except ImportError as exc:
        raise RuntimeError("browser_agent.py not found in PYTHONPATH") from exc

    task_text: str = task_spec.get("task", "")
    timeout_s: int = task_spec.get("timeout_s", 120)

    logger.info(f"Starting task: {task_text[:80]}...")

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=config.headless)
        page = await browser.new_page()
        try:
            agent = BrowserAgent(
                page=page,
                api_key=config.openai_api_key,
                model=config.openai_model,
            )
            result: dict = await asyncio.wait_for(
                agent.run(task_text),
                timeout=timeout_s,
            )
            logger.info(f"Task finished: success={result.get('success')}")
            return result
        except asyncio.TimeoutError:
            logger.warning(f"Task timed out after {timeout_s}s")
            return {"success": False, "summary": f"Task timed out after {timeout_s}s", "items_added": 0, "error": "timeout"}
        except Exception as exc:
            logger.exception("Task raised an unexpected error")
            return {"success": False, "summary": str(exc), "items_added": 0, "error": type(exc).__name__}
        finally:
            await browser.close()


# ---------------------------------------------------------------------------
# Server mode helpers
# ---------------------------------------------------------------------------

async def _process_queue(
    task_queue: asyncio.Queue,
    config: AppConfig,
    semaphore: asyncio.Semaphore,
) -> None:
    """
    Continuously pull tasks from the queue and run them with concurrency control.
    Sends result back to Feishu when chat_id is present.
    """
    try:
        from feishu_integration import FeishuClient  # type: ignore
    except ImportError:
        FeishuClient = None  # type: ignore

    while True:
        task_spec: dict = await task_queue.get()
        async with semaphore:
            result = await run_ui_test_task(task_spec, config)

        chat_id: Optional[str] = task_spec.get("chat_id")
        if chat_id and FeishuClient is not None and config.feishu_app_id:
            try:
                client = FeishuClient(
                    app_id=config.feishu_app_id,
                    app_secret=config.feishu_app_secret,
                )
                msg = _format_result_message(result)
                await client.send_message(chat_id=chat_id, text=msg)
            except Exception:
                logger.exception("Failed to send Feishu result message")

        task_queue.task_done()


def _format_result_message(result: dict) -> str:
    """Format a task result dict into a human-readable Feishu message."""
    status = "成功" if result.get("success") else "失败"
    lines = [
        f"[UI 自动化] 任务{status}",
        f"摘要：{result.get('summary', '-')}",
    ]
    if result.get("items_added"):
        lines.append(f"加入购物车：{result['items_added']} 件")
    if result.get("error"):
        lines.append(f"错误：{result['error']}")
    return "\n".join(lines)


async def _start_feishu_server(
    task_queue: asyncio.Queue, config: AppConfig
) -> None:
    """Start the Feishu webhook HTTP server (non-blocking, runs in background)."""
    try:
        from feishu_integration import create_feishu_app  # type: ignore
    except ImportError as exc:
        logger.error("feishu_integration.py not found; server mode unavailable.")
        raise RuntimeError("feishu_integration module missing") from exc

    import uvicorn

    app = create_feishu_app(task_queue=task_queue, config={
        "app_id": config.feishu_app_id,
        "app_secret": config.feishu_app_secret,
    })

    uv_config = uvicorn.Config(
        app,
        host=config.server_host,
        port=config.server_port,
        log_level="warning",
    )
    server = uvicorn.Server(uv_config)
    logger.info(f"Feishu webhook listening on {config.server_host}:{config.server_port}")
    await server.serve()


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

async def main() -> None:
    """
    Entry point.

    CLI mode  (--task TEXT): run a single task and print the result.
    Server mode (default)  : start Feishu listener + task worker loop.
    """
    parser = argparse.ArgumentParser(description="UI Automation Testing Skill")
    parser.add_argument(
        "--task",
        type=str,
        default=None,
        help="Run a single task directly without Feishu (e.g. '去淘宝搜索索尼耳机并加入购物车')",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=120,
        help="Task timeout in seconds (default: 120)",
    )
    args = parser.parse_args()

    # Set up logging
    logger.remove()
    logger.add(sys.stderr, level=os.getenv("LOG_LEVEL", "INFO"), colorize=True)

    config = AppConfig()

    # ---- CLI mode ----
    if args.task:
        logger.info("Running in CLI mode (single task, no Feishu)")
        result = await run_ui_test_task(
            {"task": args.task, "timeout_s": args.timeout},
            config,
        )
        print("\n=== Task Result ===")
        print(f"Success : {result.get('success')}")
        print(f"Summary : {result.get('summary')}")
        if result.get("items_added"):
            print(f"Items added: {result['items_added']}")
        if result.get("error"):
            print(f"Error   : {result['error']}")
        sys.exit(0 if result.get("success") else 1)

    # ---- Server mode ----
    logger.info("Running in server mode")
    task_queue: asyncio.Queue = asyncio.Queue()
    semaphore = asyncio.Semaphore(config.max_concurrent)

    # Start the queue worker(s) as background tasks.
    workers = [
        asyncio.create_task(_process_queue(task_queue, config, semaphore))
        for _ in range(config.max_concurrent)
    ]

    try:
        await _start_feishu_server(task_queue, config)
    except (KeyboardInterrupt, asyncio.CancelledError):
        logger.info("Shutting down...")
    finally:
        for w in workers:
            w.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
        logger.info("Shutdown complete.")


if __name__ == "__main__":
    asyncio.run(main())
