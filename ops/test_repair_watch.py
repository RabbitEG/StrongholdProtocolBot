import gzip
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from ops import repair_watch as rw


class Watcher(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = self.root/'memory.sqlite3'
        self.home = self.root/'jobs'
        self.home.mkdir()
        rw.save(self.home/'watch.json', {'since':100})
        for k,v in (('DB',self.db),('HOME',self.home)):
            stub = patch.object(rw,k,v)
            stub.start()
            self.addCleanup(stub.stop)
        self.c = sqlite3.connect(self.db)
        self.addCleanup(self.c.close)
        self.c.executescript("""
        CREATE TABLE answer_tasks(id INTEGER PRIMARY KEY,attempt,generation,stage,updated,version,question,note,plan);
        CREATE TABLE task_runs(task_id,attempt,detail);
        CREATE TABLE task_corrections(original,replacement);
        """)

    def add(self, stage, updated=110, note='', plan=None):
        with self.c:
            return self.c.execute('INSERT INTO answer_tasks VALUES(NULL,1,1,?,?,?,?,?,?)',
                                  (stage,updated,'version','有没有限伤',note,json.dumps(plan or {}))).lastrowid

    def ready(self,now=300):
        return [rw.key(r) for r in rw.candidates(self.db,100,now)]

    def feedback(self):
        self.add('complete')
        with self.c:
            self.c.executescript("""
            ALTER TABLE answer_tasks ADD COLUMN group_id TEXT DEFAULT 'local';
            CREATE TABLE task_reports(task_id,generation,exchange_id);
            CREATE TABLE exchanges(id INTEGER PRIMARY KEY,group_id,question,answer);
            CREATE TABLE answer_feedback(id INTEGER PRIMARY KEY,exchange_id,text,created_at,status);
            INSERT INTO exchanges VALUES (7,'local','原问题','原答复 123456789');
            INSERT INTO exchanges VALUES (8,'local','旧问题','旧答复');
            INSERT INTO task_reports VALUES(1,1,7);
            INSERT INTO answer_feedback VALUES(3,7,'漏算装备 https://invalid.test/private','1970-01-01T00:02:00+00:00','pending');
            INSERT INTO answer_feedback VALUES(4,8,'历史答复','1970-01-01T00:02:02+00:00','pending');
            INSERT INTO answer_feedback VALUES(5,7,'已处理','1970-01-01T00:02:01+00:00','resolved');
            INSERT INTO answer_feedback VALUES(6,7,'放弃','1970-01-01T00:02:01+00:00','dismissed');
            INSERT INTO answer_feedback VALUES(7,7,'监听前','1970-01-01T00:00:01+00:00','pending');
            """)

    def test_feedback_even_for_success_or_pre_task_exchange(self):
        self.feedback()
        self.assertEqual(self.ready(119), [])
        self.assertEqual(self.ready(120), ['F3'])
        self.assertEqual(self.ready(200), ['F3','F4'])
        folder = self.db.with_name(self.db.name+'.tasks')/'evidence/1'/hashlib.sha256(b'version').hexdigest()
        folder.mkdir(parents=True)
        for i, name in enumerate(['calculate_hit_scan','calculate_python']):
            sample = dict(task_id=1, version='version', name=name, arguments="private",
                          result=dict(cases=[dict(panel=321, code='private')], code='private'))
            (folder/f'{i}.json.gz').write_bytes(gzip.compress(json.dumps(sample).encode()))
        data, old = [rw.incident(row,self.db) for row in rw.candidates(self.db,100,200)]
        self.assertEqual(data['question'],'原问题')
        self.assertIn("漏算装备",data['feedback'])
        self.assertIn("原答复",data['answer'])
        self.assertEqual(len(data['calculations']),1)
        self.assertIn("321",str(data['calculations']))
        self.assertNotRegex(json.dumps(data),r'123456789|private')
        self.assertIsNone(old['id'])
        self.assertEqual(old['answer'],'旧答复')
        with self.c:
            self.c.execute("UPDATE answer_tasks SET group_id='different'")
        self.assertIsNone(rw.candidates(self.db,100,200)[0]['id'])

    def test_feedback_recheck_dedup_and_serialisation(self):
        self.feedback()
        with patch.object(rw,'prepare',return_value='1.0.0'), patch.object(rw,'tmux') as tmux:
            rw.tick()
            self.assertIn('fix-F3',tmux.call_args.args)
            tmux.return_value.returncode = 0
            rw.tick()
            self.assertEqual(tmux.call_args.args[0],'has-session')
            with self.c:
                self.c.execute("UPDATE answer_feedback SET status='dismissed' WHERE id=3")
            rw.repair(self.home/'F3')
            self.assertEqual(rw.load(self.home/'F3/status.json')['status'],'superseded')
            rw.tick()
            self.assertIn('fix-F4',tmux.call_args.args)
            rw.state(self.home/'F4','review')
            with patch('sys.argv',['repair_watch.py','merged','F4']):
                rw.main()
            tmux.reset_mock()
            rw.tick()
            tmux.assert_not_called()
            self.assertEqual(self.c.execute("SELECT status FROM answer_feedback WHERE id=4").fetchone()[0], 'pending')

    def test_terminal_and_delayed_receipts(self):
        for stage in ('queued','running','publishing','cancelled','complete','paused','accepted'):
            self.add(stage)
        for stage in ('partial','uncertain','rejected','interrupted'):
            self.add(stage)
        self.assertFalse(self.ready(109))
        self.assertEqual(self.ready(110),['T8-a1-v1','T10-a1-v1','T11-a1-v1'])
        self.assertEqual(self.ready(289),['T8-a1-v1','T10-a1-v1','T11-a1-v1'])
        self.assertEqual(len(self.ready(290)),4)
        with self.c:
            self.c.execute("UPDATE answer_tasks SET stage='complete' WHERE id=9")
        self.assertEqual(len(self.ready()),3)

    def test_receipt_deadline_does_not_wait_for_safety_scan(self):
        self.add('uncertain')
        with patch.object(rw.time, 'time', return_value=160):
            self.assertEqual(rw.tick(), 130)
            with self.c:
                self.c.execute("UPDATE answer_tasks SET stage='complete'")
            self.assertEqual(rw.tick(), rw.SAFETY_SCAN)

    def test_committed_wakeups_from_real_bot_and_no_listener(self):
        from types import SimpleNamespace
        from stronghold.group_memory import GroupMemory
        from stronghold.tasks import TaskStore
        import time
        db = self.root/'bot.sqlite3'
        memory = GroupMemory(db)
        tasks = TaskStore(memory, '123', '456')
        exchange = memory.add_exchange('456', 1, '77', 'stronghold', '问题', '答复')
        job = SimpleNamespace(message_id=10, user_id="77", reply_message_id=None, pause_revision=(0, 0),
                              command=SimpleNamespace(argument="问题", reasoning_effort=None))
        ticket = tasks.admit(job)
        with rw.listener(db) as channel:
            feedback = memory.add_feedback('456','77','漏算', exchange_id=exchange)
            self.assertTrue(rw.wait_for_change(channel, .1))
            self.assertEqual([rw.key(row) for row in rw.candidates(db,0,time.time())], [f'F{feedback.id}'])
            memory.add_feedback('456','77','漏算', exchange_id=exchange)
            tasks.update(ticket.id, stage='complete')
            self.assertFalse(rw.wait_for_change(channel, .01))
            for stage in ('partial','rejected','interrupted','uncertain'):
                tasks.update(ticket.id, stage=stage)
                self.assertTrue(rw.wait_for_change(channel, .1))
                self.assertEqual(tasks.get(ticket.id).stage,stage)
            for _ in range(100):
                rw.notify(db)
            self.assertTrue(rw.wait_for_change(channel,.1))
            self.assertFalse(rw.wait_for_change(channel,.01))
        tasks.update(ticket.id, stage='partial')
        self.assertEqual(tasks.get(ticket.id).stage,'partial')

    def test_old_corrected_declined_and_manual_stop(self):
        self.add('partial',updated=99)
        self.add('partial')
        self.add('partial',plan={'research':{'declined':True}})
        self.add('interrupted',note='处理已取消，保留已完成的计算。')
        self.add('interrupted',note='所选推理强度不可用。')
        with self.c:
            self.c.execute('INSERT INTO task_corrections VALUES(2,3)')
        self.assertFalse(self.ready())

    def test_delayed_task_and_retry(self):
        self.add('running',updated=50)
        self.add('complete')
        with self.c:
            self.c.execute("UPDATE answer_tasks SET stage='partial',updated=111,attempt=2,generation=3 WHERE id=1")
        self.assertEqual(self.ready(),['T1-a2-v3'])

    def test_incident_minimization(self):
        self.add('partial',note='123456789 https://example.org/secret sk-veryprivate')
        folder = self.db.with_name(self.db.name+'.tasks')/'evidence/1'/hashlib.sha256(b'version').hexdigest()
        folder.mkdir(parents=True)
        for i in (1,2):
            sample = {'task_id':i,'version':'version','name':'calculate_hit_scan','arguments':'sensitive',
                      'result':{'error':'hit_limit false','code':'secret'}}
            (folder/f'{i}.partial.json.gz').write_bytes(gzip.compress(json.dumps(sample).encode()))
        a=rw.incident(rw.candidates(self.db,100,300)[0],self.db)
        self.assertEqual(a['errors'],[['calculate_hit_scan','hit_limit false']])
        self.assertNotRegex(json.dumps(a),r'123456789|secret|veryprivate|sensitive')

    def test_pause_dedup_serial_and_resume(self):
        self.add('partial')
        self.add('interrupted')
        def prepare(folder,row):
            (folder/'project').mkdir()
            return '1.0.0'
        with patch.object(rw,'prepare',side_effect=prepare), patch.object(rw,'tmux') as tmux:
            (self.home/'pause').touch()
            rw.tick()
            tmux.assert_not_called()
            (self.home/'pause').unlink()
            rw.tick()
            self.assertEqual(tmux.call_args.args[0],'new-session')
            tmux.return_value.returncode=0
            rw.tick()
            self.assertEqual(tmux.call_args.args[0],'has-session')
            first=self.home/'T1-a1-v1'
            with self.c:
                self.c.execute("UPDATE answer_tasks SET stage='complete' WHERE id=1")
            rw.repair(first)
            self.assertEqual(rw.load(first/'status.json')['status'],'superseded')
            rw.tick()
            self.assertEqual(tmux.call_args.args[0],'new-session')
            rw.state(self.home/'T2-a1-v1','review')
            tmux.reset_mock()
            rw.tick()
            tmux.assert_not_called()

    def test_export_review_patch_only(self):
        for name in ('original','project'):
            (self.root/name/'tests').mkdir(parents=True)
            (self.root/name/'stronghold').mkdir()
        (self.root/'original/stronghold/a.py').write_text('before\n')
        (self.root/'project/stronghold/a.py').write_text('after\n')
        (self.root/'project/tests/test_x.py').write_text('pass\n')
        (self.root/'project/.env').write_text('secret')
        self.assertTrue(rw.patch(self.root))
        text=(self.root/'fix.patch').read_text()
        self.assertIn('+after',text)
        self.assertNotIn('secret',text)
        subprocess.run(['git','apply','--check',str(self.root/'fix.patch')],cwd=self.root/'original',check=True)
        (self.root/'project/stronghold/leak.py').symlink_to(self.db)
        with self.assertRaises(ValueError):
            rw.patch(self.root)

    def test_fixed_command_no_user_text(self):
        check,args=rw.commands(self.root)
        self.assertIn('repair',check)
        self.assertIn('gpt-6.3-astra',args)
        self.assertIn('model_reasoning_effort="high"',args)
        self.assertIn('default_permissions="repair"',args)
        self.assertIn('shell_environment_policy.inherit="none"',args)
        self.assertNotIn('danger-full-access',' '.join(args))

    def test_only_retry_a_missing_launcher_before_request(self):
        d = self.home/'T1-a1-v1'
        d.mkdir()
        with patch.object(rw,'tmux') as tmux, patch.object(rw,'launch') as launch:
            tmux.return_value.returncode = 1
            for prior,expected in [('starting','starting'), ('launch-failed','failed'), ('running','lost')]:
                rw.save(d/'status.json',dict(status=prior,time=0))
                rw.tick()
                self.assertEqual(rw.load(d/'status.json')['status'],expected)
            launch.assert_called_once_with(d)

    def test_review_only_records_decision(self):
        d = self.home/'T1-a1-v1'
        d.mkdir()
        rw.state(d,'review')
        with patch('sys.argv',['repair_watch.py','merged',d.name]):
            rw.main()
        self.assertEqual(rw.load(d/'status.json')['status'],'merged')
        self.assertFalse((d/'project').exists())
