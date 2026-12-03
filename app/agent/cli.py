"""Dev only: chat with Odin in the terminal as a seeded persona.

    uv run python -m app.agent.cli aarav.mehta@odin.test
"""

import asyncio
import getpass
import os
import sys

import httpx

from app.agent.graph import ChatTurn, OdinAgent
from app.agent.llm import LlmUnavailableError, make_chat_model
from app.clients.errors import HrmsAuthError
from app.clients.hrms import HrmsClient
from app.config import get_settings
from app.log import setup_logging
from app.tools.base import build_context


async def main(email: str) -> None:
    s = get_settings()
    setup_logging(s.log_level)
    password = os.getenv("ODIN_TEST_PASSWORD") or getpass.getpass(f"Password for {email}: ")

    agent = OdinAgent(make_chat_model(s), s)

    async with httpx.AsyncClient(base_url=s.django_base_url, timeout=s.django_timeout_s) as http:
        r = await http.post("/api/auth/login/", json={"email": email, "password": password})
        if r.status_code != 200:
            sys.exit(f"login failed: {r.status_code}")
        token = r.json()["access"]

        hrms = HrmsClient(http, max_pages=s.django_max_pages)
        ctx = await build_context(hrms, token, s)
        print(f"{s.llm_provider}:{s.llm_model} | signed in as "
              f"{ctx.me.full_name} ({ctx.me.employee_code}). Ctrl+C to quit.\n")

        history: list[ChatTurn] = []
        while True:
            q = (await asyncio.to_thread(input, "you> ")).strip()
            if not q:
                continue
            try:
                res = await agent.run_turn(ctx, history, q)
            except HrmsAuthError:
                sys.exit("Session expired. Run again to sign in.")
            except LlmUnavailableError as e:
                print(f"odin> {e.public_message}\n")
                continue

            print(f"odin> {res.answer}")
            names = []
            for c in res.tool_calls:
                if c.ok:
                    names.append(c.name)
                else:
                    names.append(c.name + "!")  # ! = the tool returned an error
            tools = ", ".join(names) or "no tools"
            print(f"      [{res.turn_id} | {tools} | rounds={res.rounds} in={res.input_tokens} "
                  f"out={res.output_tokens} finish={res.finish_reason}]\n")
            history += [ChatTurn("user", q), ChatTurn("assistant", res.answer)]


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: python -m app.agent.cli <email>")
    try:
        asyncio.run(main(sys.argv[1]))
    except (KeyboardInterrupt, EOFError):
        print()