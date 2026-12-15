import os
import subprocess

from seh.ci import git_diff


def test_semantic_diff_against_git_commit(tmp_path):
    env = dict(os.environ, GIT_AUTHOR_NAME="SEH Test", GIT_AUTHOR_EMAIL="test@example.invalid", GIT_COMMITTER_NAME="SEH Test", GIT_COMMITTER_EMAIL="test@example.invalid")
    def git(*args):
        subprocess.run(["git", "-C", str(tmp_path), *args], env=env, check=True, capture_output=True)
    git("init")
    project = tmp_path / "model/project"
    project.mkdir(parents=True)
    path = project / "test.capella"
    path.write_text('<root id="root"><function id="f" name="Before"/></root>')
    git("add", ".")
    git("commit", "-m", "Test-only baseline")
    path.write_text('<root id="root"><function id="f" name="After"/></root>')
    report = git_diff(tmp_path, "HEAD")
    assert report["model"]["semantic"]["changed"]
    assert not report["model"]["semantic"]["removed"]
