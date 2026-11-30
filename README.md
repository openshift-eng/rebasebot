# Rebase Bot

Rebase Bot synchronizes downstream GitHub repositories with their upstream
sources and creates or updates pull requests with the result. It is based on
ShiftStack's [merge bot](https://github.com/shiftstack/merge-bot/tree/main/src/merge_bot).

## Overview

Rebasebot works with three repository/branch pairs:

- **source**: The upstream code to synchronize with. This can be any Git repository.
- **dest**: The downstream GitHub branch receiving the pull request.
- **rebase**: A branch in an intermediate GitHub repository, usually a fork, where
  the bot publishes the proposed changes.

The default **replay** mode starts from the upstream tree and replays downstream
commits, called *carries*, before running regeneration hooks. Commit-message tags
can tell the bot which changes to keep, discard, or retire once they land
upstream. This lets a fork retain its integration changes without repeatedly
carrying obsolete patches or generated files.

Replay mode also records a synthetic merge that preserves downstream ancestry
while using the upstream tree as its baseline. The bot uses this history to
identify carries on subsequent runs; it does not simply apply the current diff
between upstream and downstream.

Alternatively, [merge synchronization](#merge-synchronization) merges upstream
into downstream without filtering or replaying carries. Choose this mode if you
want ordinary merge history rather than a maintained downstream patch stack.

## Quick start

> **Note:** Rebasebot is typically run automatically through Prow, not on a
> developer's workstation. The local steps below are for demonstration purposes,
> to show how the tool works and how its options fit together. For a CI example,
> see [examples of usage](#examples-of-usage).

The following example uses replay mode with explicit commit filtering.

1. Install from a checkout with Python 3.11 or newer:

   ```sh
   python3 -m venv env
   . env/bin/activate
   python -m pip install .
   rebasebot --help
   ```

2. Choose the three repository/branch pairs and configure Git's committer name
   and email, or pass `--git-username` and `--git-email`.
   Store a GitHub token in a protected file using your secret manager. The token
   must allow the required repository reads, pushing to the intermediate fork,
   and creating pull requests against downstream. Pass the **file path**, not
   the token itself, to `--github-user-token`. For CI deployments, see
   [application credentials](#application-credentials-mode).

3. Audit downstream commits using the [tag rules](#tag-policy) below. Start with
   `soft` for an existing fork whose older commits are not all tagged. Use
   `strict` only after confirming that every required downstream commit is
   tagged. Neither policy repairs an incorrect historical baseline.

4. Run a local rehearsal, replacing the example repositories and token-file path:

   ```sh
   rebasebot \
       --source https://github.com/upstream-org/project:main \
       --dest downstream-org/project:main \
       --rebase fork-owner/project:rebase-bot-main \
       --github-user-token /path/to/github-token-file \
       --tag-policy soft \
       --dry-run
   ```

   A dry run still fetches repositories, uses GitHub APIs, and runs applicable
   rebase hooks, but does not push or create/update a pull request. Inspect the
   local `rebase` branch in the bot's [working directory](#custom-rebase-directory)
   and run the downstream project's tests. If dest already contains source, the
   bot may skip replay; [force an explicit replay](#force-an-explicit-replay)
   only when that is intended.

5. Configure any required [post-rebase hooks](#lifecycle-hooks) to regenerate
   output omitted by `<drop>` commits. For example, `--update-go-modules` enables
   the built-in Go module update and vendoring hook; project-specific manifests
   or additional vendor trees may need a custom hook. Hooks that modify files
   must commit their changes. Repeat the rehearsal with the same hooks used in
   production, then remove `--dry-run` to publish the branch and pull request.
   Review the diff and CI results, and merge the PR **with its commit and merge
   history intact**, rather than squash-merging or rebasing it.

## Maintaining downstream carries

Keep durable edits separate from regenerated output. For example, an ownership
update can consist of these two commits, in order:

```text
UPSTREAM: <carry>: Update DOWNSTREAM_OWNERS
UPSTREAM: <drop>: Post change vendoring
```

The first changes the authoritative ownership files. The second updates only
copies under vendor directories. On replay, the bot keeps the source edits,
discards the generated copies, and relies on the configured hooks to recreate
those copies. Do not put hand-maintained changes in a `<drop>` commit, and do
not mix generated output into a permanent carry unless it really must be
replayed. Dependencies needed by later carries must survive filtering.

Commit messages alone are not enough: **preserve the replay baseline**. Avoid
squash-merging rebasebot PRs or importing upstream through unrelated manual
syncs without checking the resulting history. These can remove or supersede the
baseline the bot uses, causing old carries to be replayed and obsolete files to
reappear.

If an existing fork has broken replay history, maintainers may need a
*carry reset*: a two-parent baseline merge retaining the old downstream tip and
an appropriate upstream commit, with a tree exactly matching that upstream
parent, followed by commits restoring the complete downstream changes. Separate
durable carries from disposable generated output as above. This is a history
repair, not a routine contributor workflow: verify that the final tree is
unchanged, rehearse the next replay, and preserve the repair's merge history when
landing it. Simply renaming recent commits does not repair the baseline.

The remaining sections describe repository parameters, authentication, filtering,
and hooks in detail.

## Dest and Source parameters

The bot takes a desired branch in `dest` repository and rebases it onto a branch in the `source` repository.
The `source` can be any git repository, but `dest` must belong to GitHub. Therefore the format for `--source` and `--dest` is slightly different.

```txt
...
--source <full_repository_address>:<branch_name> \
--dest <github_org>/<repository_name>:<branch_name> \
...
```

## Rebase parameter

To successfully create a PR we need an intermediate repository where we push our changes first. That's why `--rebase` option is required. The format is the same as for `--dest` option. It could be any repository, from your private one to a repository in another GitHub organization.

```txt
...
--rebase <github_org>/<repository_name>:<branch_name> \
...
```

## Merge synchronization

Use `--sync-mode merge` for downstream forks that want normal Git merge history
without replaying their carries. The bot creates a merge commit on the sync
branch so PR CI tests upstream changes together with downstream carries. If the
merge has conflicts, the bot publishes the unmerged upstream tip and creates or
updates the PR with manual conflict-resolution instructions.

Merge mode supports `--pre-push-rebase-branch-hook` after a successful merge,
including dry runs. Scripts run in order and must commit their changes while
preserving the merge history. Failed scripts or uncommitted changes stop
publication. PRs list the configured preparation hooks for manual recovery.

Choose the default `replay` mode when you need carry filtering, bot-commit
squashing, other lifecycle hooks, `--always-run-hooks`, `--update-go-modules` or
ART cherry-picks. Merge mode rejects these options and does not resolve
conflicts automatically.

## Auth parameters

There are two auth modes that the bot supports: `user` and `application`. Therefore different parameters can be provided for the bot.

### User credentials mode

In this mode you will provide your own GitHub token and the bot will do the work on your behalf.

In this case you need to provide just one parameter `--github-user-token` where the value is a path to the file with your GitHub token:

```txt
...
--github-user-token /path/to/github_access_token.txt \
...
```

### Application credentials mode

Before using the application mode you need to create 2 GitHub applications: `app` to create resulting PRs, and `cloner` which will push changes in the intermediate repository, specified by `--rebase`.

`app` should be installed in the `dest` GitHub organization with the following permissions:

```text
- Contents: Read
- Metadata: Read-only
- Pull requests: Read & Write
```

`cloner` application is to be installed in the `rebase` GitHub organization with the permissions as follows:

```text
- Contents: Read & Write
- Metadata: Read-only
- Workflows: Read & Write
```

Here are instructions on how to [create](https://docs.github.com/en/developers/apps/building-github-apps/creating-a-github-app) and [install](https://docs.github.com/en/developers/apps/managing-github-apps/installing-github-apps) a GitHub application.

When both applications are successfully installed, you need to download their private keys and store in a file on a local disk.

To perform this work on behalf of the applications, the bot needs their private keys specified be `--github-app-key` and `--github-cloner-key` parameters. Both should contain paths to to the corresponding private keys.

```txt
...
--github-app-key /path/to/app-private-key.pem \
--github-cloner-key /path/to/cloner-private-key.pem \
...
```

Then the bot needs application IDs, which are presented as 6-digit numbers:

```txt
...
--github-app-id <6-digit number> \
--github-cloner-id <6-digit number> \
...
```

## Optional parameters

### Dry run

If you don't want to create a PR, but just to perform a rebase locally, you can set `--dry-run` flag. In this case the bot will stop working right after the rebase.

### Custom rebase directory

By default the bot clones everything in a persistent cache directory outside the current working directory (`$XDG_CACHE_HOME/rebasebot` or `~/.cache/rebasebot`). You can specify another working dir location with `--working-dir` option.

### Golang vendor update

It's useful only with Golang repositories, which require a `vendor` folder with all dependencies. If `--update-go-modules` flag is set, then the bot will create another commit on top of the rebase, which contains changes in the `vendor` folder.

*Note: Internally this is implemented using lifecycle hook script and is equivalent to passing `--post-rebase-hook _BUILTIN_/update_go_modules.sh` parameter.*

For repositories without a `vendor/` tree, use `--post-rebase-hook _BUILTIN_/update_go_modules_no_vendor.sh` instead (tidy/sync only, no vendoring).

### Slack Webhook

If you want to be notified in Slack about the status of recent rebases, you can set ``--slack-webhook` option. The value here is the path to a local file with the webhook url.

```txt
...
--slack-webhook /path/to/slack_webhook.txt \
...
```

### Tag policy

In replay mode, `--tag-policy` controls how commit-message tags are interpreted:

| Policy | Recognized tags | Untagged commits |
| --- | --- | --- |
| `none` (default) | Ignored; even `<drop>` commits are replayed | Replayed |
| `soft` | Applied | Replayed |
| `strict` | Applied | Discarded |

With `soft` or `strict`, use these subject formats:

| Subject | Replay behavior |
| --- | --- |
| `UPSTREAM: <carry>: Description` | Keep the downstream change on future rebases. |
| `UPSTREAM: <drop>: Description` | Omit the commit; commonly used for output regenerated by hooks. |
| `UPSTREAM: 1234: Description` | Keep the patch until upstream PR 1234 is merged and its merge commit is contained in the configured source branch. |

The numeric tag refers to a PR in the **source repository**, not the downstream
PR. A PR merged into upstream's main branch is not enough if the bot follows a
release branch that does not contain that merge commit.

Put `UPSTREAM: ` at the very beginning of the commit message, using the exact
spelling and spacing shown above. Do not prepend a bug ID or another prefix.
Other tags, such as `UPSTREAM: <fix>:`, cause an error under `soft` or `strict`.
A malformed prefix may instead be treated as untagged and silently discarded
under `strict`. Body text and trailers such as `Signed-off-by` do not affect tag
recognition.

Keep these tags on the individual commits, not just the PR title. Preserve the
commits when merging so the next run can apply the same rules. See
[maintaining downstream carries](#maintaining-downstream-carries) for source and
generated-output separation and baseline requirements.

### Custom git username and email

By default the bot takes global git username and email to perform the rebase. If you want to change it to something else you can use `--git-username` and `--git-email` options.

```txt
...
--git-username rebasebot \
--git-email rebasebot@example.com \
...
```

### Explicitly excluding some commits from rebase

If for some reason you don't want to include some commits in your rebase PR, you can explicitly do it with `--exclude-commits` option that specifies a list of excluded commit hash prefixes.

```txt
...
--exclude-commits b359659 4a89f92 5f4130e \
...
```

## Manual Override

Sometimes on repositories where the bot is configured it might be necessary to
selectively have the bot skip making a new rebase pull request or updating an
existing one.

In these cases you may add the label `rebase/manual` to the pull request created
by the bot and this will make it stop creating/updating rebase pull requests on
that repository indefinitely, until the label is removed.

On the following runs, if the Slack integration is enabled, the bot will
broadcast a message that it has found the `rebase/manual` label and thus
ignored the repository.

## Retitling of Pull Requests

For convenience, the bot will not retitle a pull request that has been completely
modified. It will attempt to retitle in situations where the beginning of the
pull request has been retitled, for example:

A pull request with a title like `My special pull request created by the bot`
will not be modified by the bot on further runs.

However, a pull request title like
`JIRABUG-XXXX: Merge https://github.com/kubernetes/autoscaler/tree/master (d3ec0c4) into master`
will be updated by the bot on subsequent runs to reflect the new commit hash,
but the `JIRABUG-XXXX:`  portion will not be modified.

## Automatic ART pull request inclusion

Often when a new version of Go comes out, the ART pull request that updates the build image cannot merge without changes from upstream,
 and the rebase cannot merge with the old Go version, requiring manual user intervention.

For convenience, the bot will look for an open ART pull request and cherry-pick it into the rebase branch.

## Lifecycle hooks

User-provided scripts can be configured to execute at specific points of the bot's lifecycle. 
You can specify a path to the script you want to run using the following parameters. The script can be any executable file.
Lifecycle hook parameters accept one or more script location arguments, which are executed in the order they are provided.

- `--pre-rebase-hook`: Executed when repository is setup with `rebase` branch checked out on `source/branch` before rebase.
- `--pre-carry-commit-hook`: Executed before carrying each commit during the rebase process. The upstream is merged into the rebase branch.
- `--post-rebase-hook`: Executed after the rebase process is completed.
- `--pre-push-rebase-branch-hook`: Executed before pushing the rebase branch to the remote repository. Also supported in `--sync-mode merge` (see [merge synchronization](#merge-synchronization)).
- `--pre-create-pr-hook`: Executed before creating the pull request.

### Script sources

Scripts can be loaded from local filesystem, remotes, or from the builtin scripts directory.

#### Local file scripts

Local file scripts can be specified either by their absolute path or by their relative path to the current working directory.

##### Example

```sh
rebasebot ... \
    --pre-rebase-hook /home/user/script.sh \
```

```sh
rebasebot ... \
    --pre-rebase-hook script.sh second-script.sh \
```

#### Scripts stored inside the repository

To ensure scripts stored within the repository are available in all stages of the rebase process specify their path as `git:gitRef:repo/relative/path/to/script`. This approach makes the scripts accessible throughout the rebase.

*Note: `gitRef` can be a branch name, tag name, or commit hash.*

##### Example

The following example will attach script to be run the last during POST_REBASE_HOOK from `rebasebot/generate-script.sh` file stored on the `dest/main` branch.

```sh
rebasebot --post-rebase-hook git:dest/main:rebasebot/generate-script.sh
```

#### Scripts from remote repository

The hook script can be fetched from any remote Git repository. Use this option if you are storing the script in a different repository than the one you are rebasing, or if you are storing it on a branch that is not typically fetched during normal rebasebot operations. Only the repository metadata and the script file is downloaded to minimize required data transfer. The path is in this format: `git:https_repository_clone_url/branch:repo/relative/path/to/script`

##### Example

```sh
--post-rebase-hook=git:https://github.com/openshift-eng/rebasebot/main:tests/data/test-hook-script.sh
```

#### Builtin lifecycle hook scripts

Some scripts are included in the bot repository itself. They are stored in the `rebasebot/builtin-hooks` directory.

Builtin scripts are available via the `_BUILTIN_/` path prefix.

##### Example

```sh
rebasebot --pre-create-pr-hook _BUILTIN_/example.sh
```

### Environment variables in Hooks

Some rebasebot arguments are available in lifecycle hook scripts as environment variables:

- `REBASEBOT_SOURCE`: Name of the target branch on source remote.
- `REBASEBOT_DEST`: Name of the target branch on dest remote.
- `REBASEBOT_REBASE`: Name of the target branch on rebase remote.
- `REBASEBOT_WORKING_DIR`: Path to the repository working directory.
- `REBASEBOT_GIT_USERNAME`: Committer username from `--git-username`.
- `REBASEBOT_GIT_EMAIL`: Committer email from `--git-email`.

Remotes are always `source`, `dest`, and `rebase`. Replay hooks run on the local
`rebase` branch. Merge preparation hooks run with detached HEAD.

### Always run hooks

By default, lifecycle hooks are only executed when a rebase happened. However, there are scenarios where you might want to run hooks regardless of whether a rebase is needed, such as:

- Updating dependencies automatically — keep libraries or modules in sync with their downstream versions without manual intervention, even if upstream did not change.
- Performing maintenance tasks or code generation.

Enable this behavior with the opt-in `--always-run-hooks` flag. When this flag is enabled:

- The main lifecycle hooks (`--pre-rebase-hook`, `--pre-carry-commit-hook`, `--post-rebase-hook`) will execute **even if no rebase is required**.
- Hooks that depend on specific actions (e.g., `--pre-push-rebase-branch-hook`, `--pre-create-pr-hook`) will still only run if that action occurs.
- Built-in hooks (e.g. triggered by flags, `--update-go-modules`) are also executed as usual.
- The execution order and logic of the rebase process remain unchanged.

### Force an explicit replay

Use `--force-rebase` to replay carries and regeneration hooks even when dest
already contains source, such as after a reverted release. Unlike
`--always-run-hooks`, it rebuilds from the source tree. Existing filtering,
conflict, manual-label, dry-run, push, and PR controls still apply.

Selecting an older source can roll back upstream content already present in dest.
Check the source reference and review the generated diff before merging.

Filter unwanted reverts with `UPSTREAM: <drop>` under an applicable tag policy
or `--exclude-commits`; otherwise they can undo the restored content.
The flag is disabled by default and incompatible with `--sync-mode merge`.

## Dynamic source git reference selection

Rebasebot offers the capability to dynamically determine the source branch or tag for rebasing, enabling integration into CI/CD pipelines. This is especially valuable when rebasing from release tags or dynamically created branches.

Instead of statically specifying the `--source` parameter, utilize `--source-repo` in conjunction with `--source-ref-hook`. The script provided to `--source-ref-hook` is executed before the rebasebot git workspace setup.

Possible formats for path to the script:

- Local filepath
- Builtin with `_BUILTIN_/source-ref-hooks/` prefix
- A script stored in a GitHub repository using the `git:` prefix.
  - Format: `git:https_repository_clone_url/branch:repo/relative/path/to/script`

### Script requirements

- The script must exit with code `0` on success. Any non-zero exit code indicates failure, and the bot will not proceed with the rebase.
- On failure, the bot will log the script's `stderr`.
- On success, the script must print a **single line** to `stdout` containing only the **branch or tag name** to be used as the rebase source.

You may include any logic to determine the source ref (e.g. call Github APIs).

### Environment variables available in the source ref hook script

- `REBASEBOT_SOURCE_REPO`: Source repository in the format `namespace/repository`.

### Built-in source reference hook scripts

The bot includes built-in source reference hook scripts in the `rebasebot/builtin-hooks/source-ref-hooks/` directory. They are available for use via the `_BUILTIN_/source-ref-hooks/` path prefix or they can be used as a reference for custom scripts.

### Example

```sh
rebasebot ... \
    --source-repo https://github.com/namespace/repository \
    --source-ref-hook git:https://github.com/namespace/repository/branch:path-to-branch-hook-script.sh
```

## Examples of usage

Example 1. Sync kubernetes/cloud-provider-aws with openshift/cloud-provider-aws using applications credentials. 

```sh
rebasebot --source https://github.com/kubernetes/cloud-provider-aws:master \
          --dest openshift/cloud-provider-aws:master \
          --rebase openshift-cloud-team/cloud-provider-aws:rebase-bot-master \
          --update-go-modules \
          --github-app-key ~/app.2021-09-10.private-key.pem \
          --github-app-id 137509 \
          --github-cloner-key ~/Dropbox/cloner.2021-09-10.private-key.pem \
          --github-cloner-id 137497 \
          --git-username cloud-team-rebase-bot --git-email cloud-team-rebase-bot@redhat.com 
```

Example 2. Sync kubernetes/cloud-provider-azure and openshift/cloud-provider-azure with user credentials.

```sh
rebasebot --source https://github.com/kubernetes/cloud-provider-azure:master \
          --dest openshift/cloud-provider-azure:master \
          --rebase openshift-cloud-team/cloud-provider-azure:rebase-bot-master \
          --update-go-modules \
          --github-user-token ~/my-github-token.txt
```

Example 3. Rebasebot usage in OpenShift CI pipeline.

[https://github.com/openshift/release/blob/master/ci-operator/config/openshift-eng/rebasebot/openshift-eng-rebasebot-main.yaml](https://github.com/openshift/release/blob/master/ci-operator/config/openshift-eng/rebasebot/openshift-eng-rebasebot-main.yaml)
