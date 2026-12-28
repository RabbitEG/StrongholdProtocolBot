import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from stronghold.__main__ import main
from stronghold.group_memory import GroupMemory


class FeedbackCliTests(unittest.TestCase):
    def test_resolve_can_link_only_a_reviewed_lesson(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "group_memory.sqlite3"
            memory = GroupMemory(path)
            xid = memory.add_exchange("g", 1, "a", "stronghold", "提问", "答复")
            fid = memory.add_feedback("g", "a", "尚未审核的反馈", exchange_id=xid).id
            with patch.dict(os.environ, {"STRONGHOLD_GROUP_MEMORY_DB":str(path)}), patch("stronghold.__main__.load_config"):
                with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                    self.command("resolve", str(fid), "--lesson", "unaudited")
                self.assertEqual(memory.get_feedback(fid).status, "pending")
                result = self.command("resolve", str(fid), "--lesson", "stack-sources", "--note", "回放通过")
                self.assertEqual(result["review_note"], "[lesson:stack-sources] 回放通过")

    def test_private_review_works_without_knowledge_store_or_model(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "group_memory.sqlite3"
            memory = GroupMemory(path)
            group = "internal-group"
            author = "internal-author"
            exchange_id = memory.add_exchange(group, 1, author, "stronghold", "哪个转职伤害高？", "第一条答复全文。")
            first = memory.add_feedback(group, author, "应按 6 叙＋3 副盟约比较。", exchange_id=exchange_id)
            second = memory.add_feedback(group, author, "第二条评价。", exchange_id=exchange_id)
            with (
                patch.dict(os.environ, {"STRONGHOLD_GROUP_MEMORY_DB": str(path)}),
                patch("stronghold.__main__.load_config"),
                patch("stronghold.__main__.KnowledgeStore", side_effect=AssertionError("review loaded knowledge")),
                patch("stronghold.__main__.make_provider", side_effect=AssertionError("review used a model")),
            ):
                rows = self.command("list")
                self.assertEqual([entry["id"] for entry in rows], [second.id, first.id])
                self.assertEqual(rows[1]["exchange_id"], exchange_id)
                self.assertEqual(rows[1]["preview"], first.text)
                self.assertNotIn("answer", rows[1])
                self.assertEqual(self.command("list", "--before", str(second.id)), [rows[1]])
                detail = self.command("show", str(first.id))
                self.assertEqual(detail["question"], "哪个转职伤害高？")
                self.assertEqual(detail["answer"], "第一条答复全文。")
                self.assertNotIn("group_id", detail)
                self.assertNotIn("author_id", detail)
                self.assertEqual(
                    self.command("resolve", str(first.id), "--note", "已人工核验")["review_note"], "已人工核验",
                )
                self.assertEqual(self.command("dismiss", str(second.id))["status"], "dismissed")
                self.assertEqual(self.command("list"), [])
                self.assertEqual(self.command("list", "--status", "resolved")[0]["id"], first.id)
                self.assertEqual(len(self.command("list", "--status", "all")), 2)
                self.assertEqual(memory.get_feedback(first.id).status, "resolved")

                stderr = io.StringIO()
                with (
                    redirect_stderr(stderr),
                    patch("sys.argv", ["stronghold", "feedback", "show", "9999"]),
                    self.assertRaises(SystemExit) as result,
                ):
                    main()
                self.assertEqual(result.exception.code, 1)
                self.assertIn("没有找到反馈 #9999", stderr.getvalue())

    @staticmethod
    def command(*args):
        stdout = io.StringIO()
        with redirect_stdout(stdout), patch("sys.argv", ["stronghold", "feedback", *args]):
            main()
        return json.loads(stdout.getvalue())
