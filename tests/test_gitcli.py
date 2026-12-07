import pytest

from gitpane.gitcli import GitError, git


def test_git_error_message(make_repo):
    repo = make_repo()
    with pytest.raises(GitError) as e:
        git(repo, "checkout", "nope")
    assert "nope" in e.value.message


def test_git_output(make_repo):
    repo = make_repo()
    assert git(repo, "rev-parse", "--is-inside-work-tree").strip() == "true"
