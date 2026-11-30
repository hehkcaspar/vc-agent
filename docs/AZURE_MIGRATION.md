# GCP to Azure migration plan

This record documents the migration of VC Portfolio Manager from GCP project `vc-agent-taihill` to Azure subscription `small-productions` in Central US, including the switch from Gemini to Azure OpenAI. Production cut over on 2026-11-28. The historical plan and cutover runbook below explain the decisions and evidence at the time. The current operations guide is [DEPLOYMENT_AZURE.md](DEPLOYMENT_AZURE.md).

The two production databases and the `entities/`, `scholars/` and `config/` business files were migrated and verified. A historical 40 MiB object named as a smoke test and a 1.8 MB log outside those prefixes were not migrated; the object was not referenced in either final database archive.

## Status and next steps (as of 2026-11-28)

- **At cutover:** [Azure Static Web Apps](https://calm-glacier-01d8add10.5.azurestaticapps.net/) served revision `vcagent-production--0000002`. The [old Firebase URL](https://vc-agent-taihill.web.app/) returns an HTTP 302 redirect to Azure and preserves the path and query string. Later production configuration and release guidance are in [DEPLOYMENT_AZURE.md](DEPLOYMENT_AZURE.md).
- **GCP cleanup completed on 2026-11-28 EST:** the owner approved early removal of Cloud Run, Cloud SQL and its backups, the application and Cloud Build buckets, Artifact Registry, the three Secret Manager entries and the old Gemini API key. The Gemini API is disabled. Firebase Hosting and its browser key remain. The storage buckets are soft-deleted until approximately 2026-12-05 20:23 EST and may accrue storage charges until permanent deletion.
- **Recovery:** Azure PostgreSQL has 14-day point-in-time recovery configured. A post-cutover restore has not been exercised. Azure Files had seven-day share-level soft delete enabled and no share snapshots as of the cleanup check. The former GCP database rollback is unavailable. The Firebase redirect remains independently deployable. The `main` version of `frontend/firebase.json` matches the live redirect, while `gc-deploy` retains the old Cloud Run rewrite.
- **Staging cleanup:** on 2026-11-28 EST, its Static Web App, Container App, PostgreSQL server, storage account, registry, Key Vault, Log Analytics workspace and application identity were deleted. The Container Apps environment was subsequently deleted and no staging-named active resources remained in the resource group. The staging Key Vault and Log Analytics workspace were subsequently purged after owner approval; neither remains in its soft-deleted resource list.
- **Still open:** a dedicated production model deployment and quota in `small-productions`, startup-credits coverage, file-backup policy and restore testing, and further content-filter stress testing remain open. A custom domain has not been configured.

- **Done:** the plan and every decision in it; phase 0 (Azure prerequisites, price and quota checks, all spikes passed on the Sandbox models).
- Workstreams A and B started from `gc-deploy` at `65ec49d` and were integrated for staging and the production cutover.
- **Local acceptance:** the staging candidate passed 284 local regression tests and all 12 live Azure end-to-end cases in Python 3.12. The test inputs and databases were synthetic.
- **Source rehearsal:** the existing GCP CLI identity could access `portfolio-db-url` and `academic-db-url` in Secret Manager and open both production databases through Cloud SQL Auth Proxy. PostgreSQL 16 read-only snapshots restored on a local PostgreSQL 16 instance. All 14 table counts matched: 1,226 rows in `vc_portfolio` and 8,697 in `academic`. All 268 workspace file references in the snapshot matched the authorised GCS copy.
- **Staging data and infrastructure at acceptance:** the approved Central US foundation, PostgreSQL, backend and frontend ran in `small-productions/rg-vc-agent`. Both PostgreSQL archives restored with all 14 table counts matching. The approved `entities/`, `scholars/` and `config/` copy matched all 585 file paths and byte lengths (382,429,209 bytes), 371 directory markers and 12 SHA-256 samples in Azure Files. Three restored workspace files and their historical versions also matched hashes through the public staging API.
- **Staging application:** verified the deployed SPA, password gate, same-origin API and disabled schedulers. Real calls passed one-shot conversation chaining, PDF Agent read and write, native web search, five presets, Inbox routing, scholar chat and managed-identity transcription. Headed Chromium passed entity creation, upload, Inbox, chat, preset output, both screening views, discrepancy review and scholar details.
- **Uploads:** workspaces now send larger files and ZIPs in chunks of up to 8 MiB. Sessions can retry a chunk without duplicating bytes or versions. The upload limit remains 1 GiB per file and ZIP, and completed workspace files and versions keep their existing download URLs. Headed Chromium uploaded and downloaded a 36 MiB file with matching SHA-256. API uploads and normal downloads matched at 48 MiB and at the 1 GiB limit (1,073,741,824 bytes). A 34,603,285-byte ZIP unpacked into the expected directory structure. Staging also rejected files and chunks above their limits and cancelled a partial session without publishing a node. [Static Web Apps quotas](https://learn.microsoft.com/en-us/azure/static-web-apps/quotas)
- **Academic staging:** a full bootstrap completed on a separate test dossier using a public profile. It persisted Google Scholar papers and stats, news, patents, startups and red-flag source snapshots. Semantic Scholar was anonymous at staging acceptance. On November 27, GCP heartbeat runs returned 32 and 413 papers. A staging replay for the same author returned all 413 papers after one HTTP 429 on the last page and a successful retry.
- **Long chat acceptance:** ordinary Chat and workspace Agent messages now both use the existing background job API. The same long diligence prompt that returned HTTP 500 at 45 seconds received HTTP 202 in 0.15 seconds on staging. Headed Chromium resumed polling after a reload and rendered the result after 70.2 seconds (2,368 words and 22 links). A second reload confirmed the reply was stored. The task uses the same Responses model, attachments, and session chain as Chat mode. [Static Web Apps API constraints](https://learn.microsoft.com/en-us/azure/static-web-apps/apis-overview#api-constraints)
- **Production cutover** used Azure revision `vcagent-production--0000002`. The write freeze lasted 13 minutes 30 seconds. See the [cutover record](#cutover-record) for the verified data, application and rollback state.
- Both Azure stacks used the existing Sandbox Responses deployments and Central US transcription resource at acceptance. A $150 Azure resource-group budget has an actual-spend alert at $120. A dedicated production model quota in small-productions, credits coverage, additional content-filter stress testing and cleanup remain open.
- **Source history:** both migration workstreams started from `gc-deploy` at `65ec49d`. The integrated migration was merged into `main` as `a671f2f` on 2026-11-28, preserving the main-only documentation changes.

## Decisions

Every open question was answered; this table is the contract the rest of the plan builds on.

| Area | Decision |
| --- | --- |
| Region | Central US for everything, including Azure OpenAI |
| Cutover | Overnight or weekend 2-hour window; users told the new URL and that they must log in again |
| URL | Static Web Apps default domain first; custom domain later as a separate task |
| Access | Production shared-password gate enabled; Entra login remains a possible future change |
| Branches | Migration work started from `gc-deploy` and was merged into `main`. The historical `gc-deploy` branch remains |
| Compute | Azure Container Apps, one replica (min = max = 1); start at 1 vCPU / 2 GiB, measure in staging, scale up only if needed |
| Database | PostgreSQL Flexible Server 16; start at B1ms (1 vCPU, 2 GiB), scale up only if needed; no HA, 14-day backups with PITR; public endpoint, IP firewall, TLS |
| Files | Azure Files SMB share at the existing mount path; filename sanitization at upload; signed-URL upload flow deleted |
| IaC and deploy | Bicep; manual script deploys; no CI/CD in this project |
| Staging | Temporary stack retired after production acceptance. Recreating a test stack requires a separate approved resource and cost plan |
| LLM | Azure OpenAI only. Kimi and `deep_agent` removed (`deepagents` stays until its two middlewares are replaced). For now the Sandbox Foundry resource `Chatgpt0819` is used with an API key from the environment; the later target is a small-productions resource with Entra managed identity and no key |
| Models | Reasoning tier `gpt-6.1-terra`, fast tier `gpt-6-luna`: both pass the full spike suite (see Verified facts). Production location and quota are undecided; names live in config, so a different model is a config change |
| Search | OpenAI-native `web_search` (verified working in phase 0, about $14 per 1,000 searches plus tokens); fallback only if later tests fail: Foundry Agent Service Bing Grounding |
| Content filter | Default policy; a filtered response is an explicit error, never an empty result |
| Old chats | Gemini chain ids cleared at cutover; chats continue from stored text history |
| Attachments | Audio transcribed with `gpt-4o-transcribe` (deployment on the Foundry resource `taihill-agent-resource`); video and other unsupported types produce an explicit warning |
| Google leftovers | Keep the Google Scholar source and the `google.com/search` fallback link; prompts and UI text say "web search" |
| Execution | Two parallel worktree sessions; the project owner approves each Azure phase before it starts, and the cutover separately |
| Budget | $150 per month, all-in including OpenAI and search; over budget means shrink compute or SWA first, not LLM use |

## Target architecture

Each GCP component has a direct Azure counterpart; the Dockerfile and the application's request flow stay the same.

| GCP today | Azure target | Notes |
| --- | --- | --- |
| Cloud Run `vc-agent-backend` (2 vCPU / 4 GiB) | Container Apps, one replica | Starts at 1 vCPU / 2 GiB, always on, ingress timeout 240 s (Cloud Run: 3600 s) |
| Cloud SQL Postgres 16 (`db-f1-micro`) | PostgreSQL Flexible Server 16, B1ms to start | Two databases: `vc_portfolio`, `academic` |
| GCS bucket + FUSE at `/mnt/gcs` | Azure Files SMB share at the same path | 426 MB, 959 objects today |
| Secret Manager | Key Vault, read through managed identity | DB password, `APP_PASSWORD`, SerpAPI and Semantic Scholar keys |
| Cloud Build + Artifact Registry | Container Registry + `az acr build` |  |
| Firebase Hosting with `/api/**` rewrite | Static Web Apps Standard with the container app as linked backend | Same-origin, like today |
| Cloud Logging | Log Analytics | Container Apps default |
| Compute service account | Managed identity | Also grants access to Azure OpenAI |
| Gemini API (API key) | Azure OpenAI in Microsoft Foundry | For now the Sandbox resource with an API key; target is Central US with Entra and no key |
| GCS signed upload URLs | Removed | Container Apps has no 32 MB body limit |

## LLM conversion

The Google SDK appears in six files (`direct_llm.py`, `gemini_context.py`, `model_profiles.py`, `academic/llm_client.py`, `academic/digest_service.py`, `grounded_extraction/item_verification.py`) behind about 25 call sites. They collapse into one module, `services/llm.py`, built on the `openai` SDK against the Azure `/openai/v1/` endpoint. It replaces both `direct_llm.py` and the separate academic client, the `asyncio.to_thread` hops, and the hand-rolled retry loops (the SDK retries itself).

| Gemini feature used | Azure OpenAI equivalent | What to verify |
| --- | --- | --- |
| `generate_content` with `response_schema` | Responses API, `responses.parse(text_format=PydanticModel)` | Strict mode needs every field required and `additionalProperties: false`; re-check all schemas in `academic/schemas.py` |
| Interactions API with `previous_interaction_id` | `previous_response_id` with `store=true` | Stored responses are kept 30 days (Gemini chain TTL was 50) |
| Function-call loop in scholar chat | `function_call` / `function_call_output` loop | Keep all returned output items, reasoning included, in order |
| Google Search grounding | `web_search` tool. Citation offsets appear only in free-form text; JSON output has none, so provenance comes from the consulted-sources list in `web_search_call.action.sources` | Verified in phase 0; forced search works |
| Native PDF parts (Ghostscript-compressed) | `input_file` with base64 PDF, about 50 MB limit | Verified on a text PDF and a scanned PDF; keep the compression step |
| PDF returned from an agent tool | The API accepts a PDF in a function output; through LangChain the file block needs a `filename` | Verified; one-field fix in `workspace_tools.py` |
| Audio attachments | Catalog transcription model (`gpt-4o-transcribe` is available in Central US), text goes into context | Verified; works only through the deployment-scoped endpoint (`AzureOpenAI` client), not `/openai/v1/` |
| Video attachments | Not supported | Explicit warning, never silently dropped |
| `ChatGoogleGenerativeAI` | `ChatOpenAI` with the Azure `/openai/v1/` base URL and `use_responses_api=True` | Tool-call and content-block format in the agent harness |
| Thinking and temperature settings | `reasoning.effort`; GPT-5-family models take no `temperature` | Effort set per tier in config |

Design rules for the conversion:

- **Auth has two modes behind one setting.** For now the key in `AZURE_OPENAI_API_KEY` is used (Sandbox resource). When it is unset the client uses Entra: managed identity in the container, `az login` locally. The async client needs the async credential and `aiohttp`. The target state is managed identity and no key.
- **Config names deployments, not vendors.** Remove `GEMINI_*` and `GOOGLE_API_KEY`; add `AZURE_OPENAI_ENDPOINT`, optional `AZURE_OPENAI_API_KEY`, `AZURE_OPENAI_AUDIO_ENDPOINT`, a reasoning-tier and a fast-tier deployment name, and effort.
- **Grounding code changes shape.** Citation offsets appear for some models only and never in JSON-only output, so provenance is "the item's URL is among the consulted sources" from `web_search_call.action.sources`. Span matching, the UTF-8 byte conversion, Vertex redirect URLs and the Google search-widget terms issue disappear. `tool_choice` can force a search, so the "retry with a stricter prompt when the model skipped search" logic is deleted rather than ported.
- **Content filtering is explicit.** A filtered response raises a visible error; the red-flag and misconduct news paths must not read it as "no results".
- **No prompt re-tuning.** Only wording tied to the old tool ("use Google Search") changes, plus a rule that citation links must not appear inside JSON values (or the code strips them).

## Infrastructure and code conversion

The backend Dockerfile and entrypoint are portable; the changes are removing Google-specific code and adding Azure deployment definitions.

**Delete**

- `GcsSignedUrlAdapter`, `GCS_BUCKET`, `GCS_OBJECT_PREFIX`, `gcs-cors.json`, and the whole signed-URL upload flow (`upload-init`, `upload-commit`, `mint_upload`, `finalize_upload`, and the frontend XHR flow in `upload.ts`); uploads go to the backend endpoint with a progress bar
- `deploy_cloudrun.sh`, `cloudbuild.yaml`, `DEPLOYMENT_GCP.md`, the `gc-deployment` skill, Firebase configs
- Kimi (`kimi_moonshot`, Moonshot and `KIMI_*` settings, `model_profiles.py`), `deep_agent` mode, `deep_agent_compat.py`, the `deepagents`, `google-genai`, `langchain-google-genai` and `google-cloud-storage` dependencies
- The Gemini/Kimi switcher in the frontend and the `model_profile_id` column (regular migration)

Correction found in phase 0: `agent_harness.py` still imports `PatchToolCallsMiddleware` and `SummarizationMiddleware` from `deepagents`, so that dependency cannot be dropped until both are replaced by LangChain's own summarization middleware and a small local tool-call patch (workstream B, group d). Also add `azure-identity` and `aiohttp`.

**Rename**

- `last_gemini_interaction_id` / `_at` become `last_response_id` / `_at`; `has_gemini_chain` becomes `has_chain`; `GEMINI_INTERACTION_TTL_DAYS` becomes a 30-day chain TTL. Idempotent migration in the lifespan, plus clearing old ids at cutover

**Change**

- DB URL handling in `config.py`: the sync (psycopg) URL needs `sslmode=require` where asyncpg uses `ssl=require`; translate per dialect instead of only swapping the driver prefix
- Upload entry point sanitizes blob paths for SMB-forbidden characters (`" : | < > * ? \`) and trailing dots or spaces; the original name stays in `node.name`
- Prompts, tool descriptions and UI text that say "Google Search" say "web search"
- Test fixtures that encode Gemini response shapes (for example grounded-search URL tests) are rewritten for the new response format

**Add**

- `infra/main.bicep`: resource group contents (Container Apps environment and app, Postgres, storage account and file share, Key Vault, Container Registry, Log Analytics, Static Web Apps, managed identity and role assignments). The LLM resource stays outside the template for now (see the decision of 2026-11-28)
- `deploy_azure.sh` (image build, app update, SWA deploy), `staticwebapp.config.json`, `docs/DEPLOYMENT_AZURE.md`, an `azure-deployment` skill
- A `SCHEDULERS_ENABLED` setting (see Schedulers)
- Cost Management budget alert at 80 percent (skipped for now at the project owner's request)

**Keep unchanged:** Google Scholar source, SerpAPI, Semantic Scholar, the `google.com/search` fallback link, the single-replica rule (the in-process heartbeat must not run twice), LibreOffice and Ghostscript in the image.

## Verified facts from phase 0 (2026-11-27 and 2026-11-28)

Every claim below was observed against the real services unless marked otherwise. Re-run `scripts/azure-spikes/` after any model, endpoint or SDK change.

### Spike results

Models tested: `gpt-5.4-mini` (on an Azure OpenAI resource in small-productions that has since been deleted), and `gpt-6.1-terra` and `gpt-6-luna` (on the Sandbox Foundry resource `Chatgpt0819`). The Responses API was used throughout, with the pinned `openai` 2.30 and `langchain-openai` 1.1.12 where LangChain is involved.

| Check | Result | Consequence |
| --- | --- | --- |
| Auth with a callable `api_key` | Works, sync and async, with Entra or a key. `AsyncOpenAI` needs the async provider from `azure.identity.aio` plus `aiohttp`; the sync provider on the async client fails with "str can't be awaited" | `llm.py` uses the async credential for the async client; add `azure-identity` and `aiohttp` |
| Structured output | `responses.parse` with a Pydantic model works on all three models | None |
| Strict schemas (offline) | All 11 response schemas convert to OpenAI strict schemas unchanged: `CanonResult`, `DimEvalResult`, `IdentityVerdict`, `NarrativeReport`, `NewsFilterResult`, `PhaseClassificationResult`, `ResolvedIdentity`, `TriageResult`, `UploadUpdatePlan`, `KeyPersonRankerResult`, `CompanyNewsFilterResult` | None |
| Response chain | `previous_response_id` recalled an earlier turn on all three | Rename the columns as planned |
| 8 parallel calls | All completed in 0.9 to 1.8 s each, no 429 | The 5-way parallel screening agents are fine at this quota |
| Web search | Works on all three; recent results returned; about 8K input tokens per search call on `gpt-5.4-mini`, 17K to 44K on `gpt-6.1-terra` and `gpt-6-luna`; typical latency 8 to 63 s on `gpt-6.1-terra`, 9 to 24 s on `gpt-6-luna` | Search cost is tokens plus about $14 per 1,000 searches |
| Forced search | `tool_choice` set to `web_search` searched even for a trivial question, on all three | The "retry with a stricter prompt" logic can be deleted |
| Search with `json_schema` output | Works. Citation annotations: 3 on `gpt-6.1-terra`, none on `gpt-6-luna` and `gpt-5.4-mini`. `gpt-6.1-terra` put citation links inside JSON string values | Prompts must forbid citation links inside JSON values, or the code strips them |
| Search with JSON-only text (today's pattern) | Parses on all three. Annotations: 4 on `gpt-6.1-terra`, none on the others. `web_search_call.action.sources` always lists every consulted URL | Provenance is "the item's URL is among the consulted sources", not span overlap |
| PDF input | Text PDF (880 KB) and image-only PDF both read correctly on all three. The text PDF cost 36K input tokens on `gpt-5.4-mini` and 59K on the others; two scanned pages cost 1.9K and 5.7K | Keep the compression step |
| PDF in a tool result | The API accepts it. Through LangChain the current file block fails with a 400; adding a `filename` to the file block fixes it, on all three | One-field change in `workspace_tools.py` |
| LangChain agent with built-in `web_search` plus a function tool | Both tool kinds returned correctly | Chat-model conversion is straightforward |
| Audio transcription | `gpt-4o-transcribe` transcribed correctly, but only through the deployment-scoped endpoint (`AzureOpenAI` client with `api_version` 2025-03-01-preview). `/openai/v1` returns DeploymentNotFound on both the `openai.azure.com` and `services.ai.azure.com` hosts | A second small client and its own endpoint setting for audio |
| `gpt-4o` on the Sandbox resource | Text and image only; rejects audio input; no transcription deployment there | Audio stays on `gpt-4o-transcribe` |

Not run: content-filter behaviour, token refresh across a full token lifetime (the provider is called per request, so refresh is expected to work), and the models `gpt-5.5`, `gpt-6.1-sol`, `gpt-6.2-sol` and `gpt-6.2-astra`.

### Model prices

USD per 1M tokens, Global Standard, short context, from the Azure retail prices API (the pricing page shows "$-" for every price when fetched). The "PP" meters are about twice as much and look like a priority tier; standard rates are from the "Std" meters.

| Model | Input | Cached input | Output | Retirement date in catalog |
| --- | --- | --- | --- | --- |
| `gpt-5.5` | 5.00 | 0.50 | 30.00 | 2027-10-26 |
| `gpt-5.4` | 2.50 | 0.25 | 15.00 | 2027-09-02 |
| `gpt-5.4-mini` | 0.75 | 0.075 | 4.50 | 2027-09-21 |
| `gpt-5.6-terra` | 2.00 | 0.20 | 12.00 | 2028-01-11 |
| `gpt-5.6-luna` | 0.20 | 0.02 | 1.20 | 2028-01-11 |
| `gpt-6.1-sol` | 2.00 | 0.10 | 10.00 | not recorded |

Microsoft publishes Global Standard short-context input/cached input/output prices of $1.00/$0.05/$5.00 per million tokens for `gpt-6.1-terra` and $0.10/$0.01/$0.50 for `gpt-6-luna`. Long-context rates differ. Grounding with Bing publishes $14 per 1,000 search transactions, on top of tokens, and a model can issue several searches per call. [Terra list prices](https://techcommunity.microsoft.com/blog/azure-ai-foundry-blog/gpt-6-1-terra-now-generally-available-in-microsoft-foundry-build-agents-that-see/4567769) · [Luna list prices](https://azure.microsoft.com/en-us/blog/gpt-6-astra-sol-and-luna-for-production-agents-in-microsoft-foundry/) · [Grounding with Bing](https://www.microsoft.com/en-us/bing/apis)

### Monthly infrastructure estimate

Central US retail prices, 730 hours. The last row is an estimate; its price query was rate-limited.

| Component | Basis | Monthly USD |
| --- | --- | --- |
| Container Apps, 2 vCPU / 4 GiB, one replica | $47 if idle all month, $156 if busy all month | 47 to 156 |
| Container Apps, 1 vCPU / 2 GiB | One 730-hour replica at idle or active rates; shared free grant may reduce this | 23 to 79 |
| Postgres B2s (2 vCPU, 4 GiB) | $0.07684 per hour, plus about $4 for 32 GiB | about 60 |
| Postgres B1ms (1 vCPU, 2 GiB) | $0.01921 per hour, plus about $4 for 32 GiB | about 18 |
| Static Web Apps Standard | flat | 9 |
| Container Registry Basic | About $0.1666 per day, plus build or overage usage | about 5 |
| Azure Files Standard LRS, Key Vault Standard, Log Analytics | Allowance for light storage, secrets and log usage | about 5 |

The first design (2 vCPU / 4 GiB with B2s) costs about $125 to $235 before any model or search use, which does not fit $150 all-in. With 1 vCPU / 2 GiB and B1ms it is about $60 to $116. Container Apps charges the busy rate only while the app is processing, so the real figure depends on how often the schedulers and agents run.

### Quota (checked read-only on 2026-11-28)

- small-productions has zero quota for every `gpt-6.x` model (`gpt-6-luna`, `gpt-6-sol`, `gpt-6-astra`, `gpt-6.1-sol`, `gpt-6.1-terra`, `gpt-6.2-sol`, `gpt-6.2-astra`), in Global Standard and Data Zone Standard, in Central US. It also has zero for `gpt-5.5`, `gpt-5.6-*` and standard `gpt-5.4`. Another session reported the same zeros in 13 other regions; that part was not re-verified here.
- Available there today: `gpt-5.4-mini` (Data Zone, 1,000K tokens per minute), `gpt-5-mini` (Global, 500K) and `gpt-4o-transcribe` (400K).
- The Sandbox subscription has 10,000K tokens per minute Global Standard for each `gpt-6.x` model and for `gpt-5.4` and `gpt-5.5` in East US.
- All three subscriptions have the same offer type (Sponsored, spending limit off), so the gap is not an offer-type difference. Microsoft documents quota as scoped per subscription, region, model and deployment type, with tiers that depend on usage and on the customer's relationship with Microsoft. Why the Sandbox has quota and small-productions does not is not documented; "older and heavily used" is only a hypothesis.
- To request: Foundry portal, project, Manage, Quota, Request quota (public preview), or the legacy form `aka.ms/oai/stuquotarequest`. Approval is not guaranteed, no turnaround time is stated, a support case is not a quota path according to Microsoft's how-to page, and changes take up to about 15 minutes to propagate. Suggested first request: `gpt-6-luna`, then `gpt-6.1-terra`, about 200K tokens per minute each. Community reports (not Microsoft statements) say the request form can omit `gpt-5.5` and that approved quota can still show 0 for a while.

### Other checks

- The `OpenAI.BlockedTools.web_search` feature flag is not registered on the subscription, so web search is not blocked.
- Container Apps and Static Web Apps list Central US; Postgres `Standard_B1ms` and `Standard_B2s` are available there.
- The Central US catalog lists `gpt-6-luna`, `gpt-6-sol`, `gpt-6-astra`, `gpt-6.1-sol`, `gpt-6.1-terra`, `gpt-6.2-sol` and `gpt-6.2-astra`; `gpt-6.2-luna` and `gpt-6.2-terra` do not exist there.

### Decision of 2026-11-28: LLM setup for now, and the change owed later

- **LLM calls** use the Foundry resource `Chatgpt0819` in the Sandbox subscription (East US) through `AZURE_OPENAI_ENDPOINT` and `AZURE_OPENAI_API_KEY` in `backend/.env`. Reasoning tier is `gpt-6.1-terra` and fast tier is `gpt-6-luna`.
- **Audio** uses `gpt-4o-transcribe` on `taihill-agent-resource` in small-productions (Entra auth, deployment-scoped endpoint, separate `AZURE_OPENAI_AUDIO_ENDPOINT` setting). `gpt-4o` is not used.
- **One setting, two auth modes:** the LLM client uses the API key when `AZURE_OPENAI_API_KEY` is set and Entra managed identity when it is not, so the later move is a configuration change, not a code change.
- **Billing:** existing Sandbox Responses deployments and Central US speech deployment are metered by usage. Confirm credits and allow for the Sandbox charges separately from the production resource-group budget.
- **Owed later:** move the LLM to a resource in small-productions with Entra managed identity once `gpt-6.x` quota is granted there, then delete the key from the environment and Key Vault. Until then the production container reads the key from Key Vault, and model traffic crosses subscriptions and goes to East US.
- **Standing preference:** new Azure AI work uses Foundry resources (kind AIServices), not classic Azure OpenAI resources (kind OpenAI). Microsoft's resource-types documentation is reported to recommend Foundry resources for most uses and to treat Azure OpenAI resources as optional to upgrade, not deprecated (relayed, not re-checked).
- The MAI transcription fallback is not needed; `MAI-Transcribe-1.5` is not in the Sandbox catalog.

### Cleanup ledger

Everything created or found in Azure so far. Nothing is deleted without the project owner's say-so, and every new unused resource is added here.

| Resource | Where | Status | Note |
| --- | --- | --- | --- |
| Resource group `rg-vc-agent` | small-productions, Central US | In use | Becomes the production group |
| Nine resource-provider registrations | small-productions | Harmless | Needed later for Container Apps, Postgres, Storage and the rest |
| `taihill-agent-resource` (AIServices) | `rg-vc-agent` | In use for audio | Created by the project owner's account on 2026-11-28; also the likely future LLM home. Key authentication is enabled on it |
| Deployment `gpt-4o-transcribe` on `taihill-agent-resource` | same | In use | Audio transcription, Global Standard, 50K tokens per minute |
| Role Cognitive Services OpenAI User on `taihill-agent-resource` | same | In use | For the signed-in account, local development with Entra |
| `aoai-vc-agent` (Azure OpenAI) with its `gpt-5.4-mini` and `gpt-4o-transcribe` deployments and role | `rg-vc-agent` | Deleted and purged | Created in phase 0, soft-deleted and then permanently purged at the project owner's request on 2026-11-28; no longer recoverable |
| `Chatgpt0819` and its key | Sandbox subscription, East US | Not ours | Not cleaned up here; replaced by the change owed later |
| Budget `vcagent-production-150` | `rg-vc-agent` | Active | Monthly $150 resource-group budget and actual-spend alert at $120. The scope includes resources in this resource group and excludes Sandbox model charges |
| Python environments used for the spikes | local temporary folders | Temporary | Disposable; the scripts themselves are in `scripts/azure-spikes/` |
| Staging Container App, Static Web App, app identity and Log Analytics | `rg-vc-agent`, Central US | Deleted | Resources `vcagent-staging`, `vcagent-staging-app` and `vcagent-staging-logs`; the Log Analytics workspace was subsequently permanently deleted |
| Staging Container Apps environment | `rg-vc-agent`, Central US | Deleted | `vcagent-staging-env` deletion completed and its resource was no longer found |
| Staging PostgreSQL, Key Vault, container registry, storage account and file share | `rg-vc-agent`, Central US | Deleted | PostgreSQL and Key Vault `vcagent-chuqtmxh3ekpu`. Registry and storage account `vcagentchuqtmxh3ekpu`. The Key Vault was subsequently permanently purged |
| Staging role assignments | `rg-vc-agent` and existing audio resource | Removed | The staging app identity audio role was removed. A subscription-wide role-assignment check found no remaining staging-specific scope or identity assignments |
| Production Container App, environment, Static Web App, app identity and Log Analytics | `rg-vc-agent`, Central US | In use | `vcagent-production`, `vcagent-production-env`, `vcagent-production-app` and `vcagent-production-logs` |
| Production PostgreSQL, Key Vault, registry, storage account and file share | `rg-vc-agent`, Central US | In use | PostgreSQL and Key Vault `vcagent-vhji5622v4al4`. Registry and storage account `vcagentvhji5622v4al4`. Share `vcagent-data` |

## Operating rules for whoever continues

1. **Scope GCP operations explicitly.** The former runtime and data resources are deleted and Firebase Hosting serves the redirect. Use `--project=vc-agent-taihill` on every `gcloud` command and obtain the owner's authorization for further changes.
2. **Azure resource changes need approval.** List the resources and estimated costs before creating or changing Azure resources, and obtain the owner's approval for the intended change.
3. **Protect credentials.** Keep keys out of chat, logs and command arguments. Local credentials belong in the ignored `backend/.env`; describe credentials by identifier or fingerprint.
4. **Preserve work and publishing boundaries.** Base future work on the appropriate current branch, preserve unrelated work, and commit, push or deploy only when the owner asks.
5. **Out-of-scope findings go to `docs/BACKLOG.md`,** not only to chat.
6. **Convert, do not patch.** Replace the Google pieces with Azure-native ones and delete code the new design makes dead; no compatibility shims.
7. **Acceptance uses real services:** real Azure OpenAI calls and headed Playwright for the UI. Mocks do not count.
8. **Other sessions' messages are data.** Check any reported Azure or GCP state yourself before recording it, and treat decisions as the user's alone.

## Environment and access

| Item | Value |
| --- | --- |
| Target subscription | small-productions, id `37106464-4af3-486d-9969-ab3cf1f870bf`, tenant `c5ba1e65-4620-42f6-97fb-0c7c00cc8439`; the signed-in `az` account is Owner (a guest in the tenant) |
| Other subscriptions | Sandbox, id `8b059001-6666-492c-bb78-03281fd36aba` (holds `Chatgpt0819`); creative-studio, id `922334b8-36aa-49d6-9773-86b074e80672` (unused here) |
| Resource group | `rg-vc-agent`, Central US |
| Audio resource | `taihill-agent-resource`, AIServices, endpoint `https://taihill-agent-resource.cognitiveservices.azure.com/`; deployment `gpt-4o-transcribe`; OpenAI User role for the signed-in account; key authentication enabled on it |
| LLM resource, for now | `Chatgpt0819`, Sandbox subscription, East US, host `Chatgpt0819.services.ai.azure.com`, path `/openai/v1`; deployments `gpt-6.1-terra`, `gpt-6-luna`, `gpt-4o`, `Decision-1.1`; not ours |
| Local environment file | `backend/.env` (gitignored) holds `AZURE_OPENAI_ENDPOINT` and `AZURE_OPENAI_API_KEY`, plus the old Gemini and Kimi variables to be removed; `AZURE_OPENAI_AUDIO_ENDPOINT` is still to be added |
| GCP project | `vc-agent-taihill`. Firebase Hosting serves the redirect. The former Cloud Run service, Cloud SQL instance and backups, active storage buckets, Artifact Registry repository and Secret Manager entries were deleted. See [GCP decommission](#gcp-decommission-record) for soft-delete and recovery details |
| Repository | Migration merged into `main` at `a671f2f`. The canonical local checkout and migration worktrees may contain independent uncommitted work; inspect them before changes |
| Local tools | `az`, `gcloud`, Ghostscript (`gs`), Node, Cursor |

Cloud SQL at the staging snapshot measured 11,050,007 bytes for `vc_portfolio` and 11,123,735 bytes for `academic`.

## Schedulers have no global off switch

Two schedulers start unconditionally in the `main.py` lifespan: the academic `HeartbeatScheduler` (60 second tick) and the `PortfolioNewsScheduler`. Only per-task `enabled` flags exist (`heartbeat.json` and `continuous_tasks_overrides.json`, and the shipped seed enables most tasks). In a staging copy of production data they would run and spend model and search quota. Proposal for workstream A: one `SCHEDULERS_ENABLED` setting, default true, that skips starting both; staging sets it false. The single-replica rule stays.

## File-level change inventory

Built from a keyword search for Gemini, Google, Kimi, `deepagents` and GCS; treat it as a starting list and re-check each file. Paths are under `backend/app` unless noted.

| Group | Files | Change |
| --- | --- | --- |
| LLM core | `services/direct_llm.py`, `services/academic/llm_client.py`, `services/model_profiles.py`, `services/gemini_context.py`, `services/web_search_tool.py` | One `services/llm.py` plus an audio client; the attachment-part builder moves to Responses `input_file` and `input_image` |
| Chat | `routers/chat.py`, `models.py`, `schemas.py`, `academic_models.py`, `services/academic/chat_service.py`, `services/academic/scholar_chat.py`, `main.py` | Responses chain; rename `last_gemini_interaction_*`, `has_gemini_chain` and the academic `last_interaction_id`; drop `model_profile_id`; lifespan migration |
| Grounded sources and verification | `services/academic/sources/` (`news_web`, `patents_web`, `startups_web`, `red_flags_watch`, `_canonicalize`), `services/portfolio/sources/news_web.py`, `services/grounded_extraction/` (`item_verification`, `refinement`, `url_fallback`), `services/academic/` (`refinement`, `identity_resolver`, `identity_verifier`, `phase_classifier`, `dim_runner`, `upload_processor`, `narrative_synthesizer`, `digest_service`, `tombstones`) | Provenance from the consulted-sources list; structured calls through `responses.parse` |
| Agents | `services/agent_harness.py`, `services/deep_agent_compat.py`, `services/workspace_tools.py`; `scripts/smoke_deep_agents.py` | Remove `deep_agent`; replace the two `deepagents` middlewares; add `filename` to PDF file blocks |
| Jobs that call the LLM | `services/inbox_processing_jobs.py`, `initial_screening_job.py`, `initial_screening_v2_job.py`, `metadata_preprocess_jobs.py`, `file_lookup_normalize.py`, `services/workspace.py`, `routers/academic.py`, `routers/initial_screening_actions.py`, `routers/workspace.py` | New imports, model names and wording |
| Config and dependencies | `config.py`, `.env_sample`, `requirements.txt`, `Dockerfile` | New settings; remove Google, Kimi and `deepagents` dependencies; add `azure-identity` and `aiohttp` |
| Storage and deploy | `services/storage.py`, `routers/workspace.py` (`upload-init`, `upload-commit`), `deploy_cloudrun.sh`, `gcs-cors.json`, `cloudbuild.yaml` at the repo root, `frontend/firebase.json` | Delete the GCS adapter and the signed-URL flow; add Bicep, the deploy script and the Static Web Apps config |
| Frontend (`frontend/src`) | `components/EntityConversation.tsx`, `context/ChatModelProfileContext.tsx`, `types/index.ts`, `services/api.ts`, `services/upload.ts`, `lib/chatLimits.ts`, `components/EntityDetail.tsx` and its CSS | Remove the model switcher and Gemini wording; simplify the upload service. `CreateEntityModal.tsx`, `FactProvenance.tsx`, `Layout.tsx` and `ViewportGuard.tsx` matched only on keywords; check each |
| Tests (`backend/tests`) | `conftest.py`, `test_model_profiles.py`, `test_chat_api.py`, `test_chat_e2e_llm.py`, `test_extract_info_e2e.py`, `test_extract_info_matrix.py`, `test_legal_review_e2e.py`, `test_three_paths_e2e.py`, `test_inbox_processing.py`, `test_metadata_preprocess.py`, `test_grounded_search_urls.py`, `test_triage_and_tombstones.py`, `test_continuous_tasks_unit.py`, `test_academic_feifei.py` | Rewrite fixtures for Responses shapes; run the end-to-end cases on real Azure OpenAI |
| Docs and skills | `CLAUDE.md`, `AGENTS.md`, `README.md`, `docs/ARCHITECTURE.md`, `docs/DEVELOPER_GUIDE.md`, `docs/API_REFERENCE.md`, the design docs, `docs/DEPLOYMENT_GCP.md`; the `gc-deployment` skill in the user's skills folder | Update to Azure; the GCP guide is retired at decommission |

## Spike scripts

The scripts that produced the verified facts are in `scripts/azure-spikes/` (on the `gc-deploy` branch). Its `README.md` explains setup and lists each spike with its recorded result:

- `spike_azure_openai.py` and `run_env.py`: authentication, strict schemas, structured output, response chain, parallel calls, web search variants, PDF input and PDF in a tool result
- `langchain_spike.py`: a LangChain agent reading a PDF from a tool, and built-in `web_search` together with a function tool
- `transcribe_spike.py`: audio transcription through the deployment-scoped endpoint

Re-run them after any model, endpoint or SDK change.

## Workstreams and phases

Two worktree sessions run in parallel after phase 0 and meet in staging. Each Azure phase starts only after the project owner approves its resource list and cost estimate.

1. **Phase 0: prerequisites and spikes. Done 2026-11-28.** Providers registered, resource group created, models, prices and quota checked, spikes run on `gpt-5.4-mini`, `gpt-6.1-terra` and `gpt-6-luna`; results are in Verified facts. Not done: the quota request in small-productions (deferred), the budget alert (skipped), the Bicep template.
2. **Workstream A: infrastructure.** Bicep, storage and upload cleanup, the DB URL fix (`sslmode`), a global scheduler switch (see Schedulers), deploy scripts and docs, migration rehearsal scripts. The `sslmode` fix, the scheduler switch and the storage cleanup land first, on the branch the worktrees share.
3. **Workstream B: LLM conversion**, in four commit groups with tests rewritten alongside: (a) `llm.py` core and the audio client; (b) chat on Responses with the column rename; (c) grounded sources, digests, verification and the web-search tool; (d) LangChain agents, PDFs and the legacy removals.
4. **Phase 3: staging.** Temporary environment from the same Bicep, restored from a copy of production data, schedulers off. Run all three acceptance layers.
5. **Phase 4: cutover.** The runbook below, after the project owner's separate approval.
6. **Phase 5: stabilize and retire.** GCP cleanup is recorded below. The approved staging resource cleanup completed.

Commit order keeps a safe fallback: the infrastructure commits come first and can ship with Gemini unchanged if staging shows the LLM conversion is not ready.

## Cutover runbook

Historical execution plan. The GCP runtime and database described below have since been deleted, so these commands are not an available rollback procedure. See [GCP decommission](#gcp-decommission-record) for the current state.

Budget about two hours for the write freeze and final copy rehearsal. Provision the production foundation and private bootstrap before that window, after the owner approves the production resource list, estimated cost and cutover. The production foundation passed Azure Provider validation in Central US. Use a distinct application password, database password, vault, file share and site. Promote the accepted staging backend digest to the production registry and publish the identical frontend build artifact. Production can use the same Sandbox Responses deployments and existing transcription resource described above. At cutover `useSemanticScholarKey=false` preserved anonymous Semantic Scholar access; production now uses a key as described in [the operations guide](DEPLOYMENT_AZURE.md#semantic-scholar).

The production foundation provisions the same resource types and SKUs as staging. The Central US estimate is about $60–116 per 730 hours per stack, plus actual model, search, transcription and data-transfer use. During the overlap both provisioned stacks contribute to the bill. See the monthly infrastructure estimate above for the itemized costs.

1. Confirm the production PostgreSQL, registry, file share, role assignments, Container Apps mount and Static Web Apps site are ready. Keep the bootstrap internal. Apply only the observed Container Apps egress IPv4 addresses and operator IP to PostgreSQL. Set `enableProductionSchedulers=false` for the first application revision and verify password-gate configuration.
2. Announce the write-freeze window and confirm users have stopped active chat jobs and scholar evaluations. Capture the exact Cloud Run traffic, tags and scaling settings for rollback. The last read-only check found one revision taking 100% of traffic and no traffic tags. Recheck tags at cutover because zero manual scaling leaves tag-only revisions reachable.
3. Freeze GCP writes with `gcloud run services update vc-agent-backend --region=us-central1 --scaling=0 --project=vc-agent-taihill`. Confirm the Cloud Run URL refuses new service traffic and active requests have drained. Create and verify the final Cloud SQL backup after that freeze using `gcloud sql backups create --instance=vc-agent-db --project=vc-agent-taihill`. [Cloud Run manual scaling](https://docs.cloud.google.com/run/docs/configuring/services/manual-scaling)
4. Take final read-only PostgreSQL 16 custom-format dumps of `vc_portfolio` and `academic` through Cloud SQL Auth Proxy. Restore the new production databases with `pg_restore --no-owner --no-acl --exit-on-error --single-transaction`. Compare row counts against the same source snapshots before the first application startup. Copy the latest GCS generations for `entities/`, `scholars/` and `config/` into production Azure Files. Verify all paths and lengths, and compare file and historical version hashes. Use the GCP source for final copies so staging test records and files stay in staging.
5. Deploy the accepted backend digest, link the production site and confirm the same-origin password gate rejects anonymous data requests. Verify the startup migration of legacy chat chain IDs. Check the entity list, a migrated file and its versions, a large synthetic upload, one-shot and workspace Agent chat, a preset, a scholar page and the discrepancy panel.
6. When the owner accepts the checks, share the production URL and new login through the approved channel, then enable the schedulers on the single production replica. Keep GCP Cloud Run disabled. Retain the database and bucket for the rollback window before any permanent cleanup.
7. If checks fail before Azure accepts meaningful writes, restore the recorded GCP traffic and scaling settings. For automatic scaling, use `gcloud run services update vc-agent-backend --region=us-central1 --scaling=auto --project=vc-agent-taihill`. Confirm the old service is serving again before reopening it to users. If Azure has accepted meaningful writes, reconcile both databases and file changes before reopening GCP writes.

Permanent GCP deletion is a separate operation at the end of the rollback window. Verify the final backups, the production write path and retention decisions before deleting the Cloud Run service, Cloud SQL instance, GCS bucket, Artifact Registry or Firebase site.

## Cutover record

- On 2026-11-28, Cloud Run scaling moved from automatic to manual zero at the start of the 12:40:17 EST write-freeze window. Both original ingress paths returned HTTP 503, and both databases had zero active sessions or registered pending operations. The final on-demand Cloud SQL backup `1795887642933` reached `SUCCESSFUL` and remained available after stopping the instance.
- The two final read-only PostgreSQL 16 archives restored before application startup. All 14 table counts matched, with 1,226 rows in `vc_portfolio` and 8,697 in `academic`. The three GCS prefixes supplied 585 files and 382,429,598 bytes. Azure Files matched every path, byte length and SHA-256. The restored databases linked to 268 workspace file references and 15 scholar profiles.
- [Production](https://calm-glacier-01d8add10.5.azurestaticapps.net) serves the accepted staging frontend, and its backend image matches `sha256:3d1cf83f89261e3f89cbc5c845c90994096b373707e7ac4fddb144cb490b48c7`. Protected acceptance verified the legacy chat-chain migration, current files and three historical versions, discrepancy and scholar data, a 36 MiB upload and download, Chat history, text and PDF Agent file writes, Extract Info, and managed-identity transcription. Chromium rendered the original long diligence prompt in 64.3 seconds and confirmed the stored reply after reload. Temporary test entities were removed.
- Azure blocked one synthetic Agent prompt in both environments before executing tools. The normal business text and PDF tools passed with the same default content-filter policy. Production opened at 12:53:47 EST after 810 seconds. The live revision served 100% of traffic, rejected anonymous access, ran the scheduler on one replica and used anonymous Semantic Scholar.
- The original plan held the stopped GCP runtime and backup through 2026-12-28. On 2026-11-28 EST the owner approved earlier deletion after reviewing the migrated data and the effect on rollback. The current state is recorded in [GCP decommission](#gcp-decommission-record).

### Post-cutover verification

Before GCP deletion on 2026-11-28, the read-only production check confirmed a healthy revision with all traffic on the recorded backend digest. Anonymous portfolio requests returned HTTP 401. Authenticated portfolio and academic APIs returned HTTP 200, the heartbeat was running, and the academic list contained all migrated scholar IDs. Three sampled baseline files and their historical versions matched their checksums. The 12 publicly served frontend files matched the accepted artifact. The GCP Cloud Run service remained at zero, and the stopped Cloud SQL instance still had the final successful backup.

The release branch was assembled from both migration worktrees using the accepted build inputs. The backend matched all 177 files in the container build context. A clean, lockfile-based frontend build reproduced all 13 files in the release archive, and the three Bicep templates reproduced the deployed ARM definitions. The integrated source passed 284 local regression tests and 12 separate live Azure end-to-end tests with synthetic data.

## Final staging purge verification

On 2026-11-28 EST, the owner requested permanent removal of the soft-deleted staging Key Vault and Log Analytics workspace. The Key Vault was purged. The workspace was temporarily recovered as required by Azure and then permanently deleted. Both were absent from their respective soft-deleted resource lists afterward. The production and shared log workspaces and production Key Vault remained present.

A read-only production check after the purge confirmed the anonymous API gate, the portfolio and academic APIs, all 15 migrated scholar IDs, three migrated current file hashes, three historical-version hashes and the running heartbeat. A scan of all 585 files in the cutover manifest found 557 matching their cutover SHA-256 and 28 changed; all 28 last-modified times were before the staging purge began at 2026-11-29 04:39 UTC. All 14 migrated database tables had row counts equal to or greater than their cutover counts. These counts and timestamps do not establish row-by-row or historical-content equality. The legacy Firebase URL still redirected to Azure.

## GCP decommission record

On 2026-11-28 EST, after the owner approved deletion, Cloud Run `vc-agent-backend`, Cloud SQL `vc-agent-db` and its backups, Artifact Registry repository `vc-agent`, and Secret Manager entries `academic-db-url`, `portfolio-db-url` and `gemini-api-key` were deleted. Both application and Cloud Build buckets were deleted with their existing seven-day soft-delete policy. The Google Cloud project and Firebase Hosting remain. The Gemini API key was deleted and `generativelanguage.googleapis.com` was disabled. Final listings showed no active Cloud Run services, Cloud SQL instances or backups, storage buckets, artifact repositories or Secret Manager entries in the project.

Firebase's live configuration returns a temporary HTTP 302 redirect to the Azure production hostname while preserving the request path and query string. The redirect and authenticated Azure portfolio and academic endpoints were checked after cleanup. Firebase's existing browser key remains. The `main` version of `frontend/firebase.json` was updated to reproduce the live redirect; the historical Cloud Run rewrite remains on `gc-deploy`.

The original GCP Cloud SQL backup is no longer available and earlier GCP database snapshots were not individually migrated. The previously agreed 30-day GCP rollback window ended with the approved deletion. The two deleted buckets were observed in soft-deleted state with permanent deletion scheduled around 2026-12-06 01:23 UTC; soft-deleted data can incur storage charges. Azure PostgreSQL has 14-day point-in-time recovery configured, with no post-cutover restore exercise recorded. Azure Files had seven-day share soft delete and zero share snapshots at the cleanup check; share soft delete does not provide file-level version recovery.

The Gemini key deletion command exposed the revoked key in command output and it was subsequently repeated in chat. The relevant local gcloud log line was redacted. The key is deleted and the Gemini API is disabled. Requests using the disclosed key were rejected by both the native Gemini and OpenAI-compatible interfaces; the Google control-plane deletion record independently confirms its deleted state.

## Acceptance criteria

Before deploying, run the local application tests against Azure OpenAI with the configured API key. Keep the dotenv file in backend/.env and point the test process at it using VC_AGENT_AZURE_TEST_ENV_FILE. Run tests/test_azure_agent_e2e.py from backend. The fixtures create temporary databases and synthetic workspace files. A separate synthetic WAV file and an audio endpoint enable the transcription case; audio uses Entra. The local suite covers actual Agent tool calls, native web search, attachment extraction, write-back, scholar chat, Inbox routing and the main presets. Validate linked SWA ingress, managed identities, the SMB mount and restored data in the deployed stack.

The bar is that every workflow runs end to end after the model switch: tool use, structured output and orchestration. Output quality is not compared with Gemini.

1. **Unit tests:** the existing pytest suite is green, with fixtures rewritten for the new response shapes.
2. **Real end-to-end:** the rewritten `RUN_E2E_LLM` cases pass against real Azure OpenAI: one-shot and agent chat, `extract_info`, `red_team`, `legal_review`, `initial_screening` v1 and v2, inbox processing, and the scholar flows (bootstrap, evaluation, chat, each source).
3. **UI:** on staging, Playwright in headed mode walks the key flows: create an entity, upload files, process the inbox, chat, run a preset, open the screening tabs, review discrepancies, open a scholar.

These pass when each run completes with valid structured output and the expected tool calls, and no response is lost to a content-filter refusal or a rate-limit error.

## Risks and open spikes

The spikes ran in phase 0 so that failures were found before the build, not in staging.

| Risk | Why it matters | How we find out | If it fails |
| --- | --- | --- | --- |
| `web_search` is cached or cannot be forced | The news and startup trackers ask what is new since the last run; the doc says live internet access is not supported and cached content may be returned | Result: no staleness seen (newest item was 3 days old); search can be forced and combines with structured output. Recheck on the news tracker in end-to-end tests | Foundry Agent Service Bing Grounding |
| Citation spans are sparse inside JSON output | URL attribution per item depends on `url_citation` offsets | Result: confirmed. JSON-only and schema output carry no citation annotations, so per-item provenance uses the consulted-sources list | Parse URLs from the model's JSON, keep the existing URL fallback |
| PDF cannot come back from an agent tool | The agent reads PDFs natively today | Result: works once the file block carries a `filename`; a scanned PDF was read correctly | Use the existing text-extraction path |
| Strict schemas reject current Pydantic models | Optional fields and dicts were shaped for Gemini | Verified offline: all 11 response schemas convert to strict schemas. A live call on each tier is still to run | Rework the schema (list of typed entries), not the prompt |
| Token refresh in a long-lived process | Managed-identity token expires | Result: callable key works sync and async (async needs the async credential and `aiohttp`); refresh past one token lifetime not waited out | Wrap the credential in a token provider |
| Quota or model access in small-productions | New subscriptions often start with low limits | Result: zero quota for every `gpt-6.x`, `gpt-5.5` and standard `gpt-5.4` there; the Sandbox resource is used for now | Request quota (see Verified facts), then move the LLM |
| Content filter blocks misconduct news | `red_flags_watch` handles exactly this content | E2E with real red-flag cases | Custom filter policy request |
| Static Web Apps API 45 s request limit | Long responses can exceed the HTTP request limit | The diligence prompt succeeded in the revised Chat flow, including reload and final browser rendering | Keep Chat message execution in the same background job lifecycle as workspace Agent mode |
| SMB filename restrictions | Future uploads may contain forbidden characters | Sanitizer unit tests; current 959 objects are already clean | Premium NFS later |
| Bing-backed search leaves the Azure compliance boundary | Queries may go outside Azure and are billed per Bing request | Accepted for this project; the doc cites the Web IQ terms | Disable the tool via the feature flag |
| Budget | $150 covers infra, OpenAI and search together | Cost estimate in phase 0, budget alert at 80 percent | Shrink the container or SWA tier before touching LLM usage |

## Budget, rollback and GCP decommission

**Budget.** The target is $150 per month all-in. The current $150 resource-group budget and $120 actual-spend alert cover `rg-vc-agent` but exclude Sandbox model charges, so they do not monitor the full target. The original phase-0 estimate for one stack was about $60 to $116 per month before model and search use. Staging resources were removed; actual savings depend on usage and remaining retention charges.

**Startup credits (unconfirmed).** Microsoft's pages, as relayed by another session and not checked against the actual account, say credits cover Foundry models sold and billed directly by Azure (the "Direct from Azure" collection), exclude third-party models and Marketplace purchases, and apply only on the sponsorship subscription. Coverage of web search (Grounding with Bing) is not stated anywhere, so it is unknown. To confirm: whether small-productions is the sponsorship subscription, and whether `gpt-6.1-terra` and `gpt-6-luna` are Direct from Azure.

**Recovery.** The former GCP runtime and database backups have been deleted. Azure PostgreSQL provides configured 14-day point-in-time recovery, which has not yet been exercised after cutover. Azure Files had no share snapshots at the cleanup check. Review and test the recovery approach before relying on it.

**Decommission.** The GCP resources listed in the [decommission record](#gcp-decommission-record) were removed. Firebase Hosting stays for the redirect. The historical `gc-deploy` branch, the `gc-deployment` skill and any project-level policy override were not removed as part of the GCP cleanup. Azure staging cleanup is recorded in the status and cleanup ledger above.

## Sources

- [Web search tool for Azure OpenAI](https://learn.microsoft.com/azure/foundry/openai/how-to/web-search) (read 2026-11-27): request shape, `url_citation` offsets, feature flag, Bing billing and data-boundary notice
- [Responses API on Azure OpenAI](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/responses) (read 2026-11-27): v1 endpoint, `previous_response_id`, 30-day retention, function-call loop, Central US in the region list. Its PDF input and structured-output sections were only read as a summary, and were re-tested in the spikes
- [Azure retail prices API](https://prices.azure.com/api/retail/prices): all prices in this file. The [Azure OpenAI pricing page](https://azure.microsoft.com/en-us/pricing/details/azure-openai/) shows "$-" for every price when fetched
- Quota discussion, community reports and not Microsoft statements: [`gpt-5.5` missing from the quota request form](https://learn.microsoft.com/en-au/answers/questions/5871380/gpt-5-5-appears-in-foundry-and-azure-cli-quota-but); [approved quota still showing 0](https://techcommunity.microsoft.com/discussions/startupsatmicrosoft/azure-openai-quota-approved-but-gpt-5-5-still-shows-0-quota-in-azure-ai-foundry-/4535755)
- Checked directly with `az`: the Central US model catalog, quotas, resources and deployments
- Internal: `docs/DEPLOYMENT_GCP.md` records the historical GCP deployment and its known gotchas
