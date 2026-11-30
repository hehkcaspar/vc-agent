targetScope = 'resourceGroup'

@allowed(['staging', 'production'])
param stage string = 'staging'
param location string = 'centralus'
param environmentName string
param registryName string
param vaultUri string
param identityName string
param azureOpenAiEndpoint string = ''
param azureOpenAiAudioEndpoint string = ''
@description('Use a tag for development. Leave blank when promoting a tested digest.')
param imageTag string = ''
@description('Immutable SHA-256 manifest digest for the backend image.')
param imageDigest string = ''
param useSandboxApiKey bool = true
param useSerpApi bool = false
@description('Production uses the Semantic Scholar key in its environment-specific vault.')
param useSemanticScholarKey bool = stage == 'production'
@description('Enable schedulers only after the production cutover checks pass.')
param enableProductionSchedulers bool = false

var bootstrap = empty(imageTag) && empty(imageDigest)
var name = format('vcagent-{0}', stage)
var storageName = 'vcagent-data'

resource environment 'Microsoft.App/managedEnvironments@2026-03-02-preview' existing = {
  name: environmentName
}
resource registry 'Microsoft.ContainerRegistry/registries@2025-11-01' existing = {
  name: registryName
}
resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = {
  name: identityName
}
var backendImage = !empty(imageDigest)
  ? format('{0}/backend@{1}', registry.properties.loginServer, imageDigest)
  : format('{0}/backend:{1}', registry.properties.loginServer, imageTag)

var secretBindings = concat([
  { environment: 'DATABASE_URL', secret: 'portfolio-db-url', vaultSecret: 'portfolio-db-url' }
  { environment: 'ACADEMIC_DATABASE_URL', secret: 'academic-db-url', vaultSecret: 'academic-db-url' }
  { environment: 'APP_PASSWORD', secret: 'app-password', vaultSecret: 'app-password' }
], useSandboxApiKey ? [{ environment: 'AZURE_OPENAI_API_KEY', secret: 'azure-openai-api-key', vaultSecret: 'azure-openai-api-key' }] : [],
useSerpApi ? [{ environment: 'SERPAPI_KEY', secret: 'serpapi-key', vaultSecret: 'serpapi-key' }] : [],
useSemanticScholarKey ? [{ environment: 'SEMANTIC_SCHOLAR_API_KEY', secret: 'semantic-scholar', vaultSecret: 'semantic-scholar-key' }] : [])

var secretVariables = [for binding in secretBindings: {
  name: binding.environment
  secretRef: binding.secret
}]

var vaultReferences = [for binding in secretBindings: {
  name: binding.secret
  keyVaultUrl: uri(vaultUri, format('secrets/{0}', binding.vaultSecret))
  identity: identity.id
}]

var releaseVariables = concat(secretVariables, [
  { name: 'AZURE_CLIENT_ID', value: identity.properties.clientId }
  { name: 'AZURE_OPENAI_ENDPOINT', value: azureOpenAiEndpoint }
  { name: 'AZURE_OPENAI_AUDIO_ENDPOINT', value: azureOpenAiAudioEndpoint }
  { name: 'SCHEDULERS_ENABLED', value: stage == 'production' && enableProductionSchedulers ? 'true' : 'false' }
])

resource app 'Microsoft.App/containerApps@2025-07-01' = {
  name: name
  location: location
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identity.id}': {} }
  }
  properties: {
    environmentId: environment.id
    workloadProfileName: 'Consumption'
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: !bootstrap
        allowInsecure: false
        targetPort: bootstrap ? 80 : 8080
        transport: 'auto'
      }
      registries: bootstrap ? [] : [
        {
          server: registry.properties.loginServer
          identity: identity.id
        }
      ]
      secrets: bootstrap ? [] : vaultReferences
    }
    template: {
      containers: [
        {
          name: 'backend'
          image: bootstrap ? 'mcr.microsoft.com/k8se/quickstart:latest' : backendImage
          env: bootstrap ? [] : releaseVariables
          resources: {
            cpu: 1
            memory: '2Gi'
          }
          volumeMounts: bootstrap ? [] : [
            { volumeName: 'data', mountPath: '/mnt/gcs' }
          ]
          probes: bootstrap ? [] : [
            {
              type: 'Readiness'
              httpGet: { path: '/health', port: 8080 }
            }
          ]
        }
      ]
      volumes: bootstrap ? [] : [
        { name: 'data', storageType: 'AzureFile', storageName: storageName }
      ]
      scale: {
        minReplicas: 1
        maxReplicas: 1
      }
    }
  }
}

output appName string = app.name
output appId string = app.id
output outboundIpAddresses array = app.properties.outboundIpAddresses
