// Offline analysis only. Does not launch or inspect a running browser.
import fs from 'node:fs';
import path from 'node:path';

const dir = path.resolve('artifacts/performance/ram-footprint');
const phases = ['standby', 'active', 'released', 'restarted', 'complete'];
const metrics = ['privateResidentMiB', 'privateCommitMiB', 'summedWorkingSetMiB'];
const median = values => {
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
};
const reports = [];
for (const file of ['cycle-a-v4.json', 'cycle-b-v4.json', 'cycle-a-v5.json', 'cycle-b-v6.json']) {
  const source = path.join(dir, file);
  if (!fs.existsSync(source)) continue;
  const raw = JSON.parse(fs.readFileSync(source, 'utf8'));
  const rows = phases.flatMap(phase => raw.phases[phase] || []);
  const valid = phase => {
    const samples = raw.phases[phase] || [];
    return samples.length === 2 && samples.every(sample => sample.complete && !sample.errors.length && metrics.every(key => Number.isFinite(sample[key])));
  };
  const medians = Object.fromEntries(phases.map(phase => [phase, valid(phase) ? Object.fromEntries(metrics.map(key => [key, median(raw.phases[phase].map(row => row[key]))])) : null]));
  const reductions = [['active', 'released'], ['restarted', 'complete']].map(([from, to]) => ({
    from, to,
    metrics: medians[from] && medians[to] ? Object.fromEntries(metrics.map(key => {
      const delta = medians[from][key] - medians[to][key];
      return [key, { before: medians[from][key], after: medians[to][key], savedMiB: delta, savedPercent: delta / medians[from][key] * 100 }];
    })) : null,
  }));
  reports.push({
    source: file, overallSuccess: raw.success, error: raw.error || null,
    phaseMeasurementsComplete: phases.every(valid), phaseMediansMiB: medians,
    defaultStandby: raw.defaultStandby?.complete ? Object.fromEntries(metrics.map(key => [key, raw.defaultStandby[key]])) : null,
    cycle: raw.cycle || null, sameUserPidThroughoutSamples: rows.length > 0 && new Set(rows.map(row => row.userPid)).size === 1,
    offWorkerJobCountsZero: ['standby', 'released', 'complete'].every(phase => valid(phase) && raw.phases[phase].every(row => row.workerJobProcesses === 0)),
    finalOwnedJobsEmpty: raw.finalOwnedJobsEmpty ?? null,
    storagePersistenceAndIsolation: raw.syntheticStoragePersistenceAndIsolation ?? null,
    syntheticObservations: raw.syntheticObservations || null,
    incompleteSnapshotCount: raw.incompleteSnapshots?.length || 0,
    metadataReadRetries: raw.metadataReadRetries ?? null,
    reductions,
    egoExistingSnapshot: raw.egoExistingSnapshot ? {
      complete: raw.egoExistingSnapshot.complete, processCount: raw.egoExistingSnapshot.processCount,
      ...Object.fromEntries(metrics.map(key => [key, raw.egoExistingSnapshot[key]])),
      scope: raw.egoExistingSnapshot.scope,
    } : null,
  });
}
const analysis = { units: 'MiB', scope: 'Registered process-tree USS, private commit and summed working set. Exploratory short fixed-order sessions; workload unmatched with Ego. Overall/storage failures remain failures.', reports };
fs.writeFileSync(path.join(dir, 'analysis.json'), JSON.stringify(analysis, null, 2) + '\n');
console.log(JSON.stringify(reports.map(({ source, overallSuccess, error, phaseMeasurementsComplete, phaseMediansMiB, finalOwnedJobsEmpty, storagePersistenceAndIsolation }) => ({ source, overallSuccess, error, phaseMeasurementsComplete, phaseMediansMiB, finalOwnedJobsEmpty, storagePersistenceAndIsolation })), null, 2));
