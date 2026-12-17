// Container Apps for every service, agent and the gateway backend (Phase 10).
// Internal ingress everywhere except api-gateway (the backend of API Management, restricted to APIM's IPs).
targetScope = 'resourceGroup'

param location string = resourceGroup().location
param environmentId string
param acrLoginServer string
param imageTag string
param keyVaultUri string
param serviceBusNamespace string
param identityIds array            // [{app, id, clientId}] from main.bicep
param openAiEndpoint string
param searchEndpoint string
param storageAccount string
param logAnalyticsWorkspaceId string
param apimOutboundIps array = []   // e.g. ['20.1.2.3/32']; empty = allow all (lab only)
param chatDeployment string = 'gpt-4.1-mini'
param embedDeployment string = 'text-embedding-3-small'

var services = [
  { name: 'identity-service', image: 'identity', db: true, minReplicas: 1, maxReplicas: 3 }
  { name: 'patient-service', image: 'patient', db: true, minReplicas: 1, maxReplicas: 3 }
  { name: 'doctor-staff-service', image: 'doctor_staff', db: true, minReplicas: 1, maxReplicas: 3 }
  { name: 'appointment-service', image: 'appointment', db: true, minReplicas: 1, maxReplicas: 5 }
  { name: 'emr-service', image: 'emr', db: true, minReplicas: 1, maxReplicas: 3 }
  { name: 'lab-service', image: 'lab', db: true, minReplicas: 1, maxReplicas: 3 }
  { name: 'pharmacy-service', image: 'pharmacy', db: true, minReplicas: 1, maxReplicas: 3 }
  { name: 'billing-service', image: 'billing', db: true, minReplicas: 1, maxReplicas: 3 }
  { name: 'bed-ward-service', image: 'bed_ward', db: true, minReplicas: 1, maxReplicas: 3 }
  { name: 'notification-service', image: 'notification', db: true, minReplicas: 1, maxReplicas: 5 }
]
var agents = [
  { name: 'orchestrator', module: 'agents.orchestrator.app:app', db: true, maxReplicas: 5 }
  { name: 'mcp-servers', module: 'agents.mcp_servers.servers:app', db: false, maxReplicas: 5 }
  { name: 'agent-concierge', module: 'agents.concierge.app:app', db: false, maxReplicas: 5 }
  { name: 'agent-triage', module: 'agents.triage.app:app', db: false, maxReplicas: 3 }
  { name: 'agent-clinical-docs', module: 'agents.clinical_docs.app:app', db: false, maxReplicas: 3 }
  { name: 'agent-lab-results', module: 'agents.lab_results.app:app', db: false, maxReplicas: 3 }
  { name: 'agent-pharmacy-safety', module: 'agents.pharmacy_safety.app:app', db: false, maxReplicas: 3 }
  { name: 'agent-billing-insurance', module: 'agents.billing_insurance.app:app', db: false, maxReplicas: 3 }
  { name: 'agent-operations', module: 'agents.operations.app:app', db: false, maxReplicas: 2 }
]

func identityOf(ids array, app string) object => filter(ids, x => x.app == app)[0]

// Key Vault references resolved with the app's own managed identity
func kvSecrets(kvUri string, identity string) array => [
  { name: 'appinsights-cs', keyVaultUrl: '${kvUri}secrets/appinsights-cs', identity: identity }
  { name: 'jwt-secret', keyVaultUrl: '${kvUri}secrets/jwt-secret', identity: identity }
  { name: 'patient-ref-hmac-key', keyVaultUrl: '${kvUri}secrets/patient-ref-hmac-key', identity: identity }
]
var commonEnv = [
  { name: 'BUS_BACKEND', value: 'servicebus' }
  { name: 'SERVICEBUS_NAMESPACE', value: serviceBusNamespace }
  { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', secretRef: 'appinsights-cs' }
  { name: 'JWT_SECRET', secretRef: 'jwt-secret' }
  { name: 'PATIENT_REF_HMAC_KEY', secretRef: 'patient-ref-hmac-key' }
  { name: 'ENVIRONMENT', value: 'azure' }
]
var serviceOnlyEnv = [
  { name: 'AUTO_CREATE_SCHEMA', value: 'false' }   // service schemas: Alembic migrations as a pipeline step (Container Apps job)
]
var agentEnv = [
  { name: 'AOAI_ENDPOINT', value: openAiEndpoint }
  { name: 'CHAT_DEPLOYMENT', value: chatDeployment }
  { name: 'EMBED_DEPLOYMENT', value: embedDeployment }
  { name: 'SEARCH_ENDPOINT', value: searchEndpoint }
  { name: 'SEARCH_INDEX', value: 'hospital-knowledge' }
  { name: 'AGENT_TOOLS', value: 'mcp' }
  { name: 'MAX_TOKENS_PER_REQUEST', value: '800' }
  { name: 'DAILY_TOKEN_BUDGET', value: '200000' }
  { name: 'APPROVAL_TIMEOUT_MIN', value: '60' }
  { name: 'LOG_ANALYTICS_WORKSPACE_ID', value: logAnalyticsWorkspaceId }
  { name: 'A2A_CONCIERGE_URL', value: 'http://agent-concierge/' }
  { name: 'A2A_TRIAGE_URL', value: 'http://agent-triage/' }
  { name: 'A2A_CLINICAL_DOCS_URL', value: 'http://agent-clinical-docs/' }
  { name: 'A2A_LAB_RESULTS_URL', value: 'http://agent-lab-results/' }
  { name: 'A2A_PHARMACY_SAFETY_URL', value: 'http://agent-pharmacy-safety/' }
  { name: 'A2A_BILLING_INSURANCE_URL', value: 'http://agent-billing-insurance/' }
  { name: 'A2A_OPERATIONS_URL', value: 'http://agent-operations/' }
  { name: 'MCP_APPOINTMENT_URL', value: 'http://mcp-servers/appointment/mcp' }
  { name: 'MCP_PATIENT_URL', value: 'http://mcp-servers/patient/mcp' }
  { name: 'MCP_EMR_URL', value: 'http://mcp-servers/emr/mcp' }
  { name: 'MCP_LAB_URL', value: 'http://mcp-servers/lab/mcp' }
  { name: 'MCP_PHARMACY_URL', value: 'http://mcp-servers/pharmacy/mcp' }
  { name: 'MCP_BILLING_URL', value: 'http://mcp-servers/billing/mcp' }
  { name: 'MCP_OPERATIONS_URL', value: 'http://mcp-servers/operations/mcp' }
  { name: 'MCP_ALLOWED_HOSTS', value: 'mcp-servers,mcp-servers:*' }   // agents call http://mcp-servers/... inside the environment
  { name: 'AUTO_CREATE_SCHEMA', value: 'true' }   // orchestrator tables are created at start-up (no Alembic for the agent image)
]
// internal service URLs (Container Apps internal DNS, port 80 -> targetPort 8000)
var serviceUrls = [for s in services: { name: '${toUpper(replace(replace(s.name, '-service', ''), '-', '_'))}_SERVICE_URL', value: 'http://${s.name}' }]

var probes = [
  { type: 'Liveness', httpGet: { path: '/health', port: 8000 }, periodSeconds: 15, failureThreshold: 3 }
  { type: 'Readiness', httpGet: { path: '/ready', port: 8000 }, periodSeconds: 10, failureThreshold: 3 }
]

resource svcApps 'Microsoft.App/containerApps@2024-10-02-preview' = [for s in services: {
  name: s.name
  location: location
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${identityOf(identityIds, s.name).id}': {} } }
  properties: {
    environmentId: environmentId
    configuration: {
      activeRevisionsMode: 'Multiple'   // deploy a new revision, smoke test, then shift traffic
      ingress: { external: false, targetPort: 8000, transport: 'http' }
      registries: [ { server: acrLoginServer, identity: identityOf(identityIds, s.name).id } ]
      secrets: concat(kvSecrets(keyVaultUri, identityOf(identityIds, s.name).id), [ { name: 'database-url', keyVaultUrl: '${keyVaultUri}secrets/${replace(s.image, '_', '-')}-db-url', identity: identityOf(identityIds, s.name).id } ])
    }
    template: {
      containers: [ {
        name: s.name
        image: '${acrLoginServer}/${s.image}:${imageTag}'
        resources: { cpu: json('0.5'), memory: '1Gi' }
        env: concat(commonEnv, serviceOnlyEnv, serviceUrls, [
          { name: 'SERVICE_NAME', value: s.name }
          { name: 'DATABASE_URL', secretRef: 'database-url' }
          { name: 'AZURE_CLIENT_ID', value: identityOf(identityIds, s.name).clientId }
          { name: 'AZURE_STORAGE_ACCOUNT', value: s.name == 'billing-service' ? storageAccount : '' }
        ])
        probes: probes
      } ]
      scale: {
        minReplicas: s.minReplicas
        maxReplicas: s.maxReplicas
        // HTTP concurrency for every API; Service Bus backlog for the main consumer (notification-service)
        rules: s.name == 'notification-service' ? [
          { name: 'http', http: { metadata: { concurrentRequests: '50' } } }
          {
            name: 'servicebus-backlog'
            custom: {
              type: 'azure-servicebus'
              identity: identityOf(identityIds, s.name).id
              metadata: { namespace: split(serviceBusNamespace, '.')[0], topicName: 'appointment-events', subscriptionName: 'notification-service', messageCount: '50' }
            }
          }
        ] : [
          { name: 'http', http: { metadata: { concurrentRequests: '50' } } }
        ]
      }
    }
  }
}]

resource agentApps 'Microsoft.App/containerApps@2024-10-02-preview' = [for a in agents: {
  name: a.name
  location: location
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${identityOf(identityIds, a.name).id}': {} } }
  properties: {
    environmentId: environmentId
    configuration: {
      activeRevisionsMode: 'Multiple'
      ingress: { external: false, targetPort: 8000, transport: 'http' }
      registries: [ { server: acrLoginServer, identity: identityOf(identityIds, a.name).id } ]
      secrets: concat(kvSecrets(keyVaultUri, identityOf(identityIds, a.name).id), a.db ? [ { name: 'database-url', keyVaultUrl: '${keyVaultUri}secrets/orchestrator-db-url', identity: identityOf(identityIds, a.name).id } ] : [])
    }
    template: {
      containers: [ {
        name: a.name
        image: '${acrLoginServer}/agents:${imageTag}'
        resources: { cpu: json('0.5'), memory: '1Gi' }
        env: concat(commonEnv, serviceUrls, agentEnv, [
          { name: 'SERVICE_NAME', value: a.name }
          { name: 'APP_MODULE', value: a.module }
          { name: 'A2A_PUBLIC_URL', value: 'http://${a.name}/' }
          { name: 'AZURE_CLIENT_ID', value: identityOf(identityIds, a.name).clientId }
        ], a.db ? [ { name: 'DATABASE_URL', secretRef: 'database-url' } ] : [])
        probes: [ { type: 'Liveness', httpGet: { path: '/health', port: 8000 }, periodSeconds: 15 } ]
      } ]
      scale: { minReplicas: 1, maxReplicas: a.maxReplicas, rules: [ { name: 'http', http: { metadata: { concurrentRequests: '20' } } } ] }
    }
  }
}]

resource gateway 'Microsoft.App/containerApps@2024-10-02-preview' = {
  name: 'api-gateway'
  location: location
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${identityOf(identityIds, 'api-gateway').id}': {} } }
  properties: {
    environmentId: environmentId
    configuration: {
      activeRevisionsMode: 'Multiple'
      ingress: {
        external: true   // the only externally reachable app; fronted by API Management
        targetPort: 8000
        ipSecurityRestrictions: [for (ip, i) in apimOutboundIps: { name: 'apim-${i}', action: 'Allow', ipAddressRange: ip }]
      }
      registries: [ { server: acrLoginServer, identity: identityOf(identityIds, 'api-gateway').id } ]
      secrets: kvSecrets(keyVaultUri, identityOf(identityIds, 'api-gateway').id)
    }
    template: {
      containers: [ {
        name: 'api-gateway'
        image: '${acrLoginServer}/gateway:${imageTag}'
        resources: { cpu: json('0.5'), memory: '1Gi' }
        env: concat(commonEnv, serviceUrls, [
          { name: 'SERVICE_NAME', value: 'api-gateway' }
          { name: 'ORCHESTRATOR_SERVICE_URL', value: 'http://orchestrator' }
          { name: 'AZURE_CLIENT_ID', value: identityOf(identityIds, 'api-gateway').clientId }
        ])
        probes: [ { type: 'Liveness', httpGet: { path: '/health', port: 8000 }, periodSeconds: 15 } ]
      } ]
      scale: { minReplicas: 1, maxReplicas: 5, rules: [ { name: 'http', http: { metadata: { concurrentRequests: '100' } } } ] }
    }
  }
}

output gatewayFqdn string = gateway.properties.configuration.ingress.fqdn
