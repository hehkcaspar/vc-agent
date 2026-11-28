targetScope = 'resourceGroup'

param postgresName string
@minLength(1)
param allowedIpv4Addresses array

resource postgres 'Microsoft.DBforPostgreSQL/flexibleServers@2024-08-01' existing = {
  name: postgresName
}

resource firewall 'Microsoft.DBforPostgreSQL/flexibleServers/firewallRules@2024-08-01' = [for address in allowedIpv4Addresses: {
  name: format('vc-agent-{0}', replace(address, '.', '-'))
  parent: postgres
  properties: {
    startIpAddress: address
    endIpAddress: address
  }
}]
