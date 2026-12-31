"""验证长任务的进度、日志边界、取消和真实管道回收。"""

import subprocess
import sys
import threading
import unittest
from unittest.mock import patch

from tool_unrar.archive_checks import ArchiveTotals, seven_zip_totals
from tool_unrar.models import CancellationToken
from tool_unrar.process_output import HEAD_BYTES, TAIL_BYTES, ToolOutput, read_tool_output
from tool_unrar.process_utils import background_process_options
from tool_unrar.progress import observe_archive, report_archive


class OutputPipeTests(unittest.TestCase):
    def test_split_windows_and_posix_progress(self):
        data = ToolOutput()
        self.assertIsNone(data.percent)
        data.progress(b"\r  2")
        data.progress(b"4% - file")
        self.assertEqual(data.percent, 24)
        data.progress(b"\b\b\b 73% 5 - file\r999%")
        self.assertEqual(data.percent, 73)
        data.progress(b"\r100%")
        self.assertEqual(data.percent, 100)

    def test_capped_output_keeps_volume_header_and_final_summary(self):
        data = ToolOutput()
        data.append(b"Header\nVolumes = 3\n")
        for _ in range(32):
            data.append(b"x" * 65536)
        data.append(b"\nEverything is Ok\n\nFiles: 20\nSize: 234\nCompressed: 99\n")
        self.assertLessEqual(len(data.output()), HEAD_BYTES + TAIL_BYTES)
        self.assertEqual(seven_zip_totals(data.output().decode()), ArchiveTotals(20, 234, 3))

    def test_other_tasks_do_not_receive_progress(self):
        events = []
        with patch("tool_unrar.progress.time.monotonic", side_effect=[0, 0.01, 0.2, 0.21, 0.46, 0.5]):
            with observe_archive(lambda *args: events.append(args)):
                report_archive("校验", 0)
                report_archive("校验", 35)
                report_archive("校验", 36)
                report_archive("校验", 35)
                report_archive("写入")
                thread = threading.Thread(target=report_archive, args=("其他任务", 50))
                thread.start()
                thread.join(timeout=2)
            report_archive("已结束", 99)
        self.assertEqual(events, [("校验", 35, 0.2), ("写入", None, 0.5)])

    @staticmethod
    def _process(script):
        return subprocess.Popen(
            [sys.executable, "-u", "-c", script], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, **background_process_options(),
        )

    def test_both_pipes_are_drained_and_events_are_on_the_worker(self):
        script = (
            "import sys,time\n"
            "for _ in range(36):\n"
            "    sys.stdout.buffer.write(b'a'*65536)\n"
            "    sys.stderr.buffer.write(b'\\r 57%'+b' '*16384)\n"
            "time.sleep(.6)\n"
            "print('done')\n"
        )
        process = self._process(script)
        progress = []
        caller = threading.get_ident()
        with process:
            data, cancelled = read_tool_output(process, CancellationToken(), lambda n: progress.append((n, threading.get_ident())))
        self.assertIn((57, caller), progress)
        self.assertFalse(cancelled)
        self.assertTrue(data.rstrip().endswith(b"done"))
        self.assertLessEqual(len(data), HEAD_BYTES + TAIL_BYTES)

    def test_cancel_terminates_child_and_closes_streams(self):
        token = CancellationToken()
        process = self._process("import time;time.sleep(30)")
        with process:
            _, stopped = read_tool_output(process, token, lambda _value: token.cancel())
            self.assertTrue(stopped)
            self.assertIsNotNone(process.poll())
            self.assertTrue(process.stdout.closed and process.stderr.closed)
