# Azure OpenAI spikes

Scripts that verified the Gemini to Azure OpenAI conversion for the GCP to Azure migration
(plan: "VC Agent: GCP to Azure migration plan (final)", the Claude Doc linked from the project memory).
They call the real service, cost a few cents per run, and change nothing in the repo or in Azure.

## Setup

```bash
python -m venv /tmp/azure-spikes-venv && source /tmp/azure-spikes-venv/bin/activate
pip install openai azure-identity aiohttp python-dotenv pydantic \
    "langchain==1.2.13" "langchain-core==1.2.22" "langchain-openai==1.1.12"
```

`backend/.env` (gitignored, never print or paste it) provides:

| Variable | Meaning |
|---|---|
| `AZURE_OPENAI_ENDPOINT` | Foundry/OpenAI endpoint, with or without a trailing `/openai/v1` |
| `AZURE_OPENAI_API_KEY` | Optional. If absent the spikes use Entra (`az login`) |

Audio uses a different resource and the legacy endpoint, see `transcribe_spike.py`.

## Running

```bash
python scripts/azure-spikes/run_env.py <deployment> <spike> [pdf_path]
```

| Spike | What it checks | Result on gpt-6.1-terra and gpt-6-luna (2026-11-28) |
|---|---|---|
| `auth` | Entra or key auth, callable `api_key` | works; the async client needs the async provider and `aiohttp` |
| `schemas` | every response schema converts to an OpenAI strict schema (offline) | 11 of 11 |
| `structured` | `responses.parse` with a Pydantic model | works |
| `chain` | `previous_response_id` | works |
| `parallel` | 8 concurrent calls | all completed, about 1 s each |
| `search` | built-in `web_search`, citations, sources | works; 17K to 44K input tokens per call |
| `search_forced` | `tool_choice` forces a search | works |
| `search_structured` | web search together with `json_schema` output | works; annotations depend on the model |
| `search_json_text` | JSON array in plain text (today's pattern) | parses; annotations depend on the model |
| `search_recent` | freshness of results | recent items returned |
| `pdf <file>` | PDF as `input_file`; run with a text PDF and an image-only PDF | both read correctly |
| `pdf_tool <file>` | PDF inside a function output | accepted |

`langchain_spike.py pdf|search` covers the LangChain path (the file block needs a `filename`).

## Test PDFs

```bash
cp "reference-project/sample-legal-doc/YCombinator/Safe_User_Guide.pdf" scripts/azure-spikes/text.pdf
gs -q -dNOPAUSE -dBATCH -dFirstPage=1 -dLastPage=2 -sDEVICE=pdfimage24 -r110 \
   -sOutputFile=scripts/azure-spikes/scanned.pdf scripts/azure-spikes/text.pdf
```

The generated PDFs are not committed.
