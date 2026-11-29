#!/usr/bin/env bash
# Build and release to the existing vcagent-staging resources only.
set -euo pipefail

if [[ $# != 2 || ! "$2" =~ ^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}$ ]]; then
    printf 'Usage: %s <staging-acr-name> <new-image-tag>\n' "$0" >&2
    exit 2
fi

registry="$1"
image_tag="$2"
repo_root="$(cd "$(dirname "$0")/.." && pwd)"
subscription="37106464-4af3-486d-9969-ab3cf1f870bf"
tenant="c5ba1e65-4620-42f6-97fb-0c7c00cc8439"
group="rg-vc-agent"
app="vcagent-staging"

for program in az npm swa rsync curl cmp; do
    command -v "$program" >/dev/null || { printf 'Missing %s\n' "$program" >&2; exit 1; }
done

scheduler_value="$(az containerapp show --subscription "$subscription" -g "$group" -n "$app" \
    --query "properties.template.containers[0].env[?name=='SCHEDULERS_ENABLED'].value | [0]" -o tsv)"
if [[ "$scheduler_value" != false ]]; then
    printf 'The existing staging revision must have both schedulers disabled.\n' >&2
    exit 1
fi
website_host="$(az staticwebapp show --subscription "$subscription" -g "$group" -n "$app" \
    --query defaultHostname -o tsv)"
if [[ ! "$website_host" =~ ^[a-z0-9.-]+\.azurestaticapps\.net$ ]]; then
    printf 'Unexpected staging Static Web Apps host.\n' >&2
    exit 1
fi
login_server="$(az acr show --subscription "$subscription" -g "$group" -n "$registry" --query loginServer -o tsv)"
configured_registry="$(az containerapp show --subscription "$subscription" -g "$group" -n "$app" \
    --query 'properties.configuration.registries[0].server' -o tsv)"
if [[ -z "$login_server" || "$login_server" != "$configured_registry" ]]; then
    printf 'Registry does not match the existing staging app.\n' >&2
    exit 1
fi

# Pass only the backend runtime to ACR Tasks. Keep dotenv files, local
# data, repository metadata and unrelated worktree files out of its context.
build_context="$(mktemp -d)"
trap 'rm -rf -- "$build_context"' EXIT
mkdir -p "$build_context/backend/app"
cp "$repo_root/backend/"{Dockerfile,entrypoint.sh,requirements.txt} "$build_context/backend/"
rsync -a --safe-links --exclude='.*' --exclude='__pycache__/' --exclude='*.pyc' \
    "$repo_root/backend/app/" "$build_context/backend/app/"

(
    cd "$repo_root/frontend"
    VITE_API_URL='' npm run build
)
test -s "$repo_root/frontend/dist/staticwebapp.config.json"

az acr build --subscription "$subscription" -g "$group" -r "$registry" \
    --image "backend:$image_tag" --file backend/Dockerfile --no-logs \
    "$build_context" -o none
image_digest="$(az acr repository show --subscription "$subscription" -n "$registry" \
    --image "backend:$image_tag" --query digest -o tsv)"
if [[ ! "$image_digest" =~ ^sha256:[0-9a-f]{64}$ ]]; then
    printf 'Could not verify the staging image digest.\n' >&2
    exit 1
fi
az containerapp update --subscription "$subscription" -g "$group" -n "$app" \
    --image "$login_server/backend@$image_digest" -o none
# The primary slot is named "production" by SWA, on the isolated staging site.
# Ignore any ambient token that could belong to a different site.
env -u SWA_CLI_DEPLOYMENT_TOKEN swa deploy "$repo_root/frontend/dist" \
    --env production --subscription-id "$subscription" --tenant-id "$tenant" \
    --resource-group "$group" --app-name "$app" --no-use-keychain

# Confirm the service is serving this build. Some deploy client failures return
# zero without replacing the Azure placeholder or the previous deployment.
for attempt in {1..12}; do
    if curl --fail --silent --max-time 8 "https://$website_host/" -o "$build_context/served-index.html" \
        && cmp -s "$repo_root/frontend/dist/index.html" "$build_context/served-index.html"; then
        printf 'Verified the published staging frontend at https://%s/\n' "$website_host"
        exit 0
    fi
    sleep 5
done
printf 'Staging is not serving the published frontend build.\n' >&2
exit 1
