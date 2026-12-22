"""Reviewed sequential pipeline: profile -> correctness tests -> CIWG matrix.

No build or application modification. Exact executables are recorded in manifest.
"""
from __future__ import annotations
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import random
import statistics
import subprocess
import sys
import time
import traceback

import psutil

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / 'artifacts/performance/ciwg'
BACKENDS = ('owned', 'aos', 'ciwg')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def native_run(arguments, timeout, stdout_path, stderr_path, sample=False):
    started = time.monotonic()
    samples, errors = [], []
    with stdout_path.open('xb') as stdout, stderr_path.open('xb') as stderr:
        process = subprocess.Popen(arguments, cwd=ROOT, stdout=stdout, stderr=stderr,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        owned = psutil.Process(process.pid)
        created = owned.create_time()
        try:
            while process.poll() is None:
                if time.monotonic()-started > timeout:
                    raise TimeoutError('native subprocess deadline')
                if sample:
                    try:
                        if psutil.Process(process.pid).create_time() != created:
                            raise RuntimeError('PID identity changed')
                        basic, full = owned.memory_info(), owned.memory_full_info()
                        samples.append({'atSeconds': time.monotonic()-started,
                                        'privateResidentBytes': full.uss, 'privateCommitBytes': basic.private,
                                        'workingSetBytes': basic.rss})
                    except psutil.NoSuchProcess:
                        break
                    except psutil.Error as error:
                        errors.append(str(error))
                time.sleep(.01)
            process.wait(timeout=2)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=2)
    return {'pid': process.pid, 'created': created, 'exitCode': process.returncode,
            'elapsedSeconds': time.monotonic()-started, 'samples': samples, 'samplingErrors': errors,
            'stdout': str(stdout_path), 'stderr': str(stderr_path),
            'observedPeak': {key: max(row[key] for row in samples) if samples else None
                             for key in ('privateResidentBytes', 'privateCommitBytes', 'workingSetBytes')}}


def summarize(rows):
    groups = {}
    for row in rows:
        value = row['result']
        key = (value['corpus'],value['nodes'],value['backend'])
        groups.setdefault(key,[]).append(value)
    summary = []
    metrics = ('requested_live_bytes','construction_peak_bytes','read_peak_bytes','live_mutated_bytes',
               'mutation_peak_bytes','compaction_peak_bytes','live_compacted_bytes','read_p95_ns',
               'digest_p95_ns','hot_digest_p95_ns','mutation_p95_ns','compaction_p95_ns','build_ns')
    for (corpus,nodes,backend), values in groups.items():
        summary.append({'corpus':corpus,'nodes':nodes,'backend':backend,'freshProcesses':len(values),
                        'medians':{m:statistics.median(v[m] for v in values) for m in metrics},
                        'ranges':{m:[min(v[m] for v in values),max(v[m] for v in values)] for m in metrics}})
    comparisons=[]
    for corpus,nodes in sorted({(r['corpus'],r['nodes']) for r in summary}):
        cases={r['backend']:r['medians'] for r in summary if r['corpus']==corpus and r['nodes']==nodes}
        candidate, baseline=cases['ciwg'],cases['aos']
        savings=1-candidate['requested_live_bytes']/baseline['requested_live_bytes']
        latency=max(candidate['digest_p95_ns']/baseline['digest_p95_ns'], candidate['hot_digest_p95_ns']/baseline['hot_digest_p95_ns'])-1
        comparisons.append({'corpus':corpus,'nodes':nodes,'primaryBaseline':'aos',
                            'liveHeapSavingFraction':savings,'readP95RegressionFraction':latency,
                            'memoryGateMet':savings>=.20,'latencyGateMet':latency<=.05,
                            'candidateBytesVersusOwned':candidate['requested_live_bytes']/cases['owned']['requested_live_bytes']})
    actual=[r for r in comparisons if r['corpus'] in ('article-table','unique-mutation')]
    return {'groups':summary,'comparisons':comparisons,
            'proposedRepresentationGateMet':len(actual)==2 and all(r['memoryGateMet'] and r['latencyGateMet'] for r in actual),
            'wholeBrowserSavingDemonstrated':False,
            'limitations':['Exploratory: three fresh process repetitions per case, not three independent websites.',
                          'Requested Rust heap excludes allocator metadata, stack/code and allocator-internal realloc peaks.',
                          'OS observed peaks are coarse samples including construction, not exact live representation bytes.',
                          'Snapshots preserve element/text topology and text values; they do not implement a live Gecko DOM.',
                          'No engine integration, attribute/event/style/JS implementation or whole-browser CIWG A/B exists.']}


def run(run_id, manifest_path, stage, profile_run=None, runtime_source=None):
    if not run_id.isascii() or not run_id.replace('-','').replace('_','').isalnum() or len(run_id)>48:
        raise ValueError('invalid run identifier')
    output=OUTPUT/run_id
    output.mkdir(parents=True,exist_ok=True)
    result_path=output/f'{stage}.json'
    if result_path.exists():
        raise FileExistsError('Refusing to overwrite '+str(result_path))
    report={'schema':'kadasta.ciwg-pipeline/1','run':run_id,'stage':stage,'success':False,'rows':[],'tests':[],'errors':[]}
    started=time.monotonic()
    try:
        manifest=json.loads(manifest_path.read_text(encoding='utf-8-sig'))
        # Fail before any launch if executable input drifted since preparation.
        for item in manifest['executables']:
            if digest(Path(item['path']))!=item['sha256']:
                raise RuntimeError('Executable changed after preparation: '+item['path'])
        if stage=='profile':
            profile_spec=importlib.util.spec_from_file_location('ciwg_profile',ROOT/'tests/performance/ciwg_profile.py')
            profile=importlib.util.module_from_spec(profile_spec)
            profile_spec.loader.exec_module(profile)
            report['profile']=profile.run(run_id,runtime_source=runtime_source)
            report['success']=report['profile']['success']
            return report
        profile_run=profile_run or run_id
        if not profile_run.isascii() or not profile_run.replace('-','').replace('_','').isalnum() or len(profile_run)>48:
            raise ValueError('invalid profile run identifier')
        profile_path=ROOT/'artifacts/performance/ciwg-profile'/f'{profile_run}.json'
        report['profile']=json.loads(profile_path.read_text(encoding='utf-8'))
        report['profileArtifact']={'path':str(profile_path),'sha256':digest(profile_path)}
        if not report['profile']['success']:
            raise RuntimeError('Memory profile failed; prototype execution skipped')
        test_deadline=time.monotonic()+20
        for index,target in enumerate(manifest['testExecutables']):
            result=native_run([target,'--test-threads=1'],min(10,test_deadline-time.monotonic()),output/f'test-{index}.stdout.log',output/f'test-{index}.stderr.log')
            report['tests'].append(result)
            if result['exitCode']:
                raise RuntimeError('Prototype correctness tests failed; benchmarks skipped')
        cases=[{'corpus':shape,'nodes':n} for shape in ('repeated','unique') for n in (1000,10000)]
        for phase in report['profile']['pages']:
            if phase['mode']!='blank':
                item=phase['corpus']
                path=Path(item['path']).resolve()
                if ROOT/'work/ciwg-profile' not in path.parents:
                    raise RuntimeError('Unexpected generated corpus location')
                cases.append({'corpus':phase['mode'],'nodes':item['nodes'],'path':str(path),'sha256':digest(path)})
        if len(cases)!=6:
            raise RuntimeError('Missing generated fixture corpora')
        report['corpora']=cases
        jobs=[(case,backend,repetition) for case in cases for repetition in range(3) for backend in BACKENDS]
        random.Random(20261023).shuffle(jobs)
        bench_started=time.monotonic()
        for index,(case,backend,repetition) in enumerate(jobs):
            if time.monotonic()-bench_started>60:
                raise TimeoutError('benchmark matrix exceeds60seconds')
            command=[manifest['benchmarkExecutable'],f'--backend={backend}',f"--corpus={case['corpus']}",
                     f"--nodes={case['nodes']}",'--iterations=64','--hold-ms=80']
            if 'path' in case:
                command.append('--corpus-file='+case['path'])
            native=native_run(command,min(6,60-(time.monotonic()-bench_started)),output/f'bench-{index}.stdout.json',output/f'bench-{index}.stderr.log',sample=True)
            row={'order':index,'repetition':repetition,'case':case,'native':native}
            report['rows'].append(row)
            if native['exitCode']:
                raise RuntimeError(f'benchmark failed case{case} backend{backend}; raw failure retained')
            row['result']=json.loads(Path(native['stdout']).read_text(encoding='utf-8'))
            value=row['result']
            if value['nodes']!=case['nodes'] or value['backend']!=backend or value['remaining_after_drop_bytes']!=0:
                raise RuntimeError('Incorrect case metadata or retained allocation after drop')
            result_path.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
        for case in cases:
            same=[r['result'] for r in report['rows'] if r['case']==case]
            for key in ('initial_digest','mutated_digest'):
                if len({r[key] for r in same})!=1:
                    raise RuntimeError(f'Semantic differential failure: {case} {key}')
        report['analysis']=summarize(report['rows'])
        report['success']=True
    except Exception as error:
        report['errors'].append(f'{type(error).__name__}: {error}')
        report['traceback']=traceback.format_exc(limit=5)
    finally:
        report['elapsedSeconds']=time.monotonic()-started
        report['success']=report['success'] and report['elapsedSeconds']<60
        result_path.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--run',required=True)
    parser.add_argument('--manifest',type=Path,required=True)
    parser.add_argument('--stage',choices=('profile','benchmark'),required=True)
    parser.add_argument('--profile-run')
    parser.add_argument('--runtime-source',type=Path)
    arguments=parser.parse_args()
    result=run(arguments.run,arguments.manifest,arguments.stage,arguments.profile_run,arguments.runtime_source)
    print(json.dumps({'success':result['success'],'rows':len(result['rows']),'errors':result['errors'],
                      'report':str(OUTPUT/arguments.run/f'{arguments.stage}.json')}))
    sys.exit(0 if result['success'] else 1)
