# Azure deployment and operations

Production and staging share the `rg-vc-agent` resource group in the `small-productions` subscription, Central US. Each stack has its own site, Container Apps environment, registry, Key Vault, file share, and PostgreSQL server. Use the [migration record](AZURE_MIGRATION.md#cutover-record) for cutover evidence and GCP rollback.

| Environment | Static Web Apps | Container App | Background schedulers |
|---|---|---|---|
| [Production](https://calm-glacier-01d8add10.5.azurestaticapps.net) | `vcagent-production` | `vcagent-production` | Enabled on a single replica |
| [Staging](https://green-stone-009537c10.8.azurestaticapps.net) | `vcagent-staging` | `vcagent-staging` | Disabled |

The frontend uses same-origin `/api` requests. Production uses a separate shared application password. Local credentials belong in the ignored `backend/.env`. Azure applications resolve secrets through their managed identities and environment-specific Key Vault. Azure OpenAI Responses currently uses the existing Sandbox deployments. Transcription uses the existing Central US Azure OpenAI resource and Entra authentication. Semantic Scholar uses anonymous access.

## Foundation and data

1. Compile the three templates in `infra/` with Bicep. Validate the resource names, the subscription and any planned changes against the approved Azure scope. Supply the PostgreSQL administrator password via a secure parameter with tracing disabled.
2. Deploy `infra/main.bicep` for the intended `stage`. Record the foundation outputs. The managed identity mounts Azure Files at `/mnt/gcs`. Confirm the storage-role assignment has propagated before starting the application.
3. Deploy `infra/container-app.bicep` with empty `imageTag` and `imageDigest` for the private bootstrap. Use its observed outbound IPv4 addresses and the exact operator IPv4 in `infra/postgres-firewall.bicep`. Check the outbound addresses again after the release.
4. Seed the correct vault with `portfolio-db-url`, `academic-db-url`, and `app-password`. PostgreSQL URLs use the Azure server FQDN, separate database names and `ssl=require`. Bind the Azure OpenAI API key while using Sandbox Responses and assign the app identity the Cognitive Services OpenAI User role on the transcription resource. Bind SerpAPI only if configured.
5. Restore both PostgreSQL databases plus `entities/`, `scholars/`, and `config/`. Verify row counts, the file inventory, hashes, and historical file versions before starting the app. Follow the [cutover runbook](AZURE_MIGRATION.md#cutover-runbook) for a final production copy.

## Release and verify

- Build the backend in the staging registry from its runtime source and build the frontend from the lockfile with `npm ci` and `VITE_API_URL=''`. The staging-only helper `scripts/deploy_azure.sh` checks the registry, target app and disabled schedulers. It deploys the backend by digest and compares the served frontend index with the local build. Use a supported Static Sites Client for the frontend. The Linux amd64 client can publish the same artifact if the native macOS client is unavailable.
- Run staging acceptance with real providers and the browser. Record the accepted backend digest and frontend artifact checksums. Promote that exact backend digest to the production registry and publish the identical frontend artifact after approval. The first production application revision in a cutover uses `enableProductionSchedulers=false`; enable schedulers after protected acceptance. For subsequent production releases, preserve existing settings unless a change is planned.
- Verify the live revision is healthy and serving all traffic. Check that anonymous portfolio requests return HTTP 401 and that authenticated portfolio and academic APIs work. Confirm the production heartbeat is active, staging schedulers are disabled, and the deployment still uses one app replica.
- In a disposable test workspace, verify a background Chat job through completion and reload. Verify Agent file reads and writes, attachment handling, and a chunked upload and download. Background Chat uses short HTTP requests for acceptance and polling. Synchronous endpoints still share Static Web Apps' linked API request limit.
- To roll back a cutover after Azure has accepted writes, reconcile data before reopening the old service. Use the [cutover record](AZURE_MIGRATION.md#cutover-record) for the retained backup and original settings.

[Azure Files mounts and identity](https://learn.microsoft.com/en-us/azure/container-apps/storage-mounts) · [Static Web Apps and Container Apps](https://learn.microsoft.com/en-us/azure/static-web-apps/apis-container-apps) · [Static Web Apps API constraints](https://learn.microsoft.com/en-us/azure/static-web-apps/apis-overview#api-constraints)
