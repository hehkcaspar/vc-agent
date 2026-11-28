"""Azure OpenAI spikes for the GCP -> Azure / Gemini -> Azure OpenAI migration.

Usage (from repo root, with the venv from README.md active):

    python scripts/azure-spikes/run_env.py <deployment> <spike> [pdf_path]

`run_env.py` loads AZURE_OPENAI_ENDPOINT / AZURE_OPENAI_API_KEY from backend/.env
and calls this file. Running this file directly takes the endpoint as argv[1]:

    python scripts/azure-spikes/spike_azure_openai.py <endpoint> <deployment> <spike> [pdf_path]

Auth: if AZURE_OPENAI_API_KEY is set, it is used. Otherwise Entra
(DefaultAzureCredential, i.e. `az login`) with a token provider as the callable
api_key. The async client needs the *async* provider (azure.identity.aio) and aiohttp.

Spikes: auth | schemas | structured | chain | parallel | search | search_forced |
        search_structured | search_json_text | search_recent | pdf | pdf_tool
"""
from __future__ import annotations

import asyncio
import base64
import inspect
import json
import os
import sys
import time
from pathlib import Path

from openai import AsyncOpenAI, OpenAI
from pydantic import BaseModel

endpoint, deployment, spike = sys.argv[1].rstrip("/"), sys.argv[2], sys.argv[3]
BASE = endpoint + "/" if endpoint.endswith("/openai/v1") else f"{endpoint}/openai/v1/"
KEY = os.environ.get("AZURE_OPENAI_API_KEY", "").strip()

if KEY:
    client = OpenAI(base_url=BASE, api_key=KEY)
    aclient = AsyncOpenAI(base_url=BASE, api_key=KEY)
    token_provider = None
else:
    from azure.identity import DefaultAzureCredential, get_bearer_token_provider
    from azure.identity.aio import DefaultAzureCredential as AsyncCredential
    from azure.identity.aio import get_bearer_token_provider as aget_bearer_token_provider

    scope = "https://ai.azure.com/.default"
    token_provider = get_bearer_token_provider(DefaultAzureCredential(), scope)
    client = OpenAI(base_url=BASE, api_key=token_provider)
    # A sync provider on AsyncOpenAI fails with "'str' object can't be awaited".
    aclient = AsyncOpenAI(base_url=BASE, api_key=aget_bearer_token_provider(AsyncCredential(), scope))


def dump(label, obj):
    print(f"--- {label}")
    print(obj if isinstance(obj, str) else json.dumps(obj, indent=2, default=str)[:3000])


def items_of(resp):
    return [i.model_dump() for i in resp.output]


def spike_auth():
    dump("openai sdk", __import__("openai").__version__)
    dump("auth mode", "api key" if KEY else "entra token provider")
    for n in (1, 2):
        dump(f"call {n}", client.responses.create(model=deployment, input="Reply with the word ok.").output_text)


def spike_schemas():
    """Offline: does every response schema convert to an OpenAI strict schema?"""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
    from openai.lib._pydantic import to_strict_json_schema
    import app.services.academic.schemas as academic_schemas
    import app.services.portfolio.schemas as portfolio_schemas

    bad = []
    for mod in (academic_schemas, portfolio_schemas):
        for name, obj in inspect.getmembers(mod, inspect.isclass):
            if issubclass(obj, BaseModel) and obj is not BaseModel and obj.__module__ == mod.__name__:
                try:
                    to_strict_json_schema(obj)
                    print("ok  ", name)
                except Exception as e:  # noqa: BLE001
                    bad.append(name)
                    print("FAIL", name, e)
    dump("failures", bad)


class Probe(BaseModel):
    company: str
    founded_year: int
    founders: list[str]


def spike_structured():
    r = client.responses.parse(
        model=deployment,
        input="Extract: Acme Robotics was founded in 2019 by Dana Lee and Omar Aziz.",
        text_format=Probe,
    )
    dump("parsed", r.output_parsed.model_dump() if r.output_parsed else "NONE")


def spike_chain():
    r1 = client.responses.create(model=deployment, input="Remember the code word: heron.", store=True)
    r2 = client.responses.create(model=deployment, previous_response_id=r1.id, input="What was the code word?")
    dump("chain recall", r2.output_text)


async def _one(i):
    t0 = time.time()
    r = await aclient.responses.create(model=deployment, input=f"Count to {i}.")
    return round(time.time() - t0, 1), r.status


def spike_parallel():
    async def go():
        res = await asyncio.gather(*[_one(i) for i in range(1, 9)], return_exceptions=True)
        dump("8 parallel (latency_s, status | error)", [str(x) if isinstance(x, Exception) else x for x in res])

    asyncio.run(go())


def _search(tool_choice=None, structured=False, prompt=None):
    prompt = prompt or "What are the latest funding announcements for Anthropic? Cite sources."
    kwargs = dict(
        model=deployment,
        input=prompt,
        tools=[{"type": "web_search"}],
        include=["web_search_call.action.sources"],
    )
    if tool_choice:
        kwargs["tool_choice"] = tool_choice
    if structured:
        kwargs["text"] = {"format": {"type": "json_schema", "name": "probe", "strict": True, "schema": {
            "type": "object", "additionalProperties": False, "required": ["items"],
            "properties": {"items": {"type": "array", "items": {
                "type": "object", "additionalProperties": False, "required": ["title", "url"],
                "properties": {"title": {"type": "string"}, "url": {"type": "string"}}}}}}}}
    t0 = time.time()
    r = client.responses.create(**kwargs)
    out = items_of(r)
    calls = [i for i in out if i["type"] == "web_search_call"]
    msgs = [i for i in out if i["type"] == "message"]
    anns = [a for m in msgs for c in m["content"] for a in (c.get("annotations") or [])]
    dump("latency_s", round(time.time() - t0, 1))
    dump("search calls", [c.get("action") for c in calls])
    dump("annotations (first 5)", anns[:5])
    dump("annotation count", len(anns))
    dump("text head", r.output_text[:600])
    dump("usage", r.usage.model_dump() if r.usage else None)
    return r


def spike_search():
    _search()


def spike_search_forced():
    """Does tool_choice force a search even for a question the model already knows?"""
    _search(tool_choice={"type": "web_search"}, prompt="What is the capital of France?")


def spike_search_structured():
    _search(structured=True, prompt="List 3 recent news items about Anthropic as JSON items with title and url.")


def spike_search_json_text():
    """The pattern the app uses today: a JSON array in plain text, no json_schema format."""
    r = _search(prompt='Search the web, then return ONLY a JSON array (no prose, no markdown) of the 4 most '
                       'recent news items about Anthropic, each {"title":..., "claim":..., "url":...}.')
    msgs = [i for i in items_of(r) if i["type"] == "message"]
    text = "".join(c["text"] for m in msgs for c in m["content"])
    try:
        arr = json.loads(text[text.index("["):text.rindex("]") + 1])
        dump("parsed items", len(arr))
        anns = [a for m in msgs for c in m["content"] for a in (c.get("annotations") or [])]
        dump("annotation spans vs text len", {"len": len(text), "spans": [(a["start_index"], a["end_index"]) for a in anns][:8]})
    except Exception as e:  # noqa: BLE001
        dump("JSON PARSE FAIL", str(e))


def spike_search_recent():
    """Freshness: eyeball the dates of the newest items against today."""
    _search(prompt=f"List news about OpenAI published in the last 7 days, with publication dates. Today is {time.strftime('%Y-%m-%d')}.")


def _pdf_b64(path):
    return base64.b64encode(Path(path).read_bytes()).decode()


def spike_pdf():
    pdf = sys.argv[4]  # run once with a text PDF and once with an image-only (scanned) PDF
    r = client.responses.create(
        model=deployment,
        input=[{"role": "user", "content": [
            {"type": "input_file", "filename": Path(pdf).name, "file_data": f"data:application/pdf;base64,{_pdf_b64(pdf)}"},
            {"type": "input_text", "text": "Summarize this document in two sentences."}]}],
    )
    dump("summary", r.output_text)
    dump("usage", r.usage.model_dump() if r.usage else None)


def spike_pdf_tool():
    """Can a function_call_output carry a PDF (an agent tool returning a file)?"""
    pdf = sys.argv[4]
    tools = [{"type": "function", "name": "read_file", "description": "Read a file",
              "parameters": {"type": "object", "properties": {"path": {"type": "string"}},
                             "required": ["path"], "additionalProperties": False}}]
    r1 = client.responses.create(model=deployment, input="Read file a.pdf then summarize it.", tools=tools)
    call = next(i for i in r1.output if i.type == "function_call")
    try:
        r2 = client.responses.create(
            model=deployment, tools=tools, previous_response_id=r1.id,
            input=[{"type": "function_call_output", "call_id": call.call_id,
                    "output": [{"type": "input_file", "filename": "a.pdf",
                                "file_data": f"data:application/pdf;base64,{_pdf_b64(pdf)}"}]}])
        dump("accepted file in function output", r2.output_text[:400])
    except Exception as e:  # noqa: BLE001
        dump("REJECTED file in function output", str(e)[:600])


globals()[f"spike_{spike}"]()
