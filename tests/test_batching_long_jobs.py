"""The batching-long-jobs run template, run for real in temporary run folders with short steps.

Run from the repo root: python3 -m unittest discover tests
"""
import os
import pty
import select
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

    def run_script(self, *args):
        env = dict(os.environ, PATH='/usr/bin:/bin')  # no caffeinate or osascript from the test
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
        self.assertIn('2 attempt(s)', (self.folder / 'report.txt').read_text())
        self.assertIn('All steps done', self.run_script('--progress').stdout)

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

    def test_dry_run_shows_each_step_and_runs_nothing(self):
        make_run(self.folder, '\n'.join([
            'ready "Later" ok "First"',
            'step "First" out/first 5 whole sh -c \'touch "$STEP_OUT/x"\'',
            'step "Later" out/later 5 checkpoints true',
            '',
        ]))
        result = self.run_script('--dry-run')
        self.assertEqual(result.returncode, 0, result.stdout)
        # The lines and report a run prints, with expected values, and nothing else.
        self.assertIn('First (whole, about 5 min) -> ' + str(self.folder / 'out/first') + '\n', result.stdout)
        self.assertIn('Later (checkpoints', result.stdout)  # ready, since First would run before it
        self.assertNotIn('touch', result.stdout)
        self.assertIn('Run report: ' + self.folder.name + ' (dry run: expected)', result.stdout)
        self.assertRegex(result.stdout, r'First +would run +5m00s')
        self.assertRegex(result.stdout, r'Total +10m00s')
        self.assertFalse((self.folder / 'report.txt').exists())
        self.assertFalse((self.folder / 'steps.tsv').exists())
        self.assertFalse((self.folder / 'out').exists())
        # A step that isn't ready makes the dry run fail, so an agent can rely on the exit code.
        make_run(self.folder, 'ready "Blocked" test -d "$RUN_DIR/missing"\nstep "Blocked" out/b 1 whole true\n')
        result = self.run_script('--dry-run')
        self.assertEqual(result.returncode, 1)
        self.assertIn('Blocked: skipped (not ready)', result.stdout)
        self.assertRegex(result.stdout, r'Blocked +skipped \(not ready\)')
        self.assertEqual(self.run_script('--for', '60').returncode, 2)  # no time limit: the run goes until it's done

    def test_progress_shows_the_running_step_and_a_second_run_refuses(self):
        make_run(self.folder, '\n'.join([
            'step "Quick" out/quick 1 whole true',
            'step "Slow" out/slow 1 checkpoints sh -c \'echo "half way"; touch "$STEP_OUT/part-1"; sleep 30\'',
            'step "Last" out/last 1 whole true',
            '',
        ]))
        process = subprocess.Popen([str(self.folder / 'run.sh')], cwd=self.folder,
                                   env=dict(os.environ, PATH='/usr/bin:/bin'),
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(process.kill)
        time.sleep(3)
        progress = self.run_script('--progress').stdout
        self.assertRegex(progress, r'done +Quick')
        self.assertRegex(progress, r'running +Slow')
        self.assertRegex(progress, r'done +Quick .*\(estimate 1 min\)')
        self.assertRegex(progress, r'last output \d\S* ago: half way')  # the running step's last output, and when
        self.assertIn('1 file(s) in ' + str(self.folder / 'out/slow'), progress)
        self.assertIn('stopping now loses only the work since its last save', progress)
        self.assertRegex(progress, r'to do +Last')
        self.assertIn('Expected end', progress)
        second = self.run_script()
        self.assertEqual(second.returncode, 1)
        self.assertIn('Already running', second.stderr)
        process.send_signal(signal.SIGINT)
        process.wait(timeout=20)
        progress = self.run_script('--progress').stdout
        self.assertIn('not running', progress)
        self.assertIn('last try: stopped by you; resumes', progress)
        self.assertFalse((self.folder / 'running').exists())

    def test_progress_shows_a_step_that_failed_in_this_attempt_as_failed(self):
        # Between "Broken" and "Next", Next's readiness check keeps the run going with no step running.
        make_run(self.folder, '\n'.join([
            'ready "Next" after "Broken" sleep 4',
            'step "Broken" out/broken 30 whole false',
            'step "Next" out/next 1 whole sleep 4',
            '',
        ]))
        process = subprocess.Popen([str(self.folder / 'run.sh')], cwd=self.folder,
                                   env=dict(os.environ, PATH='/usr/bin:/bin'),
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(process.kill)
        time.sleep(3)
        between = self.run_script('--progress').stdout
        time.sleep(4)
        during = self.run_script('--progress').stdout
        process.wait(timeout=20)
        for progress in between, during:
            # The run won't come back to Broken in this attempt, so it isn't to do, and its 30 minutes aren't counted.
            self.assertRegex(progress, r'failed +Broken +whole +failed \(1\) in this attempt; the next \./run\.sh retries it')
            self.assertNotRegex(progress, r'to do +Broken')
            self.assertRegex(progress, r'Expected end: .*, in about (\d+s|[01]m\d\ds)\.')
        self.assertRegex(between, r'to do +Next')
        self.assertRegex(during, r'running +Next')
        self.assertIn('to do    Broken', self.run_script('--progress').stdout)  # once the run ends, ./run.sh retries it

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
        self.assertIn('not started (run stopped)', (self.folder / 'report.txt').read_text())
        make_run(self.folder, 'step "Slow" out/slow 1 checkpoints true\nstep "After" out/after 1 whole true\n')
        shown = self.run_script().stdout
        # The terminal shows each step's newest result; report.txt keeps every attempt.
        self.assertNotIn('not started', shown)
        self.assertNotIn('stopped by you', shown)
        self.assertRegex(shown, r'Slow +ok')
        self.assertRegex(shown, r'After +ok')
        history = (self.folder / 'report.txt').read_text()
        self.assertIn('Slow (try 1)', history)
        self.assertRegex(history, r'After \(try 1\) +not started \(run stopped\)')
        self.assertIn('After (try 2)', history)

    def test_a_step_that_asks_a_question_does_not_wait_for_an_answer(self):
        # Run in a real terminal: there a step reading it would be stopped by SIGTTIN and the run would hang.
        make_run(self.folder, 'step "Ask" out/ask 1 whole sh -c \'read answer; echo "[$answer]" > "$STEP_OUT/a"\'\n')
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(self.folder)
            os.environ['PATH'] = '/usr/bin:/bin'
            os.execv(str(self.folder / 'run.sh'), ['run.sh'])
        deadline = time.time() + 15
        while time.time() < deadline:
            if select.select([fd], [], [], 0.2)[0]:
                try:
                    os.read(fd, 4096)
                except OSError:
                    pass
            done, _ = os.waitpid(pid, os.WNOHANG)
            if done:
                break
        else:
            os.killpg(pid, signal.SIGKILL)
            os.waitpid(pid, 0)
        os.close(fd)
        self.assertTrue(done, 'the run waited for input')
        self.assertEqual((self.folder / 'out/ask/a').read_text(), '[]\n')

    def test_ctrl_c_stops_a_step_that_is_paused(self):
        make_run(self.folder, 'step "Paused" out/paused 1 checkpoints sh -c \'echo $$ > "$RUN_DIR/step.pid"; kill -STOP $$\'\n')
        process = subprocess.Popen([str(self.folder / 'run.sh')], cwd=self.folder,
                                   env=dict(os.environ, PATH='/usr/bin:/bin'),
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(process.kill)
        time.sleep(2)
        process.send_signal(signal.SIGINT)
        process.wait(timeout=10)
        self.assertEqual([r[1:] for r in rows(self.folder)], [('Paused', 'stopped by you; resumes')])
        step_pid = int((self.folder / 'step.pid').read_text())
        for _ in range(50):  # the paused step was woken and stopped, not left behind paused
            try:
                os.kill(step_pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.1)
        else:
            os.kill(step_pid, signal.SIGKILL)
            self.fail('the paused step was left running')

    def kill_step(self):
        """Kill the step whose process ID is in step.pid, if it is still running."""
        try:
            os.kill(int((self.folder / 'step.pid').read_text()), signal.SIGKILL)
        except (FileNotFoundError, ValueError, ProcessLookupError):
            pass

    def stop_a_step_that_ignores_term(self, grace, interrupts):
        """Run a step that ignores SIGTERM with STOP_GRACE set to `grace`, and send SIGINT after each delay in `interrupts`."""
        script = make_run(self.folder, 'step "Stubborn" out/s 1 whole sh -c \'trap "" TERM; echo $$ > "$RUN_DIR/step.pid"; '
                                       'while :; do sleep 1; done\'\nstep "After" out/after 1 whole true\n')
        script.write_text(script.read_text().replace('STOP_GRACE=10', 'STOP_GRACE=%d' % grace))
        process = subprocess.Popen([str(script)], cwd=self.folder, env=dict(os.environ, PATH='/usr/bin:/bin'),
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(process.kill)
        self.addCleanup(self.kill_step)
        for delay in interrupts:
            time.sleep(delay)
            process.send_signal(signal.SIGINT)
        output, _ = process.communicate(timeout=15)
        step_pid = int((self.folder / 'step.pid').read_text())
        for _ in range(20):
            try:
                os.kill(step_pid, 0)
            except ProcessLookupError:
                break
            time.sleep(0.1)
        else:
            self.fail('the step that ignores SIGTERM was left running')
        self.assertIn('Stubborn: still going after Ctrl-C, killed', output)
        self.assertIn('Run report', output)
        self.assertEqual([r[1:] for r in rows(self.folder)],
                         [('Stubborn', 'stopped by you'), ('After', 'not started (run stopped)')])

    def test_ctrl_c_kills_a_step_that_ignores_sigterm_after_a_grace_period(self):
        started = time.time()
        self.stop_a_step_that_ignores_term(2, [2])
        self.assertGreaterEqual(time.time() - started, 2 + 2)  # it got STOP_GRACE seconds to end on its own

    def test_a_second_ctrl_c_kills_a_step_that_ignores_sigterm_at_once(self):
        started = time.time()
        self.stop_a_step_that_ignores_term(60, [2, 1.5])
        self.assertLess(time.time() - started, 12)  # long before its 60 second grace period ends

    def test_usage_shows_every_line_with_the_grace_period(self):
        script = make_run(self.folder, 'step "Quick" out/quick 1 whole true\n')
        script.write_text(script.read_text().replace('STOP_GRACE=10', 'STOP_GRACE=7'))
        result = self.run_script('--no-such-option')
        self.assertEqual(result.returncode, 2)
        self.assertIn('(exit 1 if a step isn\'t ready)', result.stderr)  # a continuation line
        self.assertIn('A step still going 7 seconds later, or at a second Ctrl-C, is killed', result.stderr)
        self.assertNotIn('STOP_GRACE', result.stderr)
        self.assertEqual(rows(self.folder), [])

    def test_an_attempt_cut_off_by_a_crash_still_counts(self):
        make_run(self.folder, 'step "Quick" out/quick 1 whole true\n'
                              'step "Slow" out/slow 1 checkpoints sh -c \'echo $$ > "$RUN_DIR/step.pid"; exec sleep 30\'\n')
        process = subprocess.Popen([str(self.folder / 'run.sh')], cwd=self.folder,
                                   env=dict(os.environ, PATH='/usr/bin:/bin'),
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(process.kill)
        time.sleep(2)
        process.kill()  # like a reboot: no trap runs
        process.wait()
        os.kill(int((self.folder / 'step.pid').read_text()), signal.SIGKILL)
        make_run(self.folder, 'step "Quick" out/quick 1 whole true\nstep "Slow" out/slow 1 checkpoints true\n')
        self.assertEqual(self.run_script().returncode, 0)
        attempts = [line.split('\t') for line in (self.folder / 'attempts.tsv').read_text().splitlines()]
        self.assertEqual([a[0] for a in attempts], ['1', '2'])
        self.assertGreaterEqual(int(attempts[0][2]), int(attempts[0][1]))  # the cut-off attempt kept an end time
        self.assertEqual(rows(self.folder), [('1', 'Quick', 'ok'), ('2', 'Slow', 'ok')])
        self.assertIn('2 attempt(s)', (self.folder / 'report.txt').read_text())

    def test_a_running_file_whose_process_id_was_reused_is_stale(self):
        # After a reboot or a hard kill, `running` stays behind and its process ID can belong to another program.
        make_run(self.folder, 'step "Quick" out/quick 1 whole true\n')
        other = subprocess.Popen(['sleep', '30'])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        (self.folder / 'running').write_text('%d\t1\t%d\n' % (other.pid, int(time.time())))
        self.assertIn('not running', self.run_script('--progress').stdout)
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(rows(self.folder), [('1', 'Quick', 'ok')])
        self.assertFalse((self.folder / 'running').exists())


    def test_without_a_working_ps_a_live_process_counts_as_running(self):
        # A minimal system may have no ps, or one without -o or -p: then the run can't tell a reused process ID apart.
        make_run(self.folder, 'step "Quick" out/quick 1 whole true\n')
        other = subprocess.Popen(['sleep', '30'])
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        (self.folder / 'running').write_text('%d\t1\t%d\n' % (other.pid, int(time.time())))
        bin_dir = self.folder / 'bin'
        bin_dir.mkdir()
        (bin_dir / 'ps').write_text('#!/bin/sh\necho "ps: unknown option" >&2\nexit 1\n')
        (bin_dir / 'ps').chmod(0o755)
        result = subprocess.run([str(self.folder / 'run.sh')], cwd=self.folder, capture_output=True, text=True,
                                env=dict(os.environ, PATH='%s:/usr/bin:/bin' % bin_dir), timeout=60)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn('Already running', result.stderr)
        self.assertEqual(rows(self.folder), [])

if __name__ == '__main__':
    unittest.main()
