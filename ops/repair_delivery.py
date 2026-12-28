"""Direct repair delivery for a single local tmux deployment. No second model call."""
from contextlib import closing
from pathlib import Path
import json
import os
import re
import signal
import shutil
import sqlite3
import subprocess as sp
import tempfile
import time

from ops import sync_public as public

ROOT = public.ROOT
DB = ROOT / 'data/group_memory.sqlite3'
PYTHON = '.venv/bin/python'
SERVE = [PYTHON, '-m', 'stronghold', 'serve', '--port', '8080']
TMUX = ['tmux', '-L', 'stronghold-bot']
PANE = '%0'
PRIVATE_MODULES = {'personal.py', '_personal_auth.py', 'session_provider.py', 'test_personal.py',
                   'test_personal_auth.py', 'test_session_provider.py'}
PROTECTED = PRIVATE_MODULES | {'__init__.py', '__main__.py', 'settings.py', 'release.py', 'repair_notify.py'}


class Conflict(Exception):
    pass


class TestFailure(Exception):
    pass


def read(path):
    return json.loads(path.read_text())


def changes(directory, files):
    """Use only regular module paths from the export. Never execute a report or patch."""
    changed = {}
    names = re.findall(r'^\+\+\+ (.+)$', (directory/'fix.patch').read_text(), re.M)
    if not names:
        raise Conflict('empty export')
    for entry in names:
        if not re.fullmatch(r'b/(stronghold/[a-zA-Z0-9_]+|tests/test_[a-zA-Z0-9_]+)\.py', entry):
            raise Conflict('invalid path or deletion')
        name = entry[2:]
        if Path(name).name in PROTECTED:
            raise Conflict('outside repair scope')
        before, after = (directory/folder/name for folder in ('original','project'))
        if any(p.resolve()!=p for p in (before,after)) or not after.is_file() or after.stat().st_size>2_000_000:
            raise Conflict('invalid file')
        original = before.read_bytes() if before.exists() else None
        current, updated = files.get(name), after.read_bytes()
        if current == updated or updated == original:
            continue
        if current != original:
            if current is None or original is None:
                raise Conflict(name)
            with tempfile.NamedTemporaryFile() as saved:
                saved.write(current)
                saved.flush()
                merge = sp.run(['git','merge-file','-p',saved.name,before,after],capture_output=True,timeout=10)
            if merge.returncode:
                raise Conflict(name)
            updated = merge.stdout
        if updated != current:
            changed[name] = updated
    return changed


def baseline():
    version = re.search(r'^## v([0-9.]+) ·', (ROOT/'CHANGELOG.md').read_text(), re.M)[1]
    public.live('v'+version)
    if read(public.STATE/'published.json')['version']!='v'+version:
        raise RuntimeError('previous sync outstanding')
    # collect checks the deployed source snapshot. Tests here must use the local,
    # unrewritten fixtures, even when the public mirror redacts some examples.
    files = public.collect('v'+version)
    files.update(public.read_files(ROOT, ('tests/*.py',)))
    return version, files


def validate(directory, files, edits):
    """Run the affected tests without deployment access, user credentials or network."""
    public.audit(dict(edits), {}, public.private_values(ROOT))
    modules = {Path(p).stem for p in edits if p.startswith('tests/')}
    for name in edits:
        test = 'test_' + Path(name).stem
        if 'tests/'+test+'.py' in files:
            modules.add(test)
        compile(edits[name], name, 'exec')
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        for name, data in (files | edits).items():
            if not name.startswith('ops/') and Path(name).name not in PRIVATE_MODULES:
                path = Path(tmp)/name
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(data)
        args = ['bwrap','--unshare-all','--die-with-parent','--new-session',
                '--ro-bind','/usr','/usr','--symlink','usr/bin','/bin','--symlink','usr/lib64','/lib64',
                '--symlink','usr/lib','/lib','--dev','/dev','--proc','/proc','--tmpfs','/tmp',
                '--ro-bind',ROOT/'.venv','/venv','--bind',tmp,'/app','--chdir','/app',
                '--setenv','HOME','/tmp','--setenv','LANG','C.UTF-8','--setenv','PATH','/venv/bin:/usr/bin',
                '--setenv','OPENBLAS_NUM_THREADS','1','/venv/bin/python','-B','-m','unittest','-v',
                *['tests.'+n for n in sorted(modules or {'test_group_commands'})]]
        with (directory/'verification.log').open('wb') as log:
            result = sp.run(args,env={'PATH':'/usr/bin:/bin'},stdin=sp.DEVNULL,stdout=log,stderr=sp.STDOUT,timeout=240)
        if result.returncode or not re.search(rb'^Ran [1-9]\d* tests?',(directory/'verification.log').read_bytes(),re.M):
            raise TestFailure()


def idle():
    with closing(sqlite3.connect(f'file:{DB}?mode=ro',uri=True)) as db:
        active = db.execute("""SELECT EXISTS(
          SELECT 1 FROM answer_tasks WHERE stage IN ('queued','running','publishing') OR inflight!=0
          UNION ALL SELECT 1 FROM task_outbox WHERE state IN ('sending','cleanup_pending')
          UNION ALL SELECT 1 FROM task_runs r JOIN answer_tasks a ON a.id=r.task_id
                     WHERE r.finished IS NULL AND a.stage!='interrupted')""").fetchone()[0]
    return not active and not sp.check_output([shutil.which('ss') or '/usr/sbin/ss','-Htn','state','established','( sport = :8080 )']).strip()


def pane():
    return sp.check_output(TMUX+['display-message','-p','-t',PANE,'#{pane_pid} #{pane_dead} #{remain-on-exit}'],
                           text=True).strip().split()


def server():
    pid,dead,kept = pane()
    proc = Path('/proc')/pid
    if (dead!='0' or kept!='1' or (proc/'cwd').resolve()!=ROOT or
            (proc/'cmdline').read_bytes().decode().rstrip('\0').split('\0')!=SERVE):
        raise RuntimeError('different deployment')
    return int(pid)


def start(version):
    if pane()[1:]!=['1','1']:
        raise RuntimeError('previous server still running')
    sp.run(TMUX+['respawn-pane','-t',PANE,'-c',str(ROOT),'exec '+' '.join(SERVE)],check=True)
    for _ in range(100):
        time.sleep(.3)
        if pane()[1]=='1':
            break
        try:
            public.live('v'+version)
            server()
            return
        except (OSError,RuntimeError):
            continue
    raise RuntimeError('startup failed')


def write(path, data):
    if data is None:
        path.unlink(missing_ok=True)
        return
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as tmp:
        tmp.write(data)
        os.fchmod(tmp.fileno(), path.stat().st_mode & 0o777 if path.exists() else 0o644)
    os.replace(tmp.name, path)


def summary(edits, previous):
    topics = {'shop':'商店概率','collection':'逐轮集齐','reward':'奖励计算','pool':'卡池计算',
              'report':'报告展示','battle':'战斗分析','equipment':'装备计算','ban':'禁用分析',
              'alias':'别名识别','qq':'群指令','session':'讨论上下文','skill':'技能选择'}
    labels = list(dict.fromkeys(label for word,label in topics.items()
                               if any(word in p for p in edits if p.startswith('stronghold/'))))
    text = '修复'+('和'.join(labels[:2]) or '问答处理')+'中的异常。'
    return '根据反馈'+text if previous==text else text


def install(directory, version, files, edits, state):
    pid = server()
    a,b,c = version.split('.')
    target = f'{a}.{b}.{int(c)+1}'
    if not idle() or (directory.parent/'pause').exists():
        return False
    for name in [*edits,'CHANGELOG.md']:
        path = ROOT/name
        if path.resolve()!=path or (path.read_bytes() if path.exists() else None)!=files.get(name):
            raise Conflict(name)
    state(directory,'installing',version=target)
    written = {}
    stopped = False
    try:
        for name, data in edits.items():
            write(ROOT/name,data)
            written[name] = data
        last = files['CHANGELOG.md'].decode().split('\n\n')[2]
        sp.run([PYTHON,'-m','stronghold','release','patch',summary(edits,last)],cwd=ROOT,
               check=True,timeout=30,stdout=sp.DEVNULL)
        written['CHANGELOG.md'] = (ROOT/'CHANGELOG.md').read_bytes()
        if not written['CHANGELOG.md'].decode().split('\n\n')[1].startswith('## v'+target+' ·'):
            raise Conflict('concurrent release')
        if server()!=pid or not idle():
            raise BlockingIOError()
        os.kill(pid,signal.SIGTERM)
        for _ in range(150):
            time.sleep(.2)
            if pane()[1]=='1' and not Path(f'/proc/{pid}').exists():
                stopped = True
                break
        if not stopped:
            raise RuntimeError('service did not drain')
        start(target)
    except Exception:
        if stopped and pane()[1]=='0':
            raise
        for name,data in written.items():
            if (ROOT/name).read_bytes()==data:
                write(ROOT/name,files.get(name))
        if stopped:
            start(version)
        raise
    state(directory,'publishing',version=target)
    return True


def confirm(version):
    public.live('v'+version)
    result = sp.check_output([PYTHON,'-m','stronghold','release'],cwd=ROOT,text=True,timeout=30)
    with closing(sqlite3.connect(f'file:{DB}?mode=ro',uri=True)) as db:
        receipt = db.execute("SELECT state FROM bot_private_releases WHERE version=?",(version,)).fetchone()
    if (receipt!=('confirmed',) or '已回读确认' not in result or
            '源码与已存版本一致' not in result or 'Bot v'+version+'\n' not in result):
        return False
    sp.run(['systemctl','--user','start','stronghold-public-sync.service'],check=True,timeout=180)
    record = read(public.STATE/'published.json')
    return record['version']=='v'+version and public.refs('v'+version)=={
        'refs/heads/main':record['commit'],'refs/tags/v'+version:record['commit']}


def process(directory, state):
    """Only the singleton watcher enters this function. No prompt, approval or resend."""
    progress = read(directory/'status.json')
    if progress['status'] in ('installing','publishing'):
        version = progress['version']
        try:
            if confirm(version):
                state(directory,'merged',version=version)
                return
        except (OSError,RuntimeError,sp.SubprocessError):
            pass
        state(directory,progress['status'],version=version,retry_at=time.time()+30)
        return 30
    try:
        if not idle():
            return 5
        try:
            version,files = baseline()
        except (OSError,RuntimeError):
            # An active maintenance window must not strand a generated patch.
            state(directory,'ready',retry_at=time.time()+15,reason='waiting-for-clean-release')
            return 15
        edits = changes(directory,files)
        if not edits:
            state(directory,'superseded')
            return
        try:
            validate(directory,files,edits)
        except sp.TimeoutExpired as error:
            raise TestFailure('test timeout') from error
        except RuntimeError as error:
            raise Conflict('private content') from error
        try:
            if (version,files)!=baseline():
                return 5
        except (OSError,RuntimeError):
            return 5
        if not install(directory,version,files,edits,state):
            return 5
    except Conflict as error:
        state(directory,'conflict',error=str(error))
    except (TestFailure,SyntaxError) as error:
        state(directory,'test-failed',error=type(error).__name__)
    except BlockingIOError:
        state(directory,'ready')
        return 5
    except Exception as error:
        state(directory,'delivery-failed',error=type(error).__name__)
