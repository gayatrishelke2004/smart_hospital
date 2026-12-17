// Deploys the six workbooks (section 7.6) as shared Azure Workbooks bound to the Log Analytics workspace.
param location string = resourceGroup().location
param workspaceResourceId string

var books = [
  { key: '1-platform-service-health', title: 'SH 1 - Platform and Service Health', json: loadTextContent('workbooks/1-platform-service-health.json') }
  { key: '2-api-dependency-performance', title: 'SH 2 - API and Dependency Performance', json: loadTextContent('workbooks/2-api-dependency-performance.json') }
  { key: '3-clinical-operations', title: 'SH 3 - Clinical Operations', json: loadTextContent('workbooks/3-clinical-operations.json') }
  { key: '4-messaging-workflow', title: 'SH 4 - Messaging and Workflow', json: loadTextContent('workbooks/4-messaging-workflow.json') }
  { key: '5-agents-llm', title: 'SH 5 - Agents and LLM', json: loadTextContent('workbooks/5-agents-llm.json') }
  { key: '6-security-audit', title: 'SH 6 - Security and Audit', json: loadTextContent('workbooks/6-security-audit.json') }
]

resource wb 'Microsoft.Insights/workbooks@2022-04-01' = [for b in books: {
  name: guid(resourceGroup().id, b.key)
  location: location
  kind: 'shared'
  properties: {
    displayName: b.title
    category: 'workbook'
    sourceId: workspaceResourceId
    serializedData: replace(b.json, '{workspace}', workspaceResourceId)
  }
}]
