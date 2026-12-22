// The parent actor intentionally has no generic evaluation or selector API.
// AgentHost addresses a selected worker browser and asks this actor to perform
// one fixed, document-scoped operation.
export class KadastaAgentParent extends JSWindowActorParent {}
