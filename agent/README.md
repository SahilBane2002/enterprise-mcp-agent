# agent

A minimal, provider-agnostic agent loop (`run.py`). It discovers tools from the
orders-db MCP server, converts them to the OpenAI-compatible format, and loops:
the model requests tools, the agent runs them over MCP and returns the results,
until the model answers or hits the step limit (`MAX_STEPS`).

Written by hand rather than with an agent SDK, to keep every step visible.
Tool errors are returned to the model as text, so it can recover or say it
couldn't get the data instead of guessing.