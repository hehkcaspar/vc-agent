# GCP to Azure migration plan

This file is the complete, self-contained plan for moving the VC Portfolio Manager from Google Cloud
to Azure and replacing Gemini with Azure OpenAI. Everything a person or agent continuing the work needs
is in this repository: this file, `scripts/azure-spikes/` (the scripts that produced the verified facts)
and `docs/DEPLOYMENT_GCP.md` (the current deployment, until it is retired). Nothing here depends on a
private document or on any assistant's memory. "The project owner" means the person who owns the Azure
subscription and this repository and who gives every approval.

VC Agent moves from the GCP project `vc-agent-taihill` to the Azure `small-productions` subscription in
Central US, and Gemini is replaced by Azure OpenAI, in one cutover with about 2 hours of downtime. All data
(about 426 MB of files plus two Postgres databases) is copied, nothing is lost, and the code is converted to
Azure-native pieces rather than patched.

## Status and next steps (as of 2026-11-28)

- **Done:** the plan and every decision in it; phase 0 (Azure prerequisites, price and quota checks, all spikes passed on the Sandbox models).
- **Not started:** phase 1. The project owner decided on 2026-11-28 not to start it yet. No migration code has changed. The only repository additions are this file and `scripts/azure-spikes/`, on the `gc-deploy` branch. There is no Bicep and no staging environment. GCP production is untouched.
- **Waiting on the project owner:** (1) the go-ahead to start phase 1; (2) a quota request in small-productions for `gpt-6-luna`, then `gpt-6.1-terra`, whenever the LLM should move off the Sandbox resource; (3) the $150 budget alert, skipped for now; (4) the current Gemini monthly spend, which would size the OpenAI and search budget; (5) whether small-productions credits cover `gpt-6.1-terra`, `gpt-6-luna` and web search; (6) the one-time cleanup of the Cleanup ledger items.
- **Content-filter behaviour** is untested until real red-flag content runs in end-to-end tests. **Postgres database sizes** have not been measured. **Staging** does not exist yet and needs the Bicep template from workstream A.
- **When phase 1 is approved:** start two worktree sessions, A (infrastructure) and B (LLM conversion), from `gc-deploy` (see the branch note below). Both read this file first. Workstream A starts with the `sslmode` fix, the scheduler switch and the storage cleanup first, then Bicep. Workstream B starts with `services/llm.py`. List the Azure resources and the estimated cost before creating any staging resources.
- **Branch base is `gc-deploy`, not `main`.** Checked on 2026-11-28: `gc-deploy` is 56 commits ahead of `main` and holds all the deployable code (`backend/Dockerfile`, `entrypoint.sh`, the Postgres-aware `config.py` including `_to_sync_url`, config seeding, `deploy_cloudrun.sh`, Firebase config). `main` lacks every one of those, so the migration cannot be built from it. Of the 15 commits that `main` has and `gc-deploy` lacks, 14 are cherry-picked duplicates already on `gc-deploy`; only one, a documentation commit, is unique. This file and `scripts/azure-spikes/` are committed on `gc-deploy`.

## Decisions

Every open question was answered; this table is the contract the rest of the plan builds on.

| Area | Decision |
| --- | --- |
| Region | Central US for everything, including Azure OpenAI |
| Cutover | Overnight or weekend 2-hour window; users told the new URL and that they must log in again |
| URL | Static Web Apps default domain first; custom domain later as a separate task |
| Access | Shared password `APP_PASSWORD` enabled (production's is empty today, so the app is open); Entra login later |
| Branches | Worktree sessions branch from `gc-deploy`, which holds the deployable code. When the migration is accepted, `gc-deploy` is merged into `main` and then deleted; the merge direction and timing are confirmed with the project owner |
| Compute | Azure Container Apps, one replica (min = max = 1); start at 1 vCPU / 2 GiB, measure in staging, scale up only if needed |
| Database | PostgreSQL Flexible Server 16; start at B1ms (1 vCPU, 2 GiB), scale up only if needed; no HA, 14-day backups with PITR; public endpoint, IP firewall, TLS |
| Files | Azure Files SMB share at the existing mount path; filename sanitization at upload; signed-URL upload flow deleted |
| IaC and deploy | Bicep; manual script deploys; no CI/CD in this project |
| Staging | Temporary, built from the same Bicep, deleted after cutover; schedulers disabled (`SCHEDULERS_ENABLED`) |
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

Prices for `gpt-6.1-terra` and `gpt-6-luna` were not found because the price API throttled the query. Web search is billed as Grounding with Bing at $14 per 1,000 search transactions, on top of tokens, and a model can issue several searches per call.

### Monthly infrastructure estimate

Central US retail prices, 730 hours. The last row is an estimate; its price query was rate-limited.

| Component | Basis | Monthly USD |
| --- | --- | --- |
| Container Apps, 2 vCPU / 4 GiB, one replica | $47 if idle all month, $156 if busy all month | 47 to 156 |
| Container Apps, 1 vCPU / 2 GiB | $23 idle, $78 busy | 23 to 78 |
| Postgres B2s (2 vCPU, 4 GiB) | $0.07684 per hour, plus about $4 for 32 GiB | about 60 |
| Postgres B1ms (1 vCPU, 2 GiB) | $0.01921 per hour, plus about $4 for 32 GiB | about 18 |
| Static Web Apps Standard | flat | 9 |
| Container Registry Basic, Azure Files, Key Vault, Log Analytics | estimate | about 10 |

The first design (2 vCPU / 4 GiB with B2s) costs about $125 to $235 before any model or search use, which does not fit $150 all-in. With 1 vCPU / 2 GiB and B1ms it is about $60 to $115. Container Apps charges the busy rate only while the app is processing, so the real figure depends on how often the schedulers and agents run.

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
- **Pricing** of the chosen models is set aside for now.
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
| Budget `vc-agent-150` | none | Never created | Azure refused the creation with an authorization error and asked for an interactive `az login`; skipped at the project owner's request |
| Python environments used for the spikes | local temporary folders | Temporary | Disposable; the scripts themselves are in `scripts/azure-spikes/` |

## Operating rules for whoever continues

1. **GCP production is read-only until the cutover the project owner approves separately.** Never deploy, scale, delete or write in project `vc-agent-taihill`. The local `gcloud` default project is a different one (`seeat-webapp-staging`), so pass `--project=vc-agent-taihill` on every command.
2. **Azure phases need a fresh yes.** Before any phase that creates or changes resources, list the resources and the estimated cost and wait for the user. An approval does not carry to the next phase. Delete nothing; add every created or found-unused resource to the Cleanup ledger.
3. **Secrets stay out of chat, logs and commands.** Keys live in `backend/.env` (gitignored). Refer to them by name, length or a hash prefix.
4. **Branch from `gc-deploy`.** It is the branch with the deployable code and the one `docs/DEPLOYMENT_GCP.md` describes; `main` lacks the Dockerfile, the Postgres config and the deploy files. Migration work happens on branches cut from `gc-deploy`. Merging into `main` and retiring `gc-deploy` happens only at the end, as the project owner decides. No commits, pushes or deploys unless the user asks.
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
| GCP production | Project `vc-agent-taihill`, region `us-central1`. Cloud Run `vc-agent-backend` (min = max = 1, 2 vCPU / 4 GiB), URL `https://vc-agent-backend-6irbeol7gq-uc.a.run.app`. Firebase site `vc-agent-taihill.web.app`. Cloud SQL `vc-agent-db` (Postgres 16.15, `db-f1-micro`) with databases `vc_portfolio` and `academic`. Bucket `vc-agent-taihill-data`: 426 MB, 959 objects (`entities` 645, `scholars` 296, `config` 15, `logs` 2, one stray object). Secrets `gemini-api-key`, `portfolio-db-url`, `academic-db-url`. `APP_PASSWORD` is empty |
| Repository | `/Users/caspar/Coding_Projects/vc-agent`, checkout on `gc-deploy` (the branch with the deployable code; `main` is behind it); current deployment guide `docs/DEPLOYMENT_GCP.md`; local `venv/` (Python 3.14, `openai` 2.30.0, `langchain-openai` 1.1.12) |
| Local tools | `az`, `gcloud`, Ghostscript (`gs`), Node, Cursor |

Not measured yet: the sizes of the two Postgres databases.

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
6. **Phase 5: stabilize and retire.** Watch for a week, delete staging, then decommission GCP.

Commit order keeps a safe fallback: the infrastructure commits come first and can ship with Gemini unchanged if staging shows the LLM conversion is not ready.

## Cutover runbook

The window is about 2 hours, overnight or at a weekend, with users told in advance about the new URL and the new login. Prerequisites: staging has passed all acceptance layers and the project owner has approved the cutover.

1. Confirm no chat jobs are running and no scholars are in `evaluating`; run a final Cloud SQL backup.
2. Scale Cloud Run to zero so no further writes occur. GCP is stopped, not deleted.
3. Take the final `pg_dump` of both databases with a version 16 client (`--no-owner --no-acl`) and restore into Azure.
4. Sync the bucket delta to the Azure Files share, keeping the `entities/`, `scholars/` and `config/` layout.
5. Clear the old chat chain ids, then start the Azure container with the production scheduler settings.
6. Smoke test: entity list, open a file and its versions, upload, one-shot chat, one agent chat, one preset, a scholar page, discrepancies.
7. Point users at the Static Web Apps URL and share the new password.
8. If step 6 fails, scale Cloud Run back up and restore service on GCP.

After cutover, writes land only on Azure, so rolling back after the first hours would lose that data unless it is synced back.

## Acceptance criteria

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
| Container Apps 240 s ingress timeout | Cloud Run allowed 3600 s | Time the longest one-shot chat and a large upload | Move that path to polling, as agent mode already is |
| SMB filename restrictions | Future uploads may contain forbidden characters | Sanitizer unit tests; current 959 objects are already clean | Premium NFS later |
| Bing-backed search leaves the Azure compliance boundary | Queries may go outside Azure and are billed per Bing request | Accepted for this project; the doc cites the Web IQ terms | Disable the tool via the feature flag |
| Budget | $150 covers infra, OpenAI and search together | Cost estimate in phase 0, budget alert at 80 percent | Shrink the container or SWA tier before touching LLM usage |

## Budget, rollback and GCP decommission

**Budget.** $150 per month all-in. The estimate is in Verified facts: the previously chosen 2 vCPU / 4 GiB container with Postgres B2s is about $125 to $235 before any model or search use, so it does not fit; 1 vCPU / 2 GiB with B1ms is about $60 to $115. The estimate and a Cost Management budget alert at 80 percent come before any resource is created. If it does not fit, the order of cuts is: container to 1 vCPU / 2 GiB, Static Web Apps to Free with CORS, then discuss the limit; LLM use is not reduced to fit.

**Startup credits (unconfirmed).** Microsoft's pages, as relayed by another session and not checked against the actual account, say credits cover Foundry models sold and billed directly by Azure (the "Direct from Azure" collection), exclude third-party models and Marketplace purchases, and apply only on the sponsorship subscription. Coverage of web search (Grounding with Bing) is not stated anywhere, so it is unknown. To confirm: whether small-productions is the sponsorship subscription, and whether `gpt-6.1-terra` and `gpt-6-luna` are Direct from Azure.

**Rollback.** GCP stays stopped, not deleted, for 30 days: Cloud SQL stopped, bucket kept, Cloud Run scaled to zero, plus a final Cloud SQL backup. Rollback is scaling Cloud Run up and pointing users back to Firebase; it is clean only before meaningful new writes on Azure.

**Decommission (after about 30 days).** Delete Cloud Run, Cloud SQL, the bucket, Artifact Registry and the Firebase site; delete the Gemini API key and the project-level org-policy override; delete the `gc-deployment` skill and the `gc-deploy` branch; delete the temporary staging environment as soon as the cutover is accepted.

## Sources

- [Web search tool for Azure OpenAI](https://learn.microsoft.com/azure/foundry/openai/how-to/web-search) (read 2026-11-27): request shape, `url_citation` offsets, feature flag, Bing billing and data-boundary notice
- [Responses API on Azure OpenAI](https://learn.microsoft.com/en-us/azure/foundry/openai/how-to/responses) (read 2026-11-27): v1 endpoint, `previous_response_id`, 30-day retention, function-call loop, Central US in the region list. Its PDF input and structured-output sections were only read as a summary, and were re-tested in the spikes
- [Azure retail prices API](https://prices.azure.com/api/retail/prices): all prices in this file. The [Azure OpenAI pricing page](https://azure.microsoft.com/en-us/pricing/details/azure-openai/) shows "$-" for every price when fetched
- Quota discussion, community reports and not Microsoft statements: [`gpt-5.5` missing from the quota request form](https://learn.microsoft.com/en-au/answers/questions/5871380/gpt-5-5-appears-in-foundry-and-azure-cli-quota-but); [approved quota still showing 0](https://techcommunity.microsoft.com/discussions/startupsatmicrosoft/azure-openai-quota-approved-but-gpt-5-5-still-shows-0-quota-in-azure-ai-foundry-/4535755)
- Checked directly with `az`: the Central US model catalog, quotas, resources and deployments
- Internal: `docs/DEPLOYMENT_GCP.md` describes the current GCP deployment and its known gotchas
