"""Exercise the actual Windows lock across processes, including crash recovery."""
import os
from pathlib import Path
import subprocess
import sys
import unittest
import uuid


ROOT = Path(__file__).resolve().parent.parent
CHILD = '''
import sys
from core.single_instance import SingleInstance
gate = SingleInstance(sys.argv[1])
print(gate.is_primary, flush=True)
for command in sys.stdin:
    command = command.strip()
    if command == 'show':
        gate.request_show()
        print('sent', flush=True)
    elif command == 'consume':
        print(gate.consume_show_request(), flush=True)
    elif command == 'exit':
        gate.close()
        break
'''


@unittest.skipUnless(os.name == 'nt', 'Windows native mutex and event')
class SingleInstanceTests(unittest.TestCase):
    def setUp(self):
        self.name = 'Local\\MultiBrowserSyncMaster.Test.' + uuid.uuid4().hex
        self.children = []

    def tearDown(self):
        for child in self.children:
            if child.poll() is None:
                child.stdin.write('exit\n')
                child.stdin.flush()
                child.wait(timeout=10)
            child.stdin.close()
            child.stdout.close()
            child.stderr.close()

    def launch(self):
        child = subprocess.Popen(
            [sys.executable, '-B', '-c', CHILD, self.name], cwd=ROOT,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.children.append(child)
        return child

    def command(self, child, value):
        child.stdin.write(value + '\n')
        child.stdin.flush()
        return child.stdout.readline().strip()

    def test_duplicate_notifies_owner_without_owning_lock(self):
        primary = self.launch()
        self.assertEqual(primary.stdout.readline().strip(), 'True')
        duplicate = self.launch()
        self.assertEqual(duplicate.stdout.readline().strip(), 'False')
        self.assertEqual(self.command(duplicate, 'show'), 'sent')
        self.assertEqual(self.command(primary, 'consume'), 'True')
        self.assertEqual(self.command(primary, 'consume'), 'False')

    def test_concurrent_launches_have_only_one_owner(self):
        children = [self.launch() for _ in range(8)]
        statuses = [child.stdout.readline().strip() for child in children]
        self.assertEqual(statuses.count('True'), 1)
        self.assertEqual(statuses.count('False'), 7)

    def test_normal_exit_allows_restart_even_with_duplicate_handle(self):
        primary = self.launch()
        self.assertEqual(primary.stdout.readline().strip(), 'True')
        duplicate = self.launch()
        self.assertEqual(duplicate.stdout.readline().strip(), 'False')
        primary.stdin.write('exit\n')
        primary.stdin.flush()
        primary.wait(timeout=10)
        replacement = self.launch()
        self.assertEqual(replacement.stdout.readline().strip(), 'True')

    def test_crash_does_not_leave_stale_lock(self):
        primary = self.launch()
        self.assertEqual(primary.stdout.readline().strip(), 'True')
        duplicate = self.launch()
        self.assertEqual(duplicate.stdout.readline().strip(), 'False')
        primary.kill()  # Only our isolated test process; simulate a crash.
        primary.wait(timeout=10)
        replacement = self.launch()
        self.assertEqual(replacement.stdout.readline().strip(), 'True')


if __name__ == '__main__':
    unittest.main()
