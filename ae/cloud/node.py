"""Local worker for a dedicated BLAST test VM. Invoked over SSH by run.py."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time


def sh(*args, timeout=30):
    return subprocess.check_output(args, timeout=timeout, text=True).strip()


def require(cond, msg):
    if not cond:
        raise ValueError(msg)


def host(n):
    info = dict(cpus=len(os.sched_getaffinity(0)), kernel=os.uname().release,
                memory_kib=int(Path('/proc/meminfo').read_text().split()[1]),
                utc=time.time(), synchronized=sh('timedatectl', 'show', '-p',
                                                  'NTPSynchronized', '--value'))
    if n['role'] == 'storage':
        disks = json.loads(sh('lsblk', '--json', '-b', '-o',
                              'NAME,TYPE,SIZE,ROTA,RO,FSTYPE,MOUNTPOINTS'))
        # List candidates only. Even an apparently empty disk needs operator verification.
        info['candidates'] = [x['name'] for x in disks['blockdevices']
                              if x['type'] == 'disk' and not x.get('children')
                              and not x['ro'] and not x['fstype'] and not any(x['mountpoints'])]
        info['disks'] = disks['blockdevices']
    else:
        info['fio'] = sh('fio', '--version')
    return info


def run(n):
    if n['op'] == 'survey':
        return host(n)
    root = Path(n['prefix'])
    lib = root / 'lib'
    os.environ.update(PATH=f"{root}/bin:/usr/bin:/usr/sbin:/bin",
                      LD_LIBRARY_PATH=str(lib), PYTHONPATH=str(root / 'python'),
                      CEPH_CONF='/etc/ceph/ceph.conf', PYTHONNOUSERSITE='1',
                      PYTHONDONTWRITEBYTECODE='1')
    for k in ('CEPH_ARGS', 'CEPH_KEYRING'):
        os.environ.pop(k, None)
    ceph = str(root / 'bin/ceph')
    require(sh(ceph, 'fsid') == n['fsid'], 'unexpected cluster')
    if n['op'] == 'sample':
        def get(*args):
            return json.loads(sh(ceph, *args, '-f', 'json'))
        result = dict(start=time.time(), df=get('osd', 'df'), status=get('status'),
                      pg=get('pg', 'ls-by-pool', n['data']),
                      balancer=get('balancer', 'status'))
        state = get('osd', 'dump')
        pool = next(p for p in state['pools'] if p['pool_name'] == n['data'])
        result.update(epoch=state['epoch'], pool=pool, end=time.time())
        return result
    require(sh('timedatectl', 'show', '-p', 'NTPSynchronized', '--value') == 'yes',
            'synchronize clocks before measurement')
    fio = shutil.which('fio')
    deps = sh('ldd', fio)
    hashes = {}
    for stem in ('librbd', 'librados'):
        row = next(x for x in deps.splitlines() if x.strip().startswith(stem + '.so.'))
        path = Path(row.split('=>')[1].split()[0]).resolve()
        require(path.samefile(lib / (stem + '.so')), 'unexpected fio dependency')
        hashes[stem] = hashlib.sha256(path.read_bytes()).hexdigest()
    require(hashes == n['libraries'], 'library checksum mismatch')
    sh(fio, '--enghelp=rbd')
    meta = json.loads(sh(str(root / 'bin/rbd'), 'info', n['meta']+'/'+n['image'],
                         '--format', 'json'))
    require(meta.get('data_pool') == n['data'] and meta.get('object_size') == 4194304
            and meta['size'] >= 128 * 4194304, 'wrong image pool, size or order')
    result = dict(utc=time.time(), hashes=hashes, image=n['image'], size=meta['size'],
                  version=sh(fio, '--version'), argv=n['argv'])
    if n['op'] == 'check':
        return result
    require(n['op'] == 'io' and time.time() < n['at'], 'missed start')
    time.sleep(max(0, n['at'] - time.time()))
    result['start'] = time.time()
    require(abs(result['start'] - n['at']) < 0.25, 'start skew')
    result['fio'] = json.loads(sh(*n['argv'], timeout=n['seconds'] + 120))
    result['end'] = time.time()
    return result


if __name__ == '__main__':
    print(json.dumps(run(json.loads(sys.argv[1]))))
