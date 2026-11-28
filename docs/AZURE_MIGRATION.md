# GCP to Azure migration: start here

The VC Portfolio Manager is moving from Google Cloud (project `vc-agent-taihill`) to Azure
(subscription `small-productions`, Central US), and Gemini is being replaced by Azure OpenAI.
This page is the entry point for anyone continuing the work. It states the current status and the
rules; the full plan lives in a Claude Doc.

## Where the full plan is

- **Plan document:** https://claude.ai/artifact/BjSvM91sqWa6zx5TcjTyry ("VC Agent: GCP to Azure
  migration plan (final)"). It is private to the project owner's Claude account, so open it from a
  session signed in as that account. Read these sections first: *Status and next steps*,
  *Operating rules*, *Environment and access*, then *File-level change inventory*.
- **Spike scripts:** `scripts/azure-spikes/` (see its `README.md`). They reproduce every
  Azure OpenAI check recorded in the plan.
- **Current GCP deployment, until retired:** `docs/DEPLOYMENT_GCP.md`.

## Status as of 2026-11-28

- Decided: one cutover for infrastructure and LLM together, about 2 hours of downtime, overnight or
  at a weekend; Azure Container Apps, PostgreSQL Flexible Server, Azure Files, Static Web Apps,
  Bicep; Kimi, `deep_agent` and Google SDKs removed.
- Done: phase 0 (Azure prerequisites, prices and quotas, spikes). Tool use, structured output,
  response chaining, web search, PDF input and audio transcription all work on Azure OpenAI.
- Not started: phase 1 (the code and infrastructure work). The project owner has not yet given the
  go-ahead. No migration code has changed; there is no Bicep and no staging environment.
- LLM for now: the Foundry resource `Chatgpt0819` in the Sandbox subscription, with its API key in
  `backend/.env` (`AZURE_OPENAI_ENDPOINT`, `AZURE_OPENAI_API_KEY`). Audio uses
  `gpt-4o-transcribe` on `taihill-agent-resource` in `rg-vc-agent`. Moving the LLM into
  small-productions with Entra managed identity is owed later and needs `gpt-6.x` quota there,
  which is currently zero.

## Rules that must not be missed

1. GCP production is read-only until the project owner approves the cutover separately. Pass
   `--project=vc-agent-taihill` to every `gcloud` command; the local default project is a different one.
2. Before any step that creates or changes Azure resources, list the resources and the estimated
   cost and wait for the owner's yes. An approval does not carry to the next phase. Delete nothing;
   record every unused resource in the plan's Cleanup ledger.
3. Never print, paste or log a key. Secrets live in `backend/.env` (gitignored).
4. `main` is the canonical branch; fix product code there first. No commits, pushes or deploys
   unless the owner asks.
5. Convert, do not patch: replace Google-specific code with Azure-native code and delete what the
   new design makes dead.
6. Acceptance uses real Azure OpenAI calls and headed Playwright for the UI.
7. Findings outside the current task go to `docs/BACKLOG.md`.
