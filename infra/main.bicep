targetScope = 'resourceGroup'

@allowed(['staging', 'production'])
param stage string = 'staging'
param location string = 'centralus'
param postgresAdmin string = 'vcadmin'
@secure()
param postgresPassword string

var suffix = uniqueString(resourceGroup().id, stage)
var name = format('vcagent-{0}', stage)
var shareName = 'vcagent-data'
var acrPullRole = subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '7f951dda-4ed3-4680-a7ca-43fe172d538d')
var vaultReadRole = subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '4633458b-17de-408a-b874-0445c86b69e6')
var smbRole = subscriptionResourceId('Microsoft.Authorization/roleDefinitions', 'a235d3ee-5935-4cfb-8cc5-a3303ad5995e')

resource registry 'Microsoft.ContainerRegistry/registries@2025-11-01' = {
  name: format('vcagent{0}', suffix)
  location: location
  sku: { name: 'Basic' }
  properties: {
    adminUserEnabled: false
    policies: { azureADAuthenticationAsArmPolicy: { status: 'enabled' } }
  }
}

resource vault 'Microsoft.KeyVault/vaults@2024-11-01' = {
  name: format('vcagent-{0}', suffix)
  location: location
  properties: {
    tenantId: tenant().tenantId
    sku: { family: 'A', name: 'standard' }
    enableRbacAuthorization: true
    softDeleteRetentionInDays: 7
  }
}

resource applicationIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: format('{0}-app', name)
  location: location
}

resource registryPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(registry.id, applicationIdentity.id, acrPullRole)
  scope: registry
  properties: {
    principalId: applicationIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: acrPullRole
  }
}

resource vaultRead 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(vault.id, applicationIdentity.id, vaultReadRole)
  scope: vault
  properties: {
    principalId: applicationIdentity.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: vaultReadRole
  }
}

resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: format('{0}-logs', name)
  location: location
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: 30
  }
}

resource environment 'Microsoft.App/managedEnvironments@2026-03-02-preview' = {
  name: format('{0}-env', name)
  location: location
  identity: { type: 'SystemAssigned' }
  properties: {
    appLogsConfiguration: { destination: 'azure-monitor' }
    workloadProfiles: [
      {
        name: 'Consumption'
        workloadProfileType: 'Consumption'
      }
    ]
  }
}

resource diagnostics 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'container-logs'
  scope: environment
  properties: {
    workspaceId: logs.id
    logs: [
      { category: 'ContainerAppConsoleLogs', enabled: true }
      { category: 'ContainerAppSystemLogs', enabled: true }
    ]
  }
}

resource storage 'Microsoft.Storage/storageAccounts@2025-06-01' = {
  name: format('vcagent{0}', suffix)
  location: location
  kind: 'StorageV2'
  sku: { name: 'Standard_LRS' }
  properties: {
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false
    azureFilesIdentityBasedAuthentication: {
      directoryServiceOptions: 'None'
      smbOAuthSettings: { isSmbOAuthEnabled: true }
    }
  }
}

resource files 'Microsoft.Storage/storageAccounts/fileServices@2025-06-01' existing = {
  name: 'default'
  parent: storage
}

resource share 'Microsoft.Storage/storageAccounts/fileServices/shares@2025-06-01' = {
  name: shareName
  parent: files
  properties: {
    enabledProtocols: 'SMB'
    accessTier: 'TransactionOptimized'
  }
}

resource fileShareAccess 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storage.id, environment.id, smbRole)
  scope: storage
  properties: {
    principalId: environment.identity.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: smbRole
  }
}

resource environmentStorage 'Microsoft.App/managedEnvironments/storages@2026-03-02-preview' = {
  name: shareName
  parent: environment
  properties: {
    azureFile: {
      accountName: storage.name
      identity: 'system'
      shareName: share.name
      accessMode: 'ReadWrite'
    }
  }
  dependsOn: [fileShareAccess]
}

resource postgres 'Microsoft.DBforPostgreSQL/flexibleServers@2024-08-01' = {
  name: format('vcagent-{0}', suffix)
  location: location
  sku: {
    name: 'Standard_B1ms'
    tier: 'Burstable'
  }
  properties: {
    version: '16'
    administratorLogin: postgresAdmin
    administratorLoginPassword: postgresPassword
    storage: { storageSizeGB: 32 }
    backup: {
      backupRetentionDays: 14
      geoRedundantBackup: 'Disabled'
    }
    highAvailability: { mode: 'Disabled' }
    network: { publicNetworkAccess: 'Enabled' }
  }
}

resource databases 'Microsoft.DBforPostgreSQL/flexibleServers/databases@2024-08-01' = [for dbName in ['vc_portfolio', 'academic']: {
  name: dbName
  parent: postgres
  properties: {
    charset: 'UTF8'
    collation: 'en_US.utf8'
  }
}]

resource website 'Microsoft.Web/staticSites@2024-11-01' = {
  name: name
  location: location
  sku: {
    name: 'Standard'
    tier: 'Standard'
  }
  properties: {}
}

output registryName string = registry.name
output vaultName string = vault.name
output vaultUri string = vault.properties.vaultUri
output identityName string = applicationIdentity.name
output environmentName string = environment.name
output storageAccountName string = storage.name
output fileShareName string = environmentStorage.name
output postgresName string = postgres.name
output postgresHost string = postgres.properties.fullyQualifiedDomainName
output websiteName string = website.name
