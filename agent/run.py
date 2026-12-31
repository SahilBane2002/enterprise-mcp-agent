"""Halden assistant: a minimal agent loop over the orders-db MCP server."""

import asyncio
import json
import os
from pathlib import Path

from dotenv import load_dotenv
from fastmcp import Client
from openai import AsyncOpenAI

ROOT = Path(__file__).resolve().parent.parent
ORDERS_SERVER = ROOT / "servers" / "orders" / "server.py"
load_dotenv(ROOT / ".env")
MODEL = os.environ["LLM_MODEL"]
llm = AsyncOpenAI(
    base_url=os.environ["LLM_BASE_URL"], api_key=os.environ["LLM_API_KEY"]
)


def to_openai_tool(tool) -> dict:
    """Convert an MCP tool into the OpenAI-compatible tool format."""
    return {
        "type": "function",
        "function": {
            "name": tool.name,
            "description": tool.description,
            "parameters": tool.input_schema,
        },
    }


MAX_STEPS = 8  # safety cap: a confused model could otherwise call tools forever


async def run_agent(question: str, mcp_client: Client, tools: list[dict]) -> str:
    messages = [{"role": "user", "content": question}]
    for _ in range(MAX_STEPS):
        response = await llm.chat.completions.create(
            model=MODEL, messages=messages, tools=tools
        )
        message = response.choices[0].message

        if not message.tool_calls:
            return message.content
        # Record the model's request exactly as returned (providers attach hidden fields).
        messages.append(message.model_dump(exclude_none=True))

        for call in message.tool_calls:
            args = json.loads(call.function.arguments)
            result = await mcp_client.call_tool(
                call.function.name, args, raise_on_error=False
            )

            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call.id,
                    "content": result.content[0].text,
                }
            )

    return "I couldn't finish within the step limit."


async def main() -> None:
    async with Client(ORDERS_SERVER) as mcp_client:
        tools = [to_openai_tool(t) for t in await mcp_client.list_tools()]
        answer = await run_agent("What's the status of order 4417?", mcp_client, tools)
        print(answer)


if __name__ == "__main__":
    asyncio.run(main())
