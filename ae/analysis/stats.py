"""Aggregate one or more matching, completed client rounds. Phases still need review."""
import argparse
from collections import Counter
import csv
import json
import math
from pathlib import Path
import statistics
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ae.cloud.ops import classify_phase


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def load(path):
    return json.loads(path.read_text())


def utilization(df, count):
    osds = [x for x in df['nodes'] if x['type'] == 'osd']
    require(len(osds) == len({x['id'] for x in osds}) == count and
            all(x['status']=='up' and 0 <= x['kb_used'] <= x['kb'] and x['kb'] > 0
                for x in osds), 'missing, duplicate, down or invalid OSD')
    usage = [100*x['kb_used']/x['kb'] for x in osds]
    require(sum(usage) > 0, 'no occupied bytes')
    return max(usage), 100*(max(usage)/statistics.mean(usage)-1)


def aggregate(clients, direction, seconds):
    require(len({c['version'] for c in clients}) == 1, 'fio versions differ')
    hist = Counter()
    total = 0
    for c in clients:
        jobs = c['fio']['jobs']
        require(len(jobs)==1 and jobs[0]['error']==0, 'one successful fio job required')
        j = jobs[0][direction]
        count = j['total_ios']
        bins = j['clat_ns']['bins']
        require(count > 0 and j['io_bytes']==count*4194304 and
                -1000 <= j['runtime'] - 1000*seconds <= 5000, 'incomplete or unexpected I/O')
        require(all(int(k)>0 and type(v) is int and v>=0 for k,v in bins.items())
                and sum(bins.values()) == count, 'missing completion samples')
        hist.update({int(k):v for k,v in bins.items()})
        total += count
    starts = [c['start'] for c in clients]
    ends = [c['end'] for c in clients]
    require(max(starts)-min(starts)<=0.5 and max(ends)-min(ends)<=1 and
            min(ends)-max(starts)>=seconds-1 and max(ends)-min(starts)<=seconds+5,
            'misaligned client windows')
    cumulative = 0
    for ns in sorted(hist):
        cumulative += hist[ns]
        if cumulative*100 >= total*99:
            return total/(max(ends)-min(starts)), ns/1e6
    raise ValueError('empty histogram')


def measure(path):
    p, done = load(path/'plan.json'), load(path/'finished.json')
    c = p['config']
    clients = [load(path/f'io-{host}.json') for host in c['clients']]
    require(all(r['image'] == p['jobs'][h]['image'] and r['argv']==p['jobs'][h]['argv']
                and r['hashes']==c['libraries'] and abs(r['start']-done['planned_start'])<0.25
                for h,r in zip(c['clients'],clients)), 'unexpected workload or build')
    iops, p99 = aggregate(clients,c['direction'],c['seconds'])
    samples = [load(path/f'sample-{i:04d}.json') for i in range(done['samples'])]
    require(len(samples)>2 and samples[0]['end']<min(x['start'] for x in clients)
            and samples[-1]['start']>max(x['end'] for x in clients) and
            any(max(x['start'] for x in clients)<s['start']<min(x['end'] for x in clients)
                for s in samples), 'missing bracketing or concurrent telemetry')
    usage = [utilization(s['df'],p['osds']) for s in samples]
    versions = [s['pool'].get('pg_weight_versions',[]) for s in samples]
    choices = sorted({v[-1]['hash_func_num'] if v else 0 for v in versions})
    phase = classify_phase(samples, c['mode'])
    return dict(repeat=c['repeat'], mode=c['mode'], direction=c['direction'],
                phase=phase, d_choices='/'.join(map(str,choices)),
                peak_pct=max(x[0] for x in usage), final_imbalance_pct=usage[-1][1],
                wall_iops=iops, pooled_clat_p99_ms=p99), c


def summary(rows):
    result = {}
    for k in ['final_imbalance_pct','wall_iops','pooled_clat_p99_ms']:
        xs = [r[k] for r in rows]
        result[k] = dict(n=len(xs),mean=statistics.mean(xs))
        if len(xs)==10:
            result[k]['ci95_half_width'] = 2.262157*statistics.stdev(xs)/math.sqrt(10)
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('runs',nargs='+',type=Path)
    cli.add_argument('--out',required=True,type=Path)
    a = cli.parse_args()
    rows, configs = zip(*(measure(path) for path in a.runs))
    for c in configs:
        del c['repeat']
    require(all(c==configs[0] for c in configs) and
            len({r['repeat'] for r in rows})==len(rows) and
            len({r['d_choices'] for r in rows})==1,'mixed conditions or duplicate repeat')
    phases = sorted({r['phase'] for r in rows})
    require(len(phases) == 1, f'mixed phases across rounds: {phases}')
    a.out.mkdir(parents=True)
    with (a.out/'rounds.csv').open('x',newline='') as f:
        writer = csv.DictWriter(f,fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    print(json.dumps(dict(phase=phases[0],metrics=summary(rows)),indent=2))


if __name__=='__main__':
    main()
