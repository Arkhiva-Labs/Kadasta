// Parent side deliberately exposes no public action/eval API.  The trusted
// host may obtain this actor from the current WindowGlobal and call its fixed
// sendQuery("Kadasta:ObservePage") operation after validating page scope.
export class KadastaObserveParent extends JSWindowActorParent {}
