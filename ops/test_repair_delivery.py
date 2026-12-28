"""Exercise the same handoff and release state changes without contacting QQ."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from ops import repair_watch as watch
from ops import repair_delivery as delivery


class DeliveryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.job = self.root / "F31"
        self.job.mkdir()
        watch.save(self.job / "job.json", dict(base="1.0.0", stage="feedback"))
        watch.state(self.job, "ready")
        self.file = "stronghold/example.py"
        self.files = {self.file: b"n = 1\n", "CHANGELOG.md": b"old"}
        self.write(self.file, b"n = 1\n", b"n = 2\n")

    def write(self, name, before, after):
        for folder, content in (("original", before), ("project", after)):
            path = self.job / folder / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(content)
        watch.patch(self.job)

    def status(self):
        return watch.load(self.job / "status.json")["status"]

    def test_immediate_delivery_and_no_replay(self):
        with patch.object(watch, 'HOME', self.root), patch.object(watch, 'AUTO_MERGE', True), \
                patch.object(delivery, 'process') as process:
            process.side_effect = lambda directory, *_: watch.state(directory, 'merged')
            self.assertLessEqual(watch.tick(), 5)
            process.assert_called_once()
            self.assertEqual(self.status(), 'merged')

    def test_conflict_and_unchanged(self):
        self.assertEqual(delivery.changes(self.job, self.files), {self.file:b"n = 2\n"})
        self.files[self.file] = b"n = 2\n"
        self.assertFalse(delivery.changes(self.job, self.files))
        self.files[self.file] = b"n = 3\n"
        with self.assertRaises(delivery.Conflict):
            delivery.changes(self.job, self.files)

    def test_disjoint_edits_survive_new_release(self):
        old = b"a=1\nb=2\nc=3\nd=4\n"
        self.write(self.file, old, old.replace(b"a=1", b"a=9"))
        self.files[self.file] = old.replace(b"d=4", b"d=7")
        self.assertEqual(delivery.changes(self.job, self.files)[self.file], b"a=9\nb=2\nc=3\nd=7\n")

    def test_protected_file_and_link(self):
        self.write("stronghold/settings.py", b"pass\n", b"x=1\n")
        with self.assertRaises(delivery.Conflict):
            delivery.changes(self.job, self.files)
        path = self.job/'project'/self.file
        path.unlink()
        path.symlink_to(self.job/'job.json')
        with self.assertRaises((delivery.Conflict, ValueError)):
            delivery.changes(self.job, self.files)

    def test_queue_busy_and_test_failure_never_write_production(self):
        with patch.object(delivery, 'baseline', return_value=('1.0.0',self.files)), \
             patch.object(delivery,'idle',return_value=False) as idle, \
             patch.object(delivery,'validate',side_effect=delivery.TestFailure) as validate, \
             patch.object(delivery,'install') as install:
            delivery.process(self.job,watch.state)
            self.assertEqual(self.status(),'ready')
            validate.assert_not_called()
            idle.return_value=True
            delivery.process(self.job,watch.state)
            self.assertEqual(self.status(),'test-failed')
            install.assert_not_called()

    def test_resume_after_restart_does_not_bump_or_resend(self):
        watch.state(self.job,'publishing',version='1.0.1')
        with patch.object(delivery,'confirm',return_value=True), patch.object(delivery,'install') as install:
            delivery.process(self.job,watch.state)
            self.assertEqual(self.status(),'merged')
            install.assert_not_called()

    def test_second_idle_check_rolls_back_before_shutdown(self):
        dest = self.root/self.file
        dest.parent.mkdir()
        dest.write_bytes(self.files[self.file])
        changelog = self.root/'CHANGELOG.md'
        self.files['CHANGELOG.md'] = b'# Log\n\n## v1.0.0\n\nold\n'
        changelog.write_bytes(self.files['CHANGELOG.md'])
        def bump(*args,**kwargs):
            changelog.write_bytes('# Log\n\n## v1.0.1 · date\n\nnew\n'.encode())
        with patch.object(delivery,'ROOT',self.root), patch.object(delivery,'server',return_value=41), \
             patch.object(delivery,'idle',side_effect=[True,False]),patch.object(delivery.os,'kill') as kill, \
             patch.object(delivery.sp,'run',side_effect=bump):
            with self.assertRaises(BlockingIOError):
                delivery.install(self.job,'1.0.0',self.files,{self.file:b'n = 2\n'},watch.state)
            kill.assert_not_called()
        self.assertEqual(dest.read_bytes(),self.files[self.file])
        self.assertEqual(changelog.read_bytes(),self.files['CHANGELOG.md'])

    def test_direct_from_patch_to_delivery(self):
        with patch.object(delivery,'baseline',return_value=('1.0.0', self.files)), \
             patch.object(delivery,'idle',return_value=True),patch.object(delivery,'validate') as validate, \
             patch.object(delivery,'install',return_value=True) as install:
            delivery.process(self.job,watch.state)
        validate.assert_called_once_with(self.job,self.files,{self.file:b'n = 2\n'})
        install.assert_called_once_with(self.job,'1.0.0',self.files,{self.file:b'n = 2\n'},watch.state)

    def test_existing_manual_window_waits_then_continues(self):
        with patch.object(delivery,'baseline',side_effect=RuntimeError()), \
             patch.object(delivery,'idle',return_value=True),patch.object(delivery,'install') as install:
            self.assertEqual(delivery.process(self.job,watch.state),15)
            self.assertEqual(self.status(),'ready')
            install.assert_not_called()
