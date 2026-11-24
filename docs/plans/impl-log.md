"""Dev pipeline checks. Run from the repo root: python -I docs/plans/pcheck.py <command> [args...]
Commands:
  scope <task> [--phase red]                   check changed files vs plan.md §5 (Tester-only in --phase red)
  snapshot <task> [files...] [--add|--replace] lock Tester §5 files, _probes/, plan.md, pcheck.py (+ files)
  verify-snapshot <task>                       verify all locked files, probes, and lock metadata are untouched
  constraints <task>                           scan added lines (incl. _probes/) for secrets and review hits
  probes [--timeout SECS]                      run docs/plans/_probes/**/probe_*.py with per-probe temp dirs
Base comes from '**Base:**' in pipeline.md (commit or tree id). Exit 0 ok, 1 check failed, 2 setup problem."""
import hashlib, json, os, re, subprocess, sys, tempfile
from pathlib import Path

PROBES_DIR = Path('docs/plans/_probes')

def norm(p):
    pt = Path(p)
    if pt.is_absolute():
        try: pt = pt.resolve().relative_to(Path.cwd().resolve())
        except ValueError: pass
    return pt.as_posix()

def git(*args, input=None):
    r = subprocess.run(['git', '-c', 'core.quotePath=false', *args], input=input,
                       capture_output=True, text=True, encoding='utf-8', errors='replace')
    if r.returncode:
        print(f'git {" ".join(args)} failed: {r.stderr.strip()}'); sys.exit(2)
    return r.stdout

def base(task):
    m = re.search(r'\*\*Base:\*\*[^`\n]*`([0-9a-f]{7,40})`', (task / 'pipeline.md').read_text(encoding='utf-8'))
    if not m:
        print('No Base id in pipeline.md'); sys.exit(2)
    return m.group(1)

def base_blobs(task):
    out = {}
    for line in git('ls-tree', '-r', base(task)).splitlines():
        meta, path = line.split('\t', 1)
        out[path] = meta.split()[2]
    return out

def is_ignored_plan_doc(path):
    """Ignore docs/plans/ bookkeeping (task logs, LESSONS.md, setup docs), EXCEPT docs/plans/_probes/."""
    return path.startswith('docs/plans/') and not path.startswith('docs/plans/_probes/')

def changed(task):
    """Paths whose content differs from Base (added, modified or deleted), including docs/plans/_probes/."""
    blobs = base_blobs(task)
    cands = (set(git('diff', '--name-only', base(task)).splitlines())
             | set(git('ls-files', '--others', '--exclude-standard').splitlines()))
    cands = sorted(f for f in cands if f and not is_ignored_plan_doc(f))
    present = [f for f in cands if Path(f).is_file()]
    now = (dict(zip(present, git('hash-object', '--stdin-paths', input='\n'.join(present)).splitlines()))
           if present else {})
    return [f for f in cands if now.get(f) != blobs.get(f)]

def digest(path):
    return hashlib.sha256(Path(path).read_bytes().replace(b'\r\n', b'\n')).hexdigest()

def scope_rows(task):
    """Return {posix_path: (change, owner)} parsed from plan.md §5 markdown table."""
    text = (task / 'plan.md').read_text(encoding='utf-8')
    sec = re.search(r'^## 5\..*?(?=^## \d|\Z)', text, re.S | re.M)
    rows = {}
    for line in (sec.group(0).splitlines() if sec else []):
        cols = [c.strip() for c in line.strip().strip('|').split('|')]
        m = re.search(r'`([^`]+)`', cols[0]) if len(cols) >= 3 else None
        if m:
            rows[norm(m.group(1))] = (cols[1].lower(), cols[2].strip('` *').lower())
    return rows

def is_probe_file(path):
    return path.startswith('docs/plans/_probes/') and Path(path).name.startswith('probe_') and path.endswith('.py')

def scope(task, args):
    if args not in ([], ['--phase', 'red']):
        print('Usage: pcheck.py scope <task> [--phase red]'); return 2
    red_only = (args == ['--phase', 'red'])
    rows = scope_rows(task)
    allowed = {p for p, (_, owner) in rows.items() if (not red_only or 'tester' in owner)}
    outside = [f for f in changed(task) if f not in allowed and not (is_probe_file(f) and Path(f).is_file())]
    label = 'Red scope' if red_only else 'Scope'
    print('\n'.join(f'OUTSIDE SCOPE: {f}' for f in outside) or f'{label} OK ({len(allowed)} allowed paths)')
    return 1 if outside else 0

def backup_snap_path(task):
    r = subprocess.run(['git', 'rev-parse', '--git-dir'], capture_output=True, text=True, encoding='utf-8')
    if r.returncode == 0 and r.stdout.strip():
        d = Path(r.stdout.strip()) / 'info' / 'pcheck-locks'
        d.mkdir(parents=True, exist_ok=True)
        return d / f'{task.name}.json'
    return None

def lock_id(files_map):
    return hashlib.sha256(json.dumps(files_map, sort_keys=True).encode('utf-8')).hexdigest()[:12]

def snapshot(task, args):
    add, replace = '--add' in args, '--replace' in args
    extra = [norm(a) for a in args if a not in ('--add', '--replace')]
    snap = task / 'test-snapshot.json'
    if snap.exists() and not (add or replace):
        print('Snapshot exists: use --add (new files only) or --replace (approved updates)'); return 2
    bkp = backup_snap_path(task)
    existing = {}
    if snap.exists():
        existing = json.loads(snap.read_text(encoding='utf-8'))['files']
        if bkp and bkp.is_file() and existing != json.loads(bkp.read_text(encoding='utf-8'))['files']:
            print('SNAPSHOT TAMPERED: test-snapshot.json disagrees with .git/info/pcheck-locks'); return 1

    targets = list(extra)
    if not snap.exists():
        for p, (chg, owner) in scope_rows(task).items():
            if 'tester' in owner and 'delete' not in chg:
                targets.append(p)
        if PROBES_DIR.is_dir():
            targets.extend(norm(p) for p in sorted(PROBES_DIR.rglob('probe_*.py')))
        for guard in (task / 'plan.md', Path('docs/plans/pcheck.py')):
            if guard.is_file():
                targets.append(norm(guard))
    elif not targets and add and PROBES_DIR.is_dir():
        targets.extend(norm(p) for p in sorted(PROBES_DIR.rglob('probe_*.py')) if norm(p) not in existing)

    data, replaced = dict(existing), []
    for f in dict.fromkeys(targets):
        if not Path(f).is_file():
            if f in existing and replace:
                del data[f]; replaced.append(f'{f} (removed)'); continue
            print(f'Missing file: {f}'); return 2
        h = digest(f)
        if f in existing and existing[f] != h:
            if not replace:
                print(f'ALREADY LOCKED (use --replace only for approved updates): {f}'); return 1
            replaced.append(f)
        data[f] = h

    lid = lock_id(data)
    out_text = json.dumps({'files': data, 'lock_id': lid}, indent=2, sort_keys=True) + '\n'
    snap.write_text(out_text, encoding='utf-8')
    if bkp:
        bkp.write_text(out_text, encoding='utf-8')
    for f in replaced:
        print(f'REPLACED LOCK: {f}')
    print(f'Locked {len(data)} file(s) (lock {lid})'); return 0

def verify_snapshot(task):
    snap = task / 'test-snapshot.json'
    if not snap.is_file():
        print('Missing test-snapshot.json'); return 2
    raw = json.loads(snap.read_text(encoding='utf-8'))
    data = raw['files']
    bkp = backup_snap_path(task)
    if bkp and bkp.is_file() and data != json.loads(bkp.read_text(encoding='utf-8'))['files']:
        print('SNAPSHOT TAMPERED: test-snapshot.json disagrees with .git/info/pcheck-locks'); return 1
    if raw.get('lock_id') and raw['lock_id'] != lock_id(data):
        print('SNAPSHOT TAMPERED: lock_id mismatch'); return 1
    bad = [f'CHANGED OR MISSING: {f}' for f, h in sorted(data.items()) if not Path(f).is_file() or digest(f) != h]
    if PROBES_DIR.is_dir():
        bad += [f'UNLOCKED PROBE: {norm(p)}' for p in sorted(PROBES_DIR.rglob('probe_*.py')) if norm(p) not in data]
    print('\n'.join(bad) or f'Snapshot OK ({len(data)} locked, lock {lock_id(data)})')
    return 1 if bad else 0

SECRET = r'(AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY|(api[_-]?key|secret|password|token)\s*[:=]\s*["\'][^"\']{8,})'
REVIEW = r'(download_to_filename|tempfile|NamedTemporaryFile|open\([^)]*["\'][wa]b?["\']|except\s*:|except Exception\s*:\s*pass|noqa|type:\s*ignore|pytest\.mark\.(skip|xfail))'

def constraints(task):
    """Scan lines added since Base in changed files (including docs/plans/_probes/): secrets fail, risky patterns listed."""
    import difflib
    blobs, added = base_blobs(task), []
    for f in changed(task):
        if not Path(f).is_file():
            continue
        new = Path(f).read_text(encoding='utf-8', errors='replace').splitlines()
        old = git('cat-file', '-p', blobs[f]).splitlines() if f in blobs else []
        added += [(f, l[1:]) for l in difflib.unified_diff(old, new, n=0, lineterm='')
                  if l.startswith('+') and not l.startswith('+++')]
    secrets = [(f, l) for f, l in added if re.search(SECRET, l, re.I)]
    review = [(f, l) for f, l in added if re.search(REVIEW, l)]
    for f, l in secrets: print(f'SECRET? {f}: {l.strip()[:140]}')
    for f, l in review: print(f'REVIEW  {f}: {l.strip()[:140]}')
    print(f'{len(added)} added lines, {len(secrets)} secret hits, {len(review)} review hits')
    return 1 if secrets else 0

def run_probes(args):
    timeout = 10.0
    if args:
        if len(args) == 2 and args[0] == '--timeout':
            timeout = float(args[1])
        else:
            print('Usage: pcheck.py probes [--timeout SECS]'); return 2
    probes = sorted(PROBES_DIR.rglob('probe_*.py')) if PROBES_DIR.is_dir() else []
    if not probes:
        print('Probes OK (0 probes)'); return 0
    failed = 0
    for p in probes:
        rel = norm(p)
        with tempfile.TemporaryDirectory(prefix='probe_') as td:
            env = {**os.environ, 'TMPDIR': td, 'TEMP': td, 'TMP': td}
            try:
                r = subprocess.run([sys.executable, '-B', str(p)], capture_output=True,
                                   text=True, encoding='utf-8', errors='replace', timeout=timeout, env=env)
                lines = (r.stdout.strip() or r.stderr.strip() or f'exit {r.returncode}').splitlines()
                tail = lines[-1][:160] if lines else f'exit {r.returncode}'
                if r.returncode != 0:
                    print(f'FAIL ({r.returncode}) {rel}: {tail}'); failed += 1
                else:
                    print(f'PASS {rel}: {tail}')
            except subprocess.TimeoutExpired:
                print(f'TIMEOUT ({timeout:g}s) {rel}'); failed += 1
    print(f'{failed}/{len(probes)} probe(s) FAILED' if failed else f'Probes OK ({len(probes)} passed)')
    return 1 if failed else 0

if __name__ == '__main__':
    if len(sys.argv) < 2:
        print(__doc__); sys.exit(2)
    cmd = sys.argv[1]
    if cmd == 'probes':
        sys.exit(run_probes(sys.argv[2:]))
    if len(sys.argv) < 3:
        print(__doc__); sys.exit(2)
    task = Path(sys.argv[2])
    sys.exit({'scope': lambda: scope(task, sys.argv[3:]),
              'snapshot': lambda: snapshot(task, sys.argv[3:]),
              'verify-snapshot': lambda: verify_snapshot(task),
              'constraints': lambda: constraints(task)}
             .get(cmd, lambda: (print(__doc__), 2)[1])())
