"""LangChain spikes: ChatOpenAI on the Responses API with an agent and built-in web_search.

    MODEL=<deployment> python scripts/azure-spikes/langchain_spike.py pdf|search

`pdf`    create_agent with a tool that returns a PDF block, as workspace_tools.py does.
         The file block needs a `filename`; without it the Responses API returns a 400.
`search` bind_tools([{"type": "web_search"}, <function tool>]) returns both kinds of calls.

Reads AZURE_OPENAI_ENDPOINT / AZURE_OPENAI_API_KEY from backend/.env.
Needs a PDF at scripts/azure-spikes/scanned.pdf (see README.md for how to make one).
"""
import base64
import json
import os
import sys
from pathlib import Path

from dotenv import dotenv_values
from langchain.agents import create_agent
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI

here = Path(__file__).resolve().parent
env = dotenv_values(here.parents[1] / "backend" / ".env")
model = ChatOpenAI(
    model=os.environ.get("MODEL", "gpt-6-luna"),
    base_url=env["AZURE_OPENAI_ENDPOINT"].strip().rstrip("/") + "/",
    api_key=env["AZURE_OPENAI_API_KEY"].strip(),
    use_responses_api=True,
)
pdf = base64.b64encode((here / "scanned.pdf").read_bytes()).decode()


@tool
def read_file(path: str):
    """Read a workspace file by path."""
    return [
        {"type": "text", "text": json.dumps({"ok": True, "path": path, "note": "PDF attached below."})},
        {"type": "file", "mime_type": "application/pdf", "base64": pdf, "filename": "guide.pdf"},
    ]


@tool
def add(a: int, b: int) -> int:
    """Add two numbers."""
    return a + b


mode = sys.argv[1]
if mode == "pdf":
    agent = create_agent(model, tools=[read_file, add])
    r = agent.invoke({"messages": [{"role": "user", "content": "Call read_file for 'guide.pdf', then in one sentence say what it is about. Also use add to compute 17+25."}]})
    for m in r["messages"]:
        c = m.content if isinstance(m.content, str) else json.dumps(m.content)[:200]
        print(type(m).__name__, "|", c[:260])
elif mode == "search":
    r = model.bind_tools([{"type": "web_search"}, add]).invoke("Use web search: what is the newest Anthropic funding round? Then also call add for 2+3.")
    print("tool_calls:", r.tool_calls)
    print(type(r.content), json.dumps(r.content, default=str)[:700])
