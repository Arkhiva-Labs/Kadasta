// Offline interpretation only. Mirrors pinned aboutMemory.js leaf aggregation.
import fs from 'node:fs';
import path from 'node:path';
const input=path.resolve(process.argv[2]||'');
if(!process.argv[2])throw new Error('usage: node summarize_ciwg_profile.mjs PROFILE_JSON');
const report=JSON.parse(fs.readFileSync(input,'utf8'));
const mib=n=>n===null?null:n/1048576;
function summarize(rows){
 const groups=Map.groupBy(rows,r=>r.process);
 return [...groups].map(([process,all])=>{
  // nsIMemoryReporter::UNITS_BYTES=0, KIND_HEAP=1. Validate observed units/kinds.
  const bytes=all.filter(r=>r.units===0);
  const byPath=new Map();
  for(const row of bytes)byPath.set(row.path,(byPath.get(row.path)||0)+row.amount);
  const explicitRows=bytes.filter(r=>r.path.startsWith('explicit/'));
  const sorted=[...new Set(explicitRows.map(r=>r.path))].sort();
  const prefixConflicts=sorted.filter((p,i)=>i+1<sorted.length&&sorted[i+1].startsWith(p+'/'));
  const heapAllocated=byPath.has('heap-allocated')?byPath.get('heap-allocated'):null;
  const heapReported=explicitRows.filter(r=>r.kind===1).reduce((n,r)=>n+r.amount,0);
  const classified=explicitRows.reduce((n,r)=>n+r.amount,0);
  const hasUnclassified=byPath.has('explicit/heap-unclassified');
  const unclassified=hasUnclassified?byPath.get('explicit/heap-unclassified'):heapAllocated===null?null:heapAllocated-heapReported;
  const explicit=prefixConflicts.length?null:classified+(hasUnclassified?0:unclassified??0);
  const categories=new Map();
  for(const r of explicitRows){const top=r.path.split('/')[1];categories.set(top,(categories.get(top)||0)+r.amount)}
  if(!hasUnclassified&&unclassified!==null)categories.set('heap-unclassified',unclassified);
  // These are explicitly named DOM/layout paths, not an estimate per DOM node.
  const named=(pattern)=>prefixConflicts.length?null:explicitRows.filter(r=>pattern.test(r.path)).reduce((n,r)=>n+r.amount,0);
  return {process,rawRows:all.length,explicitMiB:mib(explicit),heapAllocatedMiB:mib(heapAllocated),heapUnclassifiedMiB:mib(unclassified),
   reportedResidentMiB:mib(byPath.get('resident')??null),reportedUniqueResidentMiB:mib(byPath.get('resident-unique')??null),
   namedDomMiB:mib(named(/\/dom(?:\/|$)/)),namedLayoutMiB:mib(named(/\/layout(?:\/|$)/)),
   prefixConflicts,topExplicitCategoriesMiB:[...categories].map(([name,n])=>({name,MiB:mib(n)})).sort((a,b)=>b.MiB-a.MiB)};
 });
}
const result={source:input,success:report.success,actualRuntime:report.kadastaRuntime,
 phases:report.pages.map(p=>({mode:p.mode,dom:p.dom,os:p.osMemory.snapshot,corpus:p.corpus,reporterCoverage:p.geckoMemory.processLabels,processes:summarize(p.geckoMemory.rows)})),
 note:'Explicit requested/usable allocator attribution and OS USS/private commit are different metrics; summing explicit with resident double-counts. Parent/child raw prefix collisions mark attribution unknown.'};
const output=path.join(path.dirname(input),path.basename(input,'.json')+'-summary.json');
fs.writeFileSync(output,JSON.stringify(result,null,2)+'\n');
console.log(JSON.stringify({output,success:result.success,phases:result.phases.map(p=>({mode:p.mode,USS:p.os.privateResidentMiB,commit:p.os.privateCommitMiB,explicitMiB:p.processes.reduce((n,r)=>n+(r.explicitMiB??0),0),namedDomMiB:p.processes.reduce((n,r)=>n+(r.namedDomMiB??0),0),namedLayoutMiB:p.processes.reduce((n,r)=>n+(r.namedLayoutMiB??0),0)}))},null,2));
