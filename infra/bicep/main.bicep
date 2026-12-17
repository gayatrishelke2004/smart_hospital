// Smart Hospital Platform - Azure foundation (Phase 2). Deploy with infra/scripts/deploy.sh
// Creates: Log Analytics, Application Insights, ACR, Container Apps environment, Service Bus
// (topics, subscriptions, dead-lettering), PostgreSQL Flexible Server (one DB per service),
// Key Vault (RBAC), Storage, Azure OpenAI (chat + embedding), AI Search, API Management,
// one user-assigned managed identity per app with least-privilege role assignments.
targetScope = 'resourceGroup'

@description('Short lowercase prefix for resource names (letters and digits)')
@minLength(3)
@maxLength(10)
param prefix string = 'smarthosp'
param location string = resourceGroup().location
@minLength(8)
param suffix string = uniqueString(resourceGroup().id)
@secure()
param pgAdminPassword string
param pgAdminUser string = 'pgadmin'
param openAiLocation string = location
param chatModel string = 'gpt-4.1-mini'
param chatModelVersion string = '2025-04-14'
param embedModel string = 'text-embedding-3-small'
param embedModelVersion string = '1'
param apimPublisherEmail string = 'platform@citycare.example'
param maxDeliveryCount int = 5

var services = [ 'identity', 'patient', 'doctor-staff', 'appointment', 'emr', 'lab', 'pharmacy', 'billing', 'bed-ward', 'notification' ]
var agentApps = [ 'orchestrator', 'mcp-servers', 'agent-concierge', 'agent-triage', 'agent-clinical-docs', 'agent-lab-results', 'agent-pharmacy-safety', 'agent-billing-insurance', 'agent-operations' ]
var databases = [ 'identity', 'patient', 'doctor_staff', 'appointment', 'emr', 'lab', 'pharmacy', 'billing', 'bed_ward', 'notification', 'orchestrator' ]
var apps = concat(map(services, s => '${s}-service'), agentApps, [ 'api-gateway' ])

// topic -> subscriptions (mirrors common/shcommon/events.py SUBSCRIPTIONS)
var topics = [
  { name: 'patient-events', subs: [ 'billing-service', 'emr-service', 'notification-service' ] }
  { name: 'appointment-events', subs: [ 'notification-service', 'doctor-staff-service', 'emr-service', 'orchestrator' ] }
  { name: 'emr-events', subs: [ 'lab-service', 'pharmacy-service', 'billing-service', 'orchestrator' ] }
  { name: 'lab-events', subs: [ 'emr-service', 'notification-service', 'billing-service', 'orchestrator' ] }
  { name: 'pharmacy-events', subs: [ 'billing-service', 'emr-service', 'notification-service', 'orchestrator' ] }
  { name: 'bed-events', subs: [ 'billing-service', 'emr-service', 'notification-service', 'orchestrator' ] }
  { name: 'billing-events', subs: [ 'notification-service' ] }
  { name: 'notification-events', subs: [ 'notification-service' ] }
]
var topicSubs = flatten(map(topics, t => map(t.subs, s => { topic: t.name, sub: s })))

var roles = {
  acrPull: '7f951dda-4ed3-4680-a7ca-43fe172d538d'
  kvSecretsUser: '4633458b-17de-408a-b874-0445c86b69e6'
  sbSender: '69a216fc-b8fb-44d8-bc22-1f3c2cd27a39'
  sbReceiver: '4f6d3b9b-027b-4f4c-9142-0e5a2a2247e0'
  blobContributor: 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
  openAiUser: '5e0bd9bd-7b93-4f28-af87-19fc36ad61bd'
  searchReader: '1407120a-92aa-4202-b7e9-c0e197c71c8f'
  logAnalyticsReader: '73c42c96-874c-492b-b04d-ab87d138a893'
}

resource law 'Microsoft.OperationalInsights/workspaces@2022-10-01' = {
  name: 'law-${prefix}'
  location: location
  properties: { sku: { name: 'PerGB2018' }, retentionInDays: 30 }  // operational telemetry: 30 days (section 7.12)
}

resource appi 'Microsoft.Insights/components@2020-02-02' = {
  name: 'appi-${prefix}'
  location: location
  kind: 'web'
  properties: { Application_Type: 'web', WorkspaceResourceId: law.id, IngestionMode: 'LogAnalytics' }
}

resource acr 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: 'acr${prefix}${take(suffix, 6)}'
  location: location
  sku: { name: 'Basic' }
  properties: { adminUserEnabled: false }
}

resource cae 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: 'cae-${prefix}'
  location: location
  properties: {
    appLogsConfiguration: { destination: 'log-analytics', logAnalyticsConfiguration: { customerId: law.properties.customerId, sharedKey: law.listKeys().primarySharedKey } }
  }
}

resource sb 'Microsoft.ServiceBus/namespaces@2022-10-01-preview' = {
  name: 'sb-${prefix}-${take(suffix, 6)}'
  location: location
  sku: { name: 'Standard', tier: 'Standard' }
  properties: { disableLocalAuth: true }  // managed identity only
}

resource sbTopics 'Microsoft.ServiceBus/namespaces/topics@2022-10-01-preview' = [for t in topics: {
  parent: sb
  name: t.name
  properties: { defaultMessageTimeToLive: 'P7D', requiresDuplicateDetection: true, duplicateDetectionHistoryTimeWindow: 'PT10M' }
}]

resource sbSubs 'Microsoft.ServiceBus/namespaces/topics/subscriptions@2022-10-01-preview' = [for (ts, i) in topicSubs: {
  name: '${sb.name}/${ts.topic}/${ts.sub}'
  properties: { maxDeliveryCount: maxDeliveryCount, deadLetteringOnMessageExpiration: true, lockDuration: 'PT1M' }
  dependsOn: [ sbTopics ]
}]

resource pg 'Microsoft.DBforPostgreSQL/flexibleServers@2022-12-01' = {
  name: 'pg-${prefix}-${take(suffix, 6)}'
  location: location
  sku: { name: 'Standard_B1ms', tier: 'Burstable' }
  properties: {
    version: '16'
    administratorLogin: pgAdminUser
    administratorLoginPassword: pgAdminPassword
    storage: { storageSizeGB: 32 }
    backup: { backupRetentionDays: 7, geoRedundantBackup: 'Disabled' }
    highAvailability: { mode: 'Disabled' }
  }
}

resource pgFwAzure 'Microsoft.DBforPostgreSQL/flexibleServers/firewallRules@2022-12-01' = {
  parent: pg
  name: 'AllowAzureServices'  // stretch goal: private endpoint + VNet-integrated environment instead
  properties: { startIpAddress: '0.0.0.0', endIpAddress: '0.0.0.0' }
}

resource pgDbs 'Microsoft.DBforPostgreSQL/flexibleServers/databases@2022-12-01' = [for d in databases: {
  parent: pg
  name: d
  properties: { charset: 'UTF8', collation: 'en_US.utf8' }
}]

resource kv 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: 'kv-${prefix}-${take(suffix, 6)}'
  location: location
  properties: {
    tenantId: subscription().tenantId
    sku: { family: 'A', name: 'standard' }
    enableRbacAuthorization: true
    enableSoftDelete: true
    softDeleteRetentionInDays: 7
  }
}

resource st 'Microsoft.Storage/storageAccounts@2023-01-01' = {
  name: 'st${prefix}${take(suffix, 8)}'
  location: location
  sku: { name: 'Standard_LRS' }
  kind: 'StorageV2'
  properties: { allowBlobPublicAccess: false, minimumTlsVersion: 'TLS1_2', allowSharedKeyAccess: false }
}

resource invoices 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-01-01' = {
  name: '${st.name}/default/invoices'
}

resource aoai 'Microsoft.CognitiveServices/accounts@2023-05-01' = {
  name: 'aoai-${prefix}-${take(suffix, 6)}'
  location: openAiLocation
  kind: 'OpenAI'
  sku: { name: 'S0' }
  properties: { customSubDomainName: 'aoai-${prefix}-${take(suffix, 6)}', disableLocalAuth: true, publicNetworkAccess: 'Enabled' }
}

resource chat 'Microsoft.CognitiveServices/accounts/deployments@2023-05-01' = {
  parent: aoai
  name: chatModel
  sku: { name: 'GlobalStandard', capacity: 30 }
  properties: { model: { format: 'OpenAI', name: chatModel, version: chatModelVersion } }
}

resource embed 'Microsoft.CognitiveServices/accounts/deployments@2023-05-01' = {
  parent: aoai
  name: embedModel
  sku: { name: 'Standard', capacity: 30 }
  properties: { model: { format: 'OpenAI', name: embedModel, version: embedModelVersion } }
  dependsOn: [ chat ]
}

resource search 'Microsoft.Search/searchServices@2023-11-01' = {
  name: 'srch-${prefix}-${take(suffix, 6)}'
  location: location
  sku: { name: 'basic' }
  properties: { authOptions: { aadOrApiKey: { aadAuthFailureMode: 'http401WithBearerChallenge' } }, disableLocalAuth: false }
}

resource apim 'Microsoft.ApiManagement/service@2023-05-01-preview' = {
  name: 'apim-${prefix}-${take(suffix, 6)}'
  location: location
  sku: { name: 'Consumption', capacity: 0 }
  identity: { type: 'SystemAssigned' }
  properties: { publisherEmail: apimPublisherEmail, publisherName: 'CityCare (fictional)' }
}

resource ids 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = [for a in apps: {
  name: 'id-${a}'
  location: location
}]

// ---- least-privilege role assignments ----
resource raAcr 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for (a, i) in apps: {
  name: guid(acr.id, a, roles.acrPull)
  scope: acr
  properties: { roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.acrPull), principalId: ids[i].properties.principalId, principalType: 'ServicePrincipal' }
}]
resource raKv 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for (a, i) in apps: {
  name: guid(kv.id, a, roles.kvSecretsUser)
  scope: kv
  properties: { roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.kvSecretsUser), principalId: ids[i].properties.principalId, principalType: 'ServicePrincipal' }
}]
resource raSbSend 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for (a, i) in apps: {
  name: guid(sb.id, a, roles.sbSender)
  scope: sb
  properties: { roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.sbSender), principalId: ids[i].properties.principalId, principalType: 'ServicePrincipal' }
}]
resource raSbRecv 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for (a, i) in apps: {
  name: guid(sb.id, a, roles.sbReceiver)
  scope: sb
  properties: { roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.sbReceiver), principalId: ids[i].properties.principalId, principalType: 'ServicePrincipal' }
}]
resource raBlob 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(st.id, 'billing-service', roles.blobContributor)
  scope: st
  properties: { roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.blobContributor), principalId: ids[indexOf(apps, 'billing-service')].properties.principalId, principalType: 'ServicePrincipal' }
}
resource raAoai 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for a in agentApps: {
  name: guid(aoai.id, a, roles.openAiUser)
  scope: aoai
  properties: { roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.openAiUser), principalId: ids[indexOf(apps, a)].properties.principalId, principalType: 'ServicePrincipal' }
}]
resource raSearch 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for a in agentApps: {
  name: guid(search.id, a, roles.searchReader)
  scope: search
  properties: { roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.searchReader), principalId: ids[indexOf(apps, a)].properties.principalId, principalType: 'ServicePrincipal' }
}]
resource raLaw 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(law.id, 'mcp-servers', roles.logAnalyticsReader)
  scope: law
  properties: { roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.logAnalyticsReader), principalId: ids[indexOf(apps, 'mcp-servers')].properties.principalId, principalType: 'ServicePrincipal' }
}

output acrName string = acr.name
output acrLoginServer string = acr.properties.loginServer
output environmentName string = cae.name
output environmentId string = cae.id
output keyVaultName string = kv.name
output keyVaultUri string = kv.properties.vaultUri
output serviceBusNamespace string = '${sb.name}.servicebus.windows.net'
output postgresHost string = pg.properties.fullyQualifiedDomainName
output appInsightsConnectionString string = appi.properties.ConnectionString
output appInsightsId string = appi.id
output logAnalyticsWorkspaceId string = law.properties.customerId
output logAnalyticsResourceId string = law.id
output openAiEndpoint string = aoai.properties.endpoint
output searchEndpoint string = 'https://${search.name}.search.windows.net'
output storageAccount string = st.name
output apimName string = apim.name
output identityIds array = [for (a, i) in apps: { app: a, id: ids[i].id, clientId: ids[i].properties.clientId }]
