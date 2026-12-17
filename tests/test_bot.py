#    Copyright 2023 Red Hat, Inc.
#
#    Licensed under the Apache License, Version 2.0 (the "License"); you may
#    not use this file except in compliance with the License. You may obtain
#    a copy of the License at
#
#         http://www.apache.org/licenses/LICENSE-2.0
#
#    Unless required by applicable law or agreed to in writing, software
#    distributed under the License is distributed on an "AS IS" BASIS, WITHOUT
#    WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the
#    License for the specific language governing permissions and limitations
#    under the License.
import os
from unittest.mock import MagicMock, patch

import pytest
import requests

from rebasebot import cli, lifecycle_hooks
from rebasebot.bot import (
    PullRequestUpdateException,
    RepoException,
    _add_to_rebase,
    _is_pr_available,
    _is_pr_required,
    _report_result,
    _update_pr_body,
    _update_pr_title,
    notify_slack_error,
)
from rebasebot.github import GitHubBranch
from rebasebot.pr_body import build_pr_body
from rebasebot.prow import ProwJobContext
from rebasebot.rebase_summary import RebaseSummary
from rebasebot.slack import SlackNotifier, _build_slack_blocks

from .conftest import CommitBuilder


class TestGoMod:
    def _args_stub(_, repo_dir, source) -> MagicMock:
        args = MagicMock()
        args.source = source
        args.dest = GitHubBranch(repo_dir, "example", "foo", "dest")
        args.rebase = GitHubBranch(repo_dir, "example", "foo", "rebase")
        args.working_dir = repo_dir
        args.git_username = "unittest"
        args.git_email = "unit@test.org"
        return args

    def test_update_and_commit(self, tmp_go_app_repo, monkeypatch):
        repo_dir, repo = tmp_go_app_repo

        monkeypatch.chdir(repo_dir)
        os.system("go mod init example.com/foo")
        repo.git.add(all=True)
        repo.git.commit("-m", "Init go module")

        source = GitHubBranch(repo_dir, "example", "foo", repo.active_branch.name)
        repo.create_remote("source", source.url)
        repo.remotes.source.fetch(source.branch)

        lifecycle_hooks._setup_environment_variables(self._args_stub(repo_dir, source))
        update_go_modules_script = lifecycle_hooks.LifecycleHookScript("_BUILTIN_/update_go_modules.sh")
        update_go_modules_script()

        commits = list(repo.iter_commits())

        assert len(commits) == 3
        assert commits[0].message == "UPSTREAM: <drop>: Updating and vendoring go modules after an upstream rebase\n"

    def test_update_and_commit_go_workspace(self, tmp_go_app_repo, monkeypatch):
        repo_dir, repo = tmp_go_app_repo

        monkeypatch.chdir(repo_dir)
        os.system("go mod init example.com/foo")
        os.system("go mod tidy")
        os.system("go work init .")
        repo.git.add(all=True)
        repo.git.commit("-m", "Init go workspace")

        source = GitHubBranch(repo_dir, "example", "foo", repo.active_branch.name)
        repo.create_remote("source", source.url)
        repo.remotes.source.fetch(source.branch)

        lifecycle_hooks._setup_environment_variables(self._args_stub(repo_dir, source))
        update_go_modules_script = lifecycle_hooks.LifecycleHookScript("_BUILTIN_/update_go_modules.sh")
        update_go_modules_script()

        commits = list(repo.iter_commits())

        assert len(commits) == 3
        assert commits[0].message == "UPSTREAM: <drop>: Updating and vendoring go modules after an upstream rebase\n"

    def test_update_fails_on_broken_go_mod(self, tmp_go_app_repo, monkeypatch):
        repo_dir, repo = tmp_go_app_repo

        monkeypatch.chdir(repo_dir)
        os.system("go mod init example.com/foo")
        # Write an invalid go.mod that will cause go mod tidy to fail
        with open(os.path.join(repo_dir, "go.mod"), "w") as f:
            f.write("this is not a valid go.mod\n")
        repo.git.add(all=True)
        repo.git.commit("-m", "Init broken go module")

        source = GitHubBranch(repo_dir, "example", "foo", repo.active_branch.name)
        repo.create_remote("source", source.url)
        repo.remotes.source.fetch(source.branch)

        lifecycle_hooks._setup_environment_variables(self._args_stub(repo_dir, source))
        update_go_modules_script = lifecycle_hooks.LifecycleHookScript("_BUILTIN_/update_go_modules.sh")
        result = update_go_modules_script()

        assert result.return_code != 0

    # Test how the function handles an empty commit.
    # This should not error out and exit if working properly.
    def test_update_and_commit_empty(self, tmp_go_app_repo, monkeypatch):
        repo_dir, repo = tmp_go_app_repo

        monkeypatch.chdir(repo_dir)
        os.system("go mod init example.com/foo")
        os.system("go mod tidy")
        os.system("go mod vendor")
        repo.git.add(all=True)
        repo.git.commit("-m", "tidy and vendor go stuff")

        source = GitHubBranch(repo_dir, "example", "foo", repo.active_branch.name)
        repo.create_remote("source", source.url)
        repo.remotes.source.fetch(source.branch)

        lifecycle_hooks._setup_environment_variables(self._args_stub(repo_dir, source))
        update_go_modules_script = lifecycle_hooks.LifecycleHookScript("_BUILTIN_/update_go_modules.sh")
        update_go_modules_script()

        commits = list(repo.iter_commits())

        assert len(commits) == 2  # first commit came from the fixture
        assert commits[0].message == "tidy and vendor go stuff\n"


class TestGoModNoVendor:
    _COMMIT_MESSAGE = "UPSTREAM: <drop>: Updating go modules after an upstream rebase\n"

    def _args_stub(_, repo_dir, source) -> MagicMock:
        args = MagicMock()
        args.source = source
        args.dest = GitHubBranch(repo_dir, "example", "foo", "dest")
        args.rebase = GitHubBranch(repo_dir, "example", "foo", "rebase")
        args.working_dir = repo_dir
        args.git_username = "unittest"
        args.git_email = "unit@test.org"
        return args

    def test_update_and_commit_without_vendor(self, tmp_go_app_repo, monkeypatch):
        repo_dir, repo = tmp_go_app_repo

        monkeypatch.chdir(repo_dir)
        os.system("go mod init example.com/foo")
        repo.git.add(all=True)
        repo.git.commit("-m", "Init go module")

        source = GitHubBranch(repo_dir, "example", "foo", repo.active_branch.name)
        repo.create_remote("source", source.url)
        repo.remotes.source.fetch(source.branch)

        lifecycle_hooks._setup_environment_variables(self._args_stub(repo_dir, source))
        script = lifecycle_hooks.LifecycleHookScript("_BUILTIN_/update_go_modules_no_vendor.sh")
        result = script()

        assert result.return_code == 0
        commits = list(repo.iter_commits())
        assert len(commits) == 3
        assert commits[0].message == self._COMMIT_MESSAGE
        assert not os.path.isdir(os.path.join(repo_dir, "vendor"))

    def test_update_and_commit_go_workspace_without_vendor(self, tmp_go_app_repo, monkeypatch):
        repo_dir, repo = tmp_go_app_repo

        monkeypatch.chdir(repo_dir)
        os.system("go mod init example.com/foo")
        os.system("go work init .")
        repo.git.add(all=True)
        repo.git.commit("-m", "Init go workspace")

        source = GitHubBranch(repo_dir, "example", "foo", repo.active_branch.name)
        repo.create_remote("source", source.url)
        repo.remotes.source.fetch(source.branch)

        lifecycle_hooks._setup_environment_variables(self._args_stub(repo_dir, source))
        script = lifecycle_hooks.LifecycleHookScript("_BUILTIN_/update_go_modules_no_vendor.sh")
        result = script()

        assert result.return_code == 0
        assert not os.path.isdir(os.path.join(repo_dir, "vendor"))
        commits = list(repo.iter_commits())
        # go work sync may or may not dirty the tree; never vendor.
        if len(commits) == 3:
            assert commits[0].message == self._COMMIT_MESSAGE
        else:
            assert len(commits) == 2
            assert commits[0].message == "Init go workspace\n"

    def test_update_fails_on_broken_go_mod(self, tmp_go_app_repo, monkeypatch):
        repo_dir, repo = tmp_go_app_repo

        monkeypatch.chdir(repo_dir)
        os.system("go mod init example.com/foo")
        with open(os.path.join(repo_dir, "go.mod"), "w") as f:
            f.write("this is not a valid go.mod\n")
        repo.git.add(all=True)
        repo.git.commit("-m", "Init broken go module")

        source = GitHubBranch(repo_dir, "example", "foo", repo.active_branch.name)
        repo.create_remote("source", source.url)
        repo.remotes.source.fetch(source.branch)

        lifecycle_hooks._setup_environment_variables(self._args_stub(repo_dir, source))
        script = lifecycle_hooks.LifecycleHookScript("_BUILTIN_/update_go_modules_no_vendor.sh")
        result = script()

        assert result.return_code != 0
        assert not os.path.isdir(os.path.join(repo_dir, "vendor"))


class TestCommitMessageTags:
    @pytest.mark.parametrize(
        "pr_is_merged,commit_message,tag_policy,expected",
        (
            (False, "UPSTREAM: <carry>: something", "soft", True),
            # Drop commit with drop tag
            (False, "UPSTREAM: <drop>: something", "soft", False),
            # Drop commit if upstream pr was merged
            (True, "UPSTREAM: 100: something", "soft", False),
            (False, "UPSTREAM: 100: something", "soft", True),
            (False, "NO TAG: <carry>: something", "soft", True),
            (False, "NO TAG: something", "soft", True),
            # always keep commits with none policy
            (False, "NO TAG: something", "none", True),
            (True, "UPSTREAM: 100: something", "none", True),
            (False, "foo", "none", True),
            # With "strict" tag policy intagged commits are discarded
            (False, "NO TAG: <carry>: something", "strict", False),
            (False, "NO TAG: something", "strict", False),
            (False, "fooo fooo fooo", "strict", False),
            # With invalid tag policy
            (False, "NO TAG: <carry>: something", "asdkjqwe", Exception("Unknown tag policy: asdkjqwe")),
            (False, "NO TAG: something", "123123", Exception("Unknown tag policy: 123123")),
            (False, "fooo fooo fooo", "fufufu", Exception("Unknown tag policy: fufufu")),
            # Unknown commit tag
            (False, "UPSTREAM: <invalid>: something", "strict", Exception("Unknown commit message tag: <invalid>")),
            (False, "UPSTREAM: commit message", "strict", Exception("Unknown commit message tag: commit message")),
        ),
    )
    @patch("rebasebot.bot._is_pr_merged")
    def test_commit_messages_tags(self, mocked_is_pr_merged, pr_is_merged, commit_message, tag_policy, expected):
        mocked_is_pr_merged.return_value = pr_is_merged
        mock_gitwd = MagicMock()
        mock_source_branch = "main"
        if isinstance(expected, Exception):
            with pytest.raises(Exception, match=str(expected)):
                _add_to_rebase(commit_message, None, tag_policy, mock_gitwd, mock_source_branch)
        else:
            assert _add_to_rebase(commit_message, None, tag_policy, mock_gitwd, mock_source_branch) == expected


class TestIsPrAvailable:
    @pytest.fixture
    def dest_repo(self):
        return MagicMock()

    @pytest.fixture
    def dest(self):
        dest = MagicMock()
        dest.ns = "test-namespace"
        dest.name = "dest-repo"
        dest.branch = "dest-branch"
        return dest

    @pytest.fixture
    def rebase(self):
        rebase = MagicMock()
        rebase.ns = "test-namespace"
        rebase.name = "rebase-repo"
        rebase.branch = "rebase-branch"
        return rebase

    def test_is_pr_available(self, dest_repo, dest, rebase):
        # Test when pull request exists
        gh_pr = MagicMock()
        gh_pr.as_dict.return_value = {"head": {"repo": {"full_name": "test-namespace/rebase-repo"}}}
        gh_pr.head.ref = rebase.branch
        gh_pr.state = "open"
        dest_repo.pull_requests.return_value = [gh_pr]

        pr, pr_available = _is_pr_available(dest_repo, dest, rebase)
        dest_repo.pull_requests.assert_called_once_with(base="dest-branch", state="open")
        assert pr == gh_pr
        assert pr_available is True

    def test_is_pr_available_not_found(self, dest_repo, dest, rebase):
        # Test when pull request doesn't exist
        dest_repo.pull_requests.return_value = []
        pr, pr_available = _is_pr_available(dest_repo, dest, rebase)
        dest_repo.pull_requests.assert_called_with(base="dest-branch", state="open")
        assert pr is None
        assert pr_available is False

    def test_is_pr_available_closed(self, dest_repo, dest, rebase):
        gh_pr = MagicMock()
        gh_pr.as_dict.return_value = {"head": {"repo": {"full_name": "test-namespace/rebase-repo"}}}
        gh_pr.head.ref = rebase.branch
        gh_pr.state = "closed"

        # Mock pull_requests to return only PRs that match the requested state
        def mock_pull_requests(*, base, state):
            all_prs = [gh_pr]
            return [pr for pr in all_prs if pr.state == state]

        dest_repo.pull_requests.side_effect = mock_pull_requests

        pr, pr_available = _is_pr_available(dest_repo, dest, rebase)
        dest_repo.pull_requests.assert_called_once_with(base="dest-branch", state="open")
        assert pr is None
        assert pr_available is False


class TestIsPrRequired:
    @pytest.fixture
    def dest(self):
        dest = MagicMock()
        dest.branch = "dest-branch"
        return dest

    @pytest.fixture
    def rebase(self):
        rebase = MagicMock()
        rebase.branch = "rebase-branch"
        return rebase

    def _gitwd_with_refs(self, *, dest_has_ref=True, rebase_has_ref=True, diff_output=""):
        gitwd = MagicMock()
        dest_refs = {"dest-branch": True} if dest_has_ref else {}
        rebase_refs = {"rebase-branch": True} if rebase_has_ref else {}
        gitwd.remotes.dest.refs = dest_refs
        gitwd.remotes.rebase.refs = rebase_refs
        gitwd.git.diff.return_value = diff_output
        return gitwd

    def test_no_changes_between_branches_returns_false(self, dest, rebase):
        gitwd = self._gitwd_with_refs(diff_output="")
        assert _is_pr_required(gitwd, rebase, dest) is False

    def test_changes_between_branches_returns_true(self, dest, rebase):
        gitwd = self._gitwd_with_refs(diff_output="some diff")
        assert _is_pr_required(gitwd, rebase, dest) is True

    def test_missing_remote_refs_returns_true(self, dest, rebase):
        gitwd = self._gitwd_with_refs(dest_has_ref=False, rebase_has_ref=False)
        assert _is_pr_required(gitwd, rebase, dest) is True


class TestReportResult:
    dest = GitHubBranch(url="https://github.com/user/repo", ns="user", name="repo", branch="main")
    label = dest.label

    @pytest.mark.parametrize(
        "needs_rebase, pr_required, pr_available, pr_url, slack_message",
        [
            # Cases when needs_rebase is True
            (
                True,
                True,
                False,
                "https://github.com/user/repo/pull/123",
                f"Created a new rebase PR for `{label}`: <https://github.com/user/repo/pull/123|view PR>",
            ),
            (
                True,
                False,
                True,
                "https://github.com/user/repo/pull/456",
                f"Updated the rebase PR for `{label}`: <https://github.com/user/repo/pull/456|view PR>",
            ),
            # Rebase performed but no changes between rebase and dest (no PR needed)
            (
                True,
                False,
                False,
                None,
                f"`{label}` already contains the latest changes",
            ),
            # Cases when needs_rebase is False
            (
                False,
                False,
                True,
                "https://github.com/user/repo/pull/100",
                f"`{label}` already contains the latest changes: <https://github.com/user/repo/pull/100|view PR>",
            ),
            (
                False,
                False,
                False,
                "",
                f"`{label}` already contains the latest changes",
            ),
            # Cases when hooks made changes
            (
                False,
                True,
                False,
                "https://github.com/user/repo/pull/200",
                f"Created a new rebase PR for `{label}` (hooks enabled): "
                "<https://github.com/user/repo/pull/200|view PR>",
            ),
            (
                False,
                True,
                True,
                "https://github.com/user/repo/pull/201",
                f"Updated the rebase PR for `{label}` (hooks enabled): <https://github.com/user/repo/pull/201|view PR>",
            ),
        ],
    )
    @pytest.mark.parametrize("mode", ["all", "changes", "errors", "none"])
    @patch("rebasebot.slack.requests.post")
    @patch("logging.info")
    def test_report_result(
        self,
        mocked_logging_info,
        mocked_post,
        mode,
        needs_rebase,
        pr_required,
        pr_available,
        pr_url,
        slack_message,
    ):
        notifier = SlackNotifier("test://webhook", ProwJobContext(None, None, None), mode)
        notify_slack = MagicMock(wraps=notifier.notify)

        _report_result(
            needs_rebase,
            pr_required,
            pr_available,
            pr_url,
            self.dest,
            notify_slack=notify_slack,
            changed="already contains the latest changes" not in slack_message,
        )

        mocked_logging_info.assert_called_once_with(slack_message)
        event = "noop" if "already contains the latest changes" in slack_message else "success"
        notify_slack.assert_called_once_with(slack_message, "✅", event=event)
        assert mocked_post.call_count == int(mode == "all" or (mode == "changes" and event == "success"))


class TestNotifySlackError:
    def test_repo_exception_uses_hand_emoji(self):
        notifier = MagicMock()
        ex = RepoException("manual fix needed")

        notify_slack_error(notifier, "Something went wrong", ex)

        notifier.notify.assert_called_once_with("Something went wrong:\n```manual fix needed```", "🖐️", event="error")

    def test_lifecycle_hook_exception_uses_hand_emoji(self):
        notifier = MagicMock()
        ex = lifecycle_hooks.LifecycleHookScriptException("hook failed")

        notify_slack_error(notifier, "Hook error", ex)

        notifier.notify.assert_called_once_with("Hook error:\n```hook failed```", "🖐️", event="error")

    def test_plain_exception_uses_cross_emoji(self):
        notifier = MagicMock()
        ex = Exception("boom")

        notify_slack_error(notifier, "Something went wrong", ex)

        notifier.notify.assert_called_once_with("Something went wrong:\n```boom```", "❌", event="error")

    def test_http_error_appends_response_text(self):
        notifier = MagicMock()
        mock_response = MagicMock()
        mock_response.text = '{"message":"Validation Failed"}'
        ex = requests.exceptions.HTTPError("422 Client Error")
        ex.response = mock_response

        notify_slack_error(notifier, "Failed to create a pull request", ex)

        notifier.notify.assert_called_once_with(
            "Failed to create a pull request:\n```422 Client Error```\nResponse:\n```"
            '{"message":"Validation Failed"}```',
            "❌",
            event="error",
        )

    def test_http_error_without_response_omits_response_block(self):
        notifier = MagicMock()
        ex = requests.exceptions.HTTPError("422 Client Error")
        ex.response = None

        notify_slack_error(notifier, "Failed to create a pull request", ex)

        notifier.notify.assert_called_once_with(
            "Failed to create a pull request:\n```422 Client Error```",
            "❌",
            event="error",
        )

    def test_non_http_error_omits_response_block(self):
        notifier = MagicMock()
        ex = Exception("boom")

        notify_slack_error(notifier, "Something went wrong", ex)

        notifier.notify.assert_called_once_with("Something went wrong:\n```boom```", "❌", event="error")


class TestRunSlackErrorMessages:
    @patch("rebasebot.bot._create_pr")
    @patch("rebasebot.bot._push_rebase_branch")
    @patch("rebasebot.bot._is_pr_available")
    @patch("rebasebot.slack.requests.post")
    def test_create_pr_http_error_fences_exception_and_response(
        self,
        mocked_post,
        mocked_is_pr_available,
        mocked_push_rebase_branch,
        mocked_create_pr,
        init_test_repositories,
        fake_github_provider,
        tmpdir,
    ):
        source, rebase, dest = init_test_repositories
        CommitBuilder(source).update_file("test.go", "new content").commit("update test.go")
        CommitBuilder(dest).remove_file("test.go").commit("remove test.go")
        with CommitBuilder(dest) as cb:
            cb.commit("Empty commit")

        mocked_is_pr_available.return_value = None, False
        mocked_push_rebase_branch.return_value = True

        mock_response = MagicMock()
        mock_response.text = '{"message":"Validation Failed"}'
        http_error = requests.exceptions.HTTPError("422 Client Error: Unprocessable Entity")
        http_error.response = mock_response
        mocked_create_pr.side_effect = http_error

        args = MagicMock(sync_mode="replay", force_rebase=False, slack_notify="all")
        args.source = source
        args.source_repo = None
        args.dest = dest
        args.rebase = rebase
        args.working_dir = tmpdir
        args.git_username = "test_rebasebot"
        args.git_email = "test@rebasebot.ocp"
        args.tag_policy = "soft"
        args.bot_emails = []
        args.exclude_commits = []
        args.update_go_modules = False
        args.conflict_policy = "auto"
        args.ignore_manual_label = False
        args.dry_run = False
        args.always_run_hooks = False
        args.title_prefix = ""
        args.pre_rebase_hook = None
        args.pre_carry_commit_hook = None
        args.post_rebase_hook = None
        args.pre_push_rebase_branch_hook = None
        args.pre_create_pr_hook = None

        result = cli.rebasebot_run(args, slack_webhook="test://webhook", github_app_wrapper=fake_github_provider)

        assert result is False
        expected_message = (
            f"Failed to create a pull request for `{dest.label}`:\n"
            f"```{http_error}```\nResponse:\n```{mock_response.text}```"
        )
        expected_blocks = _build_slack_blocks(expected_message, "❌", None)
        mocked_post.assert_called_once_with(
            "test://webhook",
            json={"text": expected_message, "blocks": expected_blocks},
            timeout=5,
        )


class TestUpdatePrTitle:
    slack_webhook = "https://example.com/slack-webhook"

    def test_success(self):
        gitwd = MagicMock()
        gitwd.git.rev_parse.return_value = "abcdefg"
        pull_req = MagicMock()
        pull_req.title = "Merge https://github.com/kubernetes/cloud-provider-aws/tree/master (b80e8ef) into master"
        pull_req.update.return_value = True
        source = GitHubBranch(url="https://github.com/my/repo", ns="my", name="repo", branch="my-feature")
        dest = MagicMock(branch="main")

        try:
            _update_pr_title(gitwd, pull_req, source, dest)
        except Exception as ex:
            raise AssertionError("Unexpected exception") from ex

        pull_req.update.assert_called_once_with(title=f"Merge {source.web_url} (abcdefg) into {dest.branch}")

    def test_jira_link(self):
        gitwd = MagicMock()
        gitwd.git.rev_parse.return_value = "abcdefg"
        pull_req = MagicMock()
        pull_req.title = "OCPCLOUD-2051: Merge "
        "https://github.com/kubernetes/cloud-provider-aws/tree/master (b80e8ef) into master"
        pull_req.update.return_value = True
        source = GitHubBranch(url="https://github.com/my/repo", ns="my", name="repo", branch="my-feature")
        dest = MagicMock(branch="main")

        try:
            _update_pr_title(gitwd, pull_req, source, dest)
        except Exception as ex:
            raise AssertionError("Unexpected exception") from ex

        pull_req.update.assert_called_once_with(
            title=f"OCPCLOUD-2051: Merge {source.web_url} (abcdefg) into {dest.branch}"
        )

    def test_upstream_sync_prefix(self):
        gitwd = MagicMock()
        gitwd.git.rev_parse.return_value = "abcdefg"
        pull_req = MagicMock()
        pull_req.title = (
            "UPSTREAM-SYNC: Merge https://github.com/kubernetes/cloud-provider-aws/tree/master (b80e8ef) into master"
        )
        pull_req.update.return_value = True
        source = GitHubBranch(url="https://github.com/my/repo", ns="my", name="repo", branch="my-feature")
        dest = MagicMock(branch="main")

        try:
            _update_pr_title(gitwd, pull_req, source, dest)
        except Exception as ex:
            raise AssertionError(f"Unexpected exception: {ex}") from ex

        pull_req.update.assert_called_once_with(
            title=f"UPSTREAM-SYNC: Merge {source.web_url} (abcdefg) into {dest.branch}"
        )

    def test_unknown_format_keep_unchanged(self):
        gitwd = MagicMock()
        gitwd.git.rev_parse.return_value = "abcdefg"
        pull_req = MagicMock()
        pull_req.title = "OCPCLOUD-2051: Manual rebase to lastest upstream version"
        pull_req.update.return_value = True
        source = GitHubBranch(url="https://github.com/my/repo", ns="my", name="repo", branch="my-feature")
        dest = MagicMock(branch="main")

        try:
            _update_pr_title(gitwd, pull_req, source, dest)
        except Exception as ex:
            raise AssertionError("Unexpected exception") from ex

        pull_req.update.assert_not_called()

    def test_failure(self):
        gitwd = MagicMock()
        gitwd.git.rev_parse.return_value = "abcdefg"
        pull_req = MagicMock()
        pull_req.title = "Merge https://github.com/kubernetes/cloud-provider-aws/tree/master (b80e8ef) into master"
        pull_req.update.return_value = False
        source = GitHubBranch(url="https://github.com/my/repo", ns="my", name="repo", branch="my-feature")
        dest = MagicMock(branch="main")

        with pytest.raises(PullRequestUpdateException, match="Error updating title for pull request"):
            _update_pr_title(gitwd, pull_req, source, dest)

        pull_req.update.assert_called_once_with(title=f"Merge {source.web_url} (abcdefg) into {dest.branch}")


class TestUpdatePrBody:
    @pytest.mark.parametrize("substantive_change", [False, True])
    def test_log_refresh_is_not_substantive(self, substantive_change):
        source = GitHubBranch(url="https://github.com/upstream/repo", ns="upstream", name="repo", branch="main")
        dest = GitHubBranch(url="https://github.com/downstream/repo", ns="downstream", name="repo", branch="release")
        summary = RebaseSummary(upstream_commit_count=2)
        old_job = ProwJobContext("periodic-rebase", "periodic", "1")
        new_job = ProwJobContext("periodic-rebase", "periodic", "2")
        body = build_pr_body(summary, source, dest, old_job)
        if substantive_change:
            body = "Outdated description\n\n## Logs\n\n" + f"[View job log]({old_job.log_url})"
        pull_req = MagicMock(body=body)

        assert _update_pr_body(pull_req, summary, source, dest, new_job) is substantive_change
        pull_req.update.assert_called_once_with(body=build_pr_body(summary, source, dest, new_job))

    def test_success(self):
        pull_req = MagicMock()
        pull_req.update.return_value = True
        pull_req.body = ""
        source = GitHubBranch(url="https://github.com/upstream/repo", ns="upstream", name="repo", branch="main")
        dest = GitHubBranch(url="https://github.com/downstream/repo", ns="downstream", name="repo", branch="release")
        summary = RebaseSummary(upstream_commit_count=2)
        prow_job = ProwJobContext(job_name=None, job_type=None, build_id=None)

        _update_pr_body(pull_req, summary, source, dest, prow_job)

        pull_req.update.assert_called_once_with(body=build_pr_body(summary, source, dest, prow_job))

    def test_failure(self):
        pull_req = MagicMock()
        pull_req.update.return_value = False
        pull_req.body = ""
        pull_req.html_url = "https://github.com/downstream/repo/pull/1"
        source = GitHubBranch(url="https://github.com/upstream/repo", ns="upstream", name="repo", branch="main")
        dest = GitHubBranch(url="https://github.com/downstream/repo", ns="downstream", name="repo", branch="release")
        summary = RebaseSummary(upstream_commit_count=2)
        prow_job = ProwJobContext(job_name=None, job_type=None, build_id=None)

        with pytest.raises(PullRequestUpdateException, match="Error updating body for pull request"):
            _update_pr_body(pull_req, summary, source, dest, prow_job)
