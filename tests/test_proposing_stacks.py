"""Fixture tests for skills/proposing-stacks/scripts/trial_fold.py.

Each test builds a throwaway repository with a stack of PR branches and a
review branch of fix commits, then runs the script on it.
Run from the repo root: python3 -m unittest discover tests
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / 'skills' / 'proposing-stacks' / 'scripts' / 'trial_fold.py'

GIT_ENV = dict(os.environ, GIT_AUTHOR_NAME='Test', GIT_AUTHOR_EMAIL='test@example.com',
               GIT_COMMITTER_NAME='Test', GIT_COMMITTER_EMAIL='test@example.com',
               GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')


class TrialFoldTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='proposing-stacks-test-')
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name) / 'repo'
        self.tmp = Path(temp.name) / 'scratch'
        self.tmp.mkdir()
        self.git('init', '-q', '-b', 'main', str(self.repo), cwd=temp.name)
        self.commit('README', 'base\n', 'chore: start')
        self.base = self.head()

    def git(self, *args, cwd=None):
        result = subprocess.run(['git', *args], cwd=cwd or self.repo, env=GIT_ENV,
                                capture_output=True, text=True, check=True)
        return result.stdout.strip()

    def head(self):
        return self.git('rev-parse', 'HEAD')

    def commit(self, path, text, message, *more):
        (self.repo / path).write_text(text)
        self.git('add', path)
        self.git('commit', '-q', '-m', message, *[part for m in more for part in ('-m', m)])
        return self.head()

    def build_stack(self):
        """Two PRs: pr-1 with two commits, pr-2 with one, and a review branch."""
        self.git('switch', '-q', '-c', 'pr-1')
        self.a1 = self.commit('a.txt', 'a\n', 'feat: add a')
        self.a2 = self.commit('a2.txt', 'a2\n', 'feat: add a2')
        self.git('switch', '-q', '-c', 'pr-2')
        self.b1 = self.commit('b.txt', 'b\n', 'feat: add b')
        self.git('switch', '-q', '-c', 'review')

    def run_script(self, *branches):
        result = subprocess.run([sys.executable, str(SCRIPT), '-C', str(self.repo), '--tmp-dir', str(self.tmp),
                                 self.base, 'review', *(branches or ('pr-1', 'pr-2'))],
                                capture_output=True, text=True, env=GIT_ENV)
        return result.returncode, result.stdout.splitlines(), result.stderr

    def tips(self):
        return {b: self.git('rev-parse', b) for b in ('pr-1', 'pr-2', 'review')}

    def assert_cleaned_up(self):
        self.assertEqual(list(self.tmp.iterdir()), [])
        self.assertEqual(len(self.git('worktree', 'list').splitlines()), 1)

    def test_maps_each_pr_to_its_folded_last_commit(self):
        self.build_stack()
        self.commit('a.txt', 'a fixed\n', f'fixup! {self.a1}')
        self.commit('b.txt', 'b fixed\n', f'fixup! {self.b1}')
        before = self.tips()
        code, out, err = self.run_script()
        self.assertEqual(code, 0, err)
        self.assertEqual(out[0], 'folded')
        tips = dict((line.split()[0], line.split()[1:]) for line in out[1:])
        self.assertEqual(tips['pr-1'][1], '2')
        self.assertEqual(tips['pr-2'][1], '1')
        pr1, pr2 = tips['pr-1'][0], tips['pr-2'][0]
        self.assertEqual(self.git('show', f'{pr1}:a.txt'), 'a fixed')
        self.assertEqual(self.git('log', '--format=%s', '-1', pr1), 'feat: add a2')
        self.assertEqual(self.git('rev-parse', f'{pr2}^{{tree}}'), self.git('rev-parse', 'review^{tree}'))
        self.assertEqual(self.git('rev-list', '--count', f'{self.base}..{pr2}'), '3')
        self.assertEqual(self.tips(), before)
        self.assert_cleaned_up()

    def test_amend_replaces_the_message(self):
        self.build_stack()
        self.commit('a.txt', 'a fixed\n', f'amend! {self.a1}', 'feat: add a, fixed')
        code, out, err = self.run_script()
        self.assertEqual(code, 0, err)
        pr1 = out[1].split()[1]
        self.assertEqual(self.git('log', '--format=%s', f'{self.base}..{pr1}').splitlines(),
                         ['feat: add a2', 'feat: add a, fixed'])

    def test_does_not_move_branches_with_update_refs_set(self):
        self.build_stack()
        self.git('config', 'rebase.updateRefs', 'true')
        self.commit('a.txt', 'a fixed\n', f'fixup! {self.a1}')
        before = self.tips()
        code, _, err = self.run_script()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.tips(), before)

    def test_conflict_names_the_pr_and_cleans_up(self):
        self.build_stack()
        self.git('switch', '-q', 'pr-2')
        self.git('reset', '-q', '--hard', 'pr-1')
        self.b1 = self.commit('a.txt', 'a from pr-2\n', 'feat: change a')
        self.git('switch', '-q', '-C', 'review')
        self.commit('a.txt', 'a fixed\n', f'fixup! {self.a1}')
        code, out, err = self.run_script()
        self.assertEqual(code, 1, err)
        self.assertEqual(out[0], 'conflict')
        self.assertIn(f'fixup! {self.a1}', out[1])
        self.assertEqual(out[2], 'belongs to pr-1')
        self.assertEqual(out[3], 'files: a.txt')
        self.assert_cleaned_up()

    def test_fix_naming_a_commit_outside_the_stack_is_refused(self):
        self.build_stack()
        self.commit('a.txt', 'a fixed\n', f'fixup! {self.base}')
        code, _, err = self.run_script()
        self.assertEqual(code, 2)
        self.assertIn('names no commit in the stack', err)
        self.assert_cleaned_up()

    def test_fix_named_by_subject_is_refused(self):
        self.build_stack()
        self.commit('a.txt', 'a fixed\n', 'fixup! feat: add a')
        code, _, err = self.run_script()
        self.assertEqual(code, 2)
        self.assertIn('full hash', err)

    def test_squash_fix_is_refused(self):
        self.build_stack()
        self.commit('a.txt', 'a fixed\n', f'squash! {self.a1}')
        code, _, err = self.run_script()
        self.assertEqual(code, 2)
        self.assertIn('squash!', err)
        self.assert_cleaned_up()

    def test_amend_without_a_new_message_is_refused(self):
        self.build_stack()
        self.commit('a.txt', 'a fixed\n', f'amend! {self.a1}')
        code, _, err = self.run_script()
        self.assertEqual(code, 2)
        self.assertIn('empty message', err)
        self.assert_cleaned_up()

    def test_review_commit_that_is_not_a_fix_is_refused(self):
        self.build_stack()
        self.commit('c.txt', 'c\n', 'feat: add c')
        code, _, err = self.run_script()
        self.assertEqual(code, 2)
        self.assertIn('not a fix commit', err)

    def test_branches_out_of_order_are_refused(self):
        self.build_stack()
        self.commit('a.txt', 'a fixed\n', f'fixup! {self.a1}')
        code, _, err = self.run_script('pr-2', 'pr-1')
        self.assertEqual(code, 2)
        self.assertIn('not built on the branch below it', err)


if __name__ == '__main__':
    unittest.main()
