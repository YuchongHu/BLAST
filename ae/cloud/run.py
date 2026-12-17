"""Plan by default. SSH operations require --execute and a new output directory."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import shlex
import subprocess
import time
import uuid


def require(cond, message):
    if not cond:
        raise ValueError(message)


def template(hosts, clients):
    return dict(storage=[f'ae-s{i:02d}' for i in range(hosts)],
                clients=[f'ae-c{i:02d}' for i in range(clients)],
                prefix='/opt/blast-ae', fsid='', libraries={'librados': '', 'librbd': ''},
                tag='trial', layout='rep3', pgs={8: 1024, 12: 1024, 16: 2048}.get(hosts, 128),
                mode='auto', seconds=60, direction='read', repeat=1)


def plan(c):
    require(c.keys() == template(8, 4).keys(), 'unexpected inventory keys')
    hosts, clients = c['storage'], c['clients']
    nodes = hosts + clients
    require(3 <= len(hosts) <= 64 and 1 <= len(clients) <= 4, 'unsupported host count')
    require(len(set(nodes)) == len(nodes) and all(re.fullmatch('[a-zA-Z][a-zA-Z0-9-]{0,48}', x)
            for x in nodes), 'use distinct SSH aliases only')
    require(c['layout'] in ('rep3', 'ec42') and (len(hosts) >= 6 or c['layout']=='rep3'),
            'insufficient EC failure domains')
    require(c['mode'] in ('auto', 'off', 'on') and c['direction'] in ('read', 'write'),
            'unsupported mode')
    require(c['prefix'] == '/opt/blast-ae' and re.fullmatch('[a-z][a-z0-9-]{0,23}', c['tag']),
            'prefix or tag')
    require(all(type(c[k]) is int for k in ('seconds', 'pgs', 'repeat')) and
            10 <= c['seconds'] <= 3600 and 1 <= c['pgs'] <= 65536 and c['repeat'] > 0,
            'bad duration, PG count or repeat')
    require(set(c['libraries']) == {'librados', 'librbd'} and all(
        re.fullmatch('([a-f0-9]{64})?', s) for s in c['libraries'].values()), 'bad digest')
    if c['fsid']:
        require(str(uuid.UUID(c['fsid'])) == c['fsid'], 'invalid FSID')
    tag = 'ae-' + c['tag']
    base = dict(prefix=c['prefix'], fsid=c['fsid'], meta=tag+'-meta', data=tag+'-data',
                libraries=c['libraries'], seconds=c['seconds'])
    tasks = {}
    for i, host in enumerate(clients):
        image = f'{tag}-scratch-{i}'
        argv = ['fio', '--name=blast', '--ioengine=rbd', '--pool='+base['meta'],
                '--rbdname='+image, '--rw=rand'+c['direction'], '--bs=4M', '--iodepth=128',
                '--numjobs=1', '--time_based=1', '--runtime='+str(c['seconds']),
                '--randseed='+str(1000*c['repeat']+i), '--random_distribution=random',
                '--clat_percentiles=1', '--percentile_list=99', '--output-format=json+']
        if c['direction'] == 'read':
            argv.append('--readonly')
        tasks[host] = dict(base, role='client', image=image, argv=argv)
    return dict(config=c, osds=len(hosts)*4, coordinator=hosts[0], jobs=tasks, base=base)


def remote(host, payload):
    worker = Path(__file__).with_name('node.py').read_text()
    cmd = ['ssh', '-oBatchMode=yes', '-oStrictHostKeyChecking=yes', '-oConnectTimeout=10',
           '-oForwardAgent=no', '-T', host, 'python3 -IB - '+shlex.quote(json.dumps(payload))]
    return json.loads(subprocess.check_output(cmd, input=worker, text=True,
                                              timeout=payload.get('seconds', 0)+240))


def save(path, obj):
    with path.open('x') as fp:
        json.dump(obj, fp, indent=2)


def collect(p, op, out):
    c = p['config']
    if op != 'survey':
        require(c['fsid'] and all(c['libraries'].values()), 'pin FSID and both digests')
    out.mkdir(mode=0o700, parents=True)
    save(out/'plan.json', p)

    def batch(action, at=None):
        jobs = dict(p['jobs'])
        if action == 'survey':
            jobs.update({h: {'role':'storage'} for h in c['storage']})
        def call(h):
            result = remote(h, dict(jobs[h], op=action, at=at))
            save(out/f'{action}-{h}.json', result)
            return result
        with ThreadPoolExecutor(max_workers=min(16, len(jobs))) as pool:
            return list(pool.map(call, jobs))

    def sample(i):
        s = remote(p['coordinator'], dict(p['base'], op='sample'))
        save(out/f'sample-{i:04d}.json', s)
        pool = s['pool']
        require(pool['pg_num'] == c['pgs'] and pool['size'] == (3 if c['layout']=='rep3' else 6)
                and pool['type'] == (1 if c['layout']=='rep3' else 3), 'pool mismatch')
        require(bool(pool.get('pg_weight_versions')) == (c['mode']=='auto'), 'weight mismatch')
        osds = [x for x in s['df']['nodes'] if x.get('type') == 'osd']
        require(len(osds) == p['osds'] and all(x['status']=='up' and x['kb'] > 0 for x in osds),
                'OSD count or state mismatch')
        if c['mode'] != 'on':
            require(not s['balancer']['active'], 'disable balancer for this arm')
        return s

    if op == 'survey':
        batch(op)
        return
    checks = batch('check')
    require(len(set((r['size'], r['version']) for r in checks)) == 1, 'client mismatch')
    first = sample(0)
    if op == 'check':
        return
    if c['direction'] == 'write':
        require(all(x['utilization'] < 85 for x in first['df']['nodes'] if x.get('type')=='osd'),
                'write refused at or above 85%')
    at = int(time.time())+20
    i = 1
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(batch, 'io', at)
        while not result.done():
            sample(i)
            i += 1
            time.sleep(3)
        result.result()
    sample(i)
    save(out/'finished.json', dict(planned_start=at, samples=i+1, phase='unverified'))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('action', choices=['template','plan','survey','check','io'])
    cli.add_argument('inventory', type=Path, nargs='?')
    cli.add_argument('--hosts', type=int, choices=[3,8,12,16,32,64], default=8)
    cli.add_argument('--clients', type=int, choices=range(1,5), default=4)
    cli.add_argument('--out', type=Path)
    cli.add_argument('--execute', action='store_true')
    cli.add_argument('--write-scratch', help='exact inventory tag for disposable images')
    a = cli.parse_args()
    if a.action == 'template':
        obj = template(a.hosts, a.clients)
    else:
        if not a.inventory:
            cli.error('need inventory JSON')
        obj = plan(json.loads(a.inventory.read_text()))
        if a.execute and a.action != 'plan':
            if not a.out:
                cli.error('provide --out NEW_DIRECTORY')
            if a.action == 'io' and obj['config']['direction']=='write':
                require(a.write_scratch == obj['config']['tag'], 'missing scratch authorization')
            return collect(obj, a.action, a.out)
    print(json.dumps(obj, indent=2))


if __name__ == '__main__':
    main()
