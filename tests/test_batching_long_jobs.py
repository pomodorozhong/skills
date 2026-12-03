"""The batching-long-jobs run template, run for real in temporary run folders with short steps.

Run from the repo root: python3 -m unittest discover tests
"""
import os
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parent.parent / 'skills/batching-long-jobs/assets/run.sh'
MARKER = '# ---- steps'


def make_run(folder, steps):
    """A run folder holding the template with its example steps replaced by `steps`."""
    text = TEMPLATE.read_text()
    script = folder / 'run.sh'
    script.write_text(text[:text.index(MARKER)] + MARKER + '\n' + steps)
    script.chmod(0o755)
    return script


def rows(folder):
    """steps.tsv as (attempt, step, status) tuples."""
    path = folder / 'steps.tsv'
    if not path.exists():
        return []
    return [tuple(line.split('\t')[:3]) for line in path.read_text().splitlines()]


class RunTemplateTests(unittest.TestCase):
    def setUp(self):
        if shutil.which('bash') is None:
            self.skipTest('needs bash')
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)

    def run_script(self, *args, deadline=None):
        env = dict(os.environ, PATH='/usr/bin:/bin')  # no caffeinate or osascript from the test
        if deadline is not None:
            env['RUN_DEADLINE'] = str(int(time.time()) + deadline)
        return subprocess.run([str(self.folder / 'run.sh'), *args], cwd=self.folder, env=env,
                              capture_output=True, text=True, timeout=60)

    def test_template_parses_and_its_example_runs(self):
        shutil.copy(TEMPLATE, self.folder / 'run.sh')
        self.assertEqual(subprocess.run(['bash', '-n', str(self.folder / 'run.sh')]).returncode, 0)
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual([r[2] for r in rows(self.folder)], ['ok', 'ok'])

    def test_steps_outputs_report_and_resume(self):
        make_run(self.folder, '\n'.join([
            'step "First" out/first 1 whole sh -c \'echo a > "$STEP_OUT/a.txt"\'',
            'step "Second" out/second 1 whole sh -c \'test -f "$RUN_DIR/second-ok"\'',
            'step "Third" out/third 1 checkpoints sh -c \'touch "$STEP_OUT/c"\'',
            '',
        ]))
        self.run_script()
        self.assertEqual(rows(self.folder), [('1', 'First', 'ok'), ('1', 'Second', 'failed (1)'), ('1', 'Third', 'ok')])
        self.assertTrue((self.folder / 'out/first/a.txt').exists())  # each step writes to its own folder
        self.assertTrue((self.folder / 'out/third/c').exists())
        report = (self.folder / 'report.txt').read_text()
        self.assertIn('Total', report)
        self.assertIn(str(self.folder / 'out/second'), report)
        # A second attempt reruns only the step that didn't finish, and the report covers both attempts.
        (self.folder / 'second-ok').touch()
        result = self.run_script()
        self.assertIn('First: finished in an earlier attempt', result.stdout)
        self.assertEqual(rows(self.folder)[-1], ('2', 'Second', 'ok'))
        self.assertIn('Second (try 2)', (self.folder / 'report.txt').read_text())
        self.assertIn('2 attempt(s)', self.run_script('--status').stdout)

    def test_readiness_checks_run_at_the_steps_turn(self):
        make_run(self.folder, '\n'.join([
            'ready "Build" test -d "$RUN_DIR/missing"',
            'ready "Use" ok "Prepare"',
            'step "Prepare" out/prepare 1 whole true',
            'step "Build" out/build 1 whole true',
            'step "Use" out/use 1 whole true',
            '',
        ]))
        self.run_script()
        self.assertEqual([r[1:] for r in rows(self.folder)],
                         [('Prepare', 'ok'), ('Build', 'skipped (not ready)'), ('Use', 'ok')])
        # A step that didn't start gets no output folder, and the report says so.
        self.assertFalse((self.folder / 'out/build').exists())
        self.assertTrue((self.folder / 'out/use').is_dir())
        self.assertIn(str(self.folder / 'out/build') + ' (not created)', (self.folder / 'report.txt').read_text())

    def test_deadline_skips_whole_steps_and_stops_checkpointed_ones(self):
        make_run(self.folder, '\n'.join([
            'step "Too long" out/long 5 whole true',
            'step "Short" out/short 0 whole true',
            'step "Resumable" out/resumable 60 checkpoints sleep 30',
            '',
        ]))
        plan = self.run_script('--check', deadline=4).stdout
        self.assertIn('Too long', plan)
        self.assertIn('stopped at the deadline', plan)
        self.assertFalse((self.folder / 'steps.tsv').exists())  # --check runs nothing
        started = time.time()
        self.run_script(deadline=4)
        self.assertLess(time.time() - started, 20)
        self.assertEqual([r[1:] for r in rows(self.folder)],
                         [('Too long', 'skipped (no time)'), ('Short', 'ok'),
                          ('Resumable', 'stopped at deadline; resumes')])

    def test_the_deadline_is_set_in_the_script(self):
        shutil.copy(TEMPLATE, self.folder / 'run.sh')
        # The example's 120 minutes fit the 45-minute whole step, then stop the 90-minute checkpointed one.
        plan = self.run_script('--check').stdout
        self.assertIn('stopped at the deadline', plan)
        self.assertEqual(self.run_script('--for', '60').returncode, 2)  # no time options on the command line
        self.assertFalse((self.folder / 'steps.tsv').exists())

    def test_ctrl_c_stops_the_step_and_the_rest(self):
        make_run(self.folder, '\n'.join([
            'step "Slow" out/slow 1 checkpoints sleep 30',
            'step "After" out/after 1 whole true',
            '',
        ]))
        process = subprocess.Popen([str(self.folder / 'run.sh')], cwd=self.folder,
                                   env=dict(os.environ, PATH='/usr/bin:/bin'),
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        time.sleep(2)
        process.send_signal(signal.SIGINT)
        output, _ = process.communicate(timeout=20)
        self.assertIn('Run report', output)
        self.assertEqual([r[1:] for r in rows(self.folder)],
                         [('Slow', 'stopped by you; resumes'), ('After', 'not started (run stopped)')])


if __name__ == '__main__':
    unittest.main()
