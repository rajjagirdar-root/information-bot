#!/usr/bin/env python3
"""
main.py – CLI entry point for information-bot.

Usage:
    python main.py                        # interactive mode
    python main.py --query "What is ML?" # single query mode
"""

from __future__ import annotations

import logging
import os
import sys

import click
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(levelname)s %(name)s: %(message)s",
)

from bot import InformationBot  # noqa: E402 – import after dotenv


def _build_bot() -> InformationBot:
    return InformationBot(
        bot_name=os.getenv("BOT_NAME", "InfoBot"),
        max_results=int(os.getenv("MAX_RESULTS", "3")),
        confidence_threshold=float(os.getenv("CONFIDENCE_THRESHOLD", "0.3")),
        knowledge_base_path=os.getenv("KNOWLEDGE_BASE_PATH") or None,
    )


@click.command()
@click.option(
    "--query", "-q",
    default=None,
    help="Run a single query and exit (non-interactive mode).",
)
def cli(query: str | None) -> None:
    """information-bot – ask questions, get answers."""
    bot = _build_bot()

    if query:
        result = bot.answer(query)
        click.echo(result["formatted"])
        sys.exit(0 if result["answer"] else 1)

    # Interactive mode
    click.echo(bot.greet())
    click.echo()

    while True:
        try:
            user_input = click.prompt(f"{bot.bot_name}", prompt_suffix=" > ")
        except (KeyboardInterrupt, EOFError):
            click.echo("\nGoodbye!")
            break

        stripped = user_input.strip()
        if not stripped:
            continue
        if stripped.lower() in {"exit", "quit", "bye"}:
            click.echo("Goodbye!")
            break

        results = bot.search(stripped)
        if not results:
            click.echo(bot.answer(stripped)["formatted"])
        else:
            for i, result in enumerate(results, start=1):
                click.echo(f"\n[{i}] {result['topic'] or 'Result'}")
                click.echo(result["formatted"])

        click.echo()


if __name__ == "__main__":
    cli()
