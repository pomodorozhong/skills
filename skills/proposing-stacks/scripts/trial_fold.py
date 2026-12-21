#!/usr/bin/env python3
"""Trial-fold the review branch's fixes and map the result back to each PR.

Usage: trial_fold.py [-C REPO] [--tmp-dir DIR] BASE REVIEW BRANCH [BRANCH ...]

BASE is the stack's base commit, REVIEW the review branch, and the BRANCHes
are the PR branches, bottom first. The PR branches must still be unchanged:
each holds its PR's commits on top of the branch below it, and REVIEW holds the
fix commits (`fixup!` or `amend!` plus a commit's full hash) on top of the top
branch. Each `amend!` commit carries the new message after its subject line.
`squash!` commits are refused: the real fold would stop in an editor to combine
their messages.

Folds the fixes with `git rebase -i --autosquash --no-update-refs` in a
temporary detached worktree under DIR (default: the system temporary folder),
removes the worktree, and changes no branch. Prints one line per PR branch,
`<branch> <new last commit> <commit count>`, after a first line `folded`. The
folded commits stay in the repository until Git prunes unreachable objects,
so the checks can run on each new last commit from a worktree of their own.

On a conflict, prints `conflict`, the commit being applied and the PR branch
it belongs to, and the conflicting files, aborts the rebase, and removes the
worktree.

Exit status: 0 when the fold is clean, 1 on a conflict, 2 on bad input, such as
a fix commit that names no commit in the stack, a `squash!` commit, or an
`amend!` commit with no new message.

Standard library only, so it runs wherever Python 3.8 or later runs.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile

FIX_SUBJECT = re.compile(r'^(fixup|amend|squash)! (\S+)')


class InputError(Exception):
    pass


def git(repo, *args, check=True, env=None):
    result = subprocess.run(['git', '-C', repo, *args], capture_output=True, text=True, env=env)
    if check and result.returncode != 0:
        raise InputError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result


def rev(repo, name):
    return git(repo, 'rev-parse', '--verify', '--quiet', name + '^{commit}').stdout.strip()


def tree(repo, name):
    return git(repo, 'rev-parse', name + '^{tree}').stdout.strip()


def commits(repo, lower, upper):
    """Commits in lower..upper, oldest first, as (hash, subject) pairs."""
    out = git(repo, 'log', '--reverse', '--format=%H %s', f'{lower}..{upper}').stdout
    return [tuple(line.split(' ', 1)) if ' ' in line else (line, '') for line in out.splitlines()]


def read_stack(repo, base, review, branches):
    """Return each PR's commits and the fix commits, checking the stack's shape."""
    tips = []
    for name in [base, review, *branches]:
        try:
            tips.append(rev(repo, name))
        except InputError:
            raise InputError(f'{name} is not a commit')
    base_hash, review_hash, branch_hashes = tips[0], tips[1], tips[2:]

    prs = []
    lower = base_hash
    for name, tip in zip(branches, branch_hashes):
        if git(repo, 'merge-base', '--is-ancestor', lower, tip, check=False).returncode != 0:
            raise InputError(f'{name} is not built on the branch below it')
        pr_commits = commits(repo, lower, tip)
        if not pr_commits:
            raise InputError(f'{name} has no commits of its own')
        if git(repo, 'rev-list', '--merges', '--count', f'{lower}..{tip}').stdout.strip() != '0':
            raise InputError(f'{name} has merge commits')
        for _, subject in pr_commits:
            if FIX_SUBJECT.match(subject):
                raise InputError(f'{name} already has a fix commit: {subject}')
        prs.append((name, pr_commits))
        lower = tip

    if git(repo, 'merge-base', '--is-ancestor', lower, review_hash, check=False).returncode != 0:
        raise InputError(f'{review} is not built on {branches[-1]}')
    fixes = commits(repo, lower, review_hash)
    for fix_hash, subject in fixes:
        match = FIX_SUBJECT.match(subject)
        if not match:
            raise InputError(f'{fix_hash[:12]} on {review} is not a fix commit: {subject}')
        if not owner(prs, match.group(2)):
            raise InputError(f'{fix_hash[:12]} ({subject}) names no commit in the stack by its full hash')
        if match.group(1) == 'squash':
            raise InputError(f'{fix_hash[:12]} ({subject}) is a squash! commit, whose fold opens an editor;'
                             ' make it a fixup! commit, or an amend! commit to change the message')
        if match.group(1) == 'amend' and not git(repo, 'log', '-1', '--format=%b', fix_hash).stdout.strip():
            raise InputError(f'{fix_hash[:12]} ({subject}) is an amend! commit with no new message after its'
                             ' subject, so the fold would leave the commit with an empty message')
    return base_hash, review_hash, prs, fixes


def owner(prs, commit_hash):
    """The PR branch holding the commit with this full hash, or None."""
    for name, pr_commits in prs:
        if any(h == commit_hash for h, _ in pr_commits):
            return name
    return None


def owner_of_applied(prs, fixes, commit_hash):
    for fix_hash, subject in fixes:
        if fix_hash == commit_hash:
            return owner(prs, FIX_SUBJECT.match(subject).group(2))
    return owner(prs, commit_hash)


def trial_fold(repo, base, review, branches, tmp_dir=None):
    """Fold the fixes in a temporary worktree. Return (exit status, output lines)."""
    base_hash, review_hash, prs, fixes = read_stack(repo, base, review, branches)
    parent = tempfile.mkdtemp(prefix='trial-fold-', dir=tmp_dir)
    worktree = os.path.join(parent, 'worktree')
    git(repo, 'worktree', 'add', '--detach', worktree, review_hash)
    try:
        env = dict(os.environ, GIT_SEQUENCE_EDITOR=':', GIT_EDITOR=':')
        result = git(worktree, '-c', 'core.editor=:', 'rebase', '-i', '--autosquash',
                     '--no-update-refs', base_hash, check=False, env=env)
        if result.returncode != 0:
            applied = git(worktree, 'rev-parse', '--verify', '--quiet', 'REBASE_HEAD', check=False).stdout.strip()
            files = git(worktree, 'diff', '--name-only', '--diff-filter=U', check=False).stdout.split()
            if not applied:
                raise InputError(f'the trial rebase failed: {(result.stderr or result.stdout).strip()}')
            subject = git(worktree, 'log', '-1', '--format=%s', applied).stdout.strip()
            git(worktree, 'rebase', '--abort', check=False)
            lines = ['conflict',
                     f'applying {applied[:12]} {subject}',
                     f'belongs to {owner_of_applied(prs, fixes, applied) or "no PR branch"}',
                     'files: ' + (', '.join(files) or 'none listed')]
            return 1, lines

        folded = git(worktree, 'rev-list', '--reverse', f'{base_hash}..HEAD').stdout.split()
        expected = sum(len(pr_commits) for _, pr_commits in prs)
        if len(folded) != expected:
            raise InputError(f'the fold left {len(folded)} commits, expected {expected}: a fix commit was not folded')
        if tree(worktree, 'HEAD') != tree(repo, review_hash):
            raise InputError('the folded tree differs from the review branch')
        lines = ['folded']
        position = 0
        for name, pr_commits in prs:
            position += len(pr_commits)
            lines.append(f'{name} {folded[position - 1]} {len(pr_commits)}')
        return 0, lines
    finally:
        git(worktree, 'rebase', '--abort', check=False)
        git(repo, 'worktree', 'remove', '--force', worktree, check=False)
        shutil.rmtree(parent, ignore_errors=True)
        git(repo, 'worktree', 'prune', check=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('-C', dest='repo', default='.', help='the repository (default: the current folder)')
    parser.add_argument('--tmp-dir', help='where to put the temporary worktree, such as the scratchpad')
    parser.add_argument('base', help="the stack's base commit")
    parser.add_argument('review', help='the review branch')
    parser.add_argument('branches', nargs='+', metavar='branch', help='the PR branches, bottom first')
    args = parser.parse_args(argv)
    try:
        status, lines = trial_fold(args.repo, args.base, args.review, args.branches, args.tmp_dir)
    except InputError as error:
        print(f'error: {error}', file=sys.stderr)
        return 2
    print('\n'.join(lines))
    return status


if __name__ == '__main__':
    sys.exit(main())
