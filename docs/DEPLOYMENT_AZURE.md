# Azure deployment and operations

Production runs in the `rg-vc-agent` resource group in the `small-productions` subscription, Central US. The temporary staging stack was retired after production acceptance. Use the [migration record](AZURE_MIGRATION.md#cutover-record) for cutover evidence and the [decommission record](AZURE_MIGRATION.md#gcp-decommission-record) for the former GCP resources.

| Environment | Static Web Apps | Container App | Background schedulers |
|---|---|---|---|
| [Production](https://calm-glacier-01d8add10.5.azurestaticapps.net) | `vcagent-production` | `vcagent-production` | Enabled on a single replica |

The frontend uses same-origin `/api` requests. Production uses a separate shared application password. Local credentials belong in the ignored `backend/.env`. Azure applications resolve secrets through their managed identities and environment-specific Key Vault. Azure OpenAI Responses currently uses the existing Sandbox deployments. Transcription uses the existing Central US Azure OpenAI resource and Entra authentication. Semantic Scholar uses anonymous access.

## Legacy URL

Firebase Hosting in `vc-agent-taihill` returns an HTTP 302 to the production Azure hostname, preserving the path and query string. The live redirect configuration is independent of the Azure release. `frontend/firebase.json` in `main` contains the same redirect rule; the former Cloud Run rewrite is preserved on `gc-deploy`. The repository change was not itself deployed to Firebase.

The live Firebase Hosting API configuration uses the following redirect rule:

```json
{
  "regex": "^/(.*)$",
  "statusCode": 302,
  "location": "https://calm-glacier-01d8add10.5.azurestaticapps.net/:1"
}
```

This is the Hosting REST API representation. Firebase CLI configuration uses different field names. The Firebase CLI conversion of the checked-in configuration was compared to the live Hosting API configuration and matched. The live redirect was checked at the root and on nested paths with query strings. The local Hosting emulator did not reproduce the live behavior for an empty regex capture, so it is not evidence for the root redirect in this configuration.

## Foundation and data

1. Compile the three templates in `infra/` with Bicep. Validate the resource names, the subscription and any planned changes against the approved Azure scope. Supply the PostgreSQL administrator password via a secure parameter with tracing disabled.
2. Deploy `infra/main.bicep` for the intended `stage`. Record the foundation outputs. The managed identity mounts Azure Files at `/mnt/gcs`. Confirm the storage-role assignment has propagated before starting the application.
3. Deploy `infra/container-app.bicep` with empty `imageTag` and `imageDigest` for the private bootstrap. Use its observed outbound IPv4 addresses and the exact operator IPv4 in `infra/postgres-firewall.bicep`. Check the outbound addresses again after the release.
4. Seed the correct vault with `portfolio-db-url`, `academic-db-url`, and `app-password`. PostgreSQL URLs use the Azure server FQDN, separate database names and `ssl=require`. Bind the Azure OpenAI API key while using Sandbox Responses and assign the app identity the Cognitive Services OpenAI User role on the transcription resource. Bind SerpAPI only if configured.
5. For a new restore, identify an approved available database recovery point and file backup, then verify database contents, file inventory, hashes and historical file versions before reopening writes. The original GCP databases and Cloud SQL backups were deleted after the cutover.

## Release and verify

- The temporary staging workloads and registry were deleted. The staging Container Apps environment remains scheduled for deletion. Before a future release, agree on and provision an approved test environment, then build the backend from its runtime source and the frontend from the lockfile with `npm ci` and `VITE_API_URL=''`. The staging-only helper `scripts/deploy_azure.sh` assumes staging resources exist and checks that their schedulers are disabled.
- Run acceptance in the approved test environment using real providers and a browser. Record the accepted backend digest and frontend artifact checksums. After approval, promote the exact digest to the production registry and publish the identical frontend artifact. Preserve existing production settings unless a change is planned.
- Verify the live revision is healthy and serving all traffic. Check that anonymous portfolio requests return HTTP 401 and that authenticated portfolio and academic APIs work. Confirm the production heartbeat is active and the deployment still uses one app replica. Any recreated staging environment must keep schedulers disabled.
- In a disposable test workspace, verify a background Chat job through completion and reload. Verify Agent file reads and writes, attachment handling, and a chunked upload and download. Background Chat uses short HTTP requests for acceptance and polling. Synchronous endpoints still share Static Web Apps' linked API request limit.
- The former GCP runtime and its Cloud SQL backups have been deleted. Azure PostgreSQL has 14-day point-in-time recovery configured, but a post-cutover restore has not been tested. Azure Files had seven-day share soft delete and no share snapshots at the cleanup check; establish and test file-level recovery separately.

[Azure Files mounts and identity](https://learn.microsoft.com/en-us/azure/container-apps/storage-mounts) · [Static Web Apps and Container Apps](https://learn.microsoft.com/en-us/azure/static-web-apps/apis-container-apps) · [Static Web Apps API constraints](https://learn.microsoft.com/en-us/azure/static-web-apps/apis-overview#api-constraints)
