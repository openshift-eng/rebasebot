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

For maintainer workflows, see [onboarding an existing repository](#onboarding-an-existing-repository)
and [changing the targeted upstream version](#changing-the-targeted-upstream-version).
The remaining sections describe repository parameters, authentication, filtering,
and hooks in detail.

## Onboarding an existing repository

An existing downstream fork does not need to discard its history to adopt
rebasebot. It does need a replayable set of carries and a baseline that lets the
bot distinguish those carries from old upstream imports. This section covers
replay mode; use [merge synchronization](#merge-synchronization) instead if you
want to retain ordinary merges without maintaining a carry stack.

1. **Inventory the current fork.** Identify the upstream branch or tag that the
   fork currently tracks, its downstream-only source changes, and its generated
   output. Fetch both histories and inspect their merge base and downstream
   commits. Do not assume the latest upstream tip is the right starting point:
   onboarding and upgrading upstream are separate operations.

2. **Decide whether the history is already suitable.** Without a recognized
   rebasebot baseline, the bot falls back to the source/dest merge base and
   considers non-merge commits after that cutoff. A simple fork with a clean
   patch stack may work as-is. Repeated upstream imports, squashed syncs, or
   previous manual rebases can instead make it replay obsolete changes. Under
   `soft`, untagged historical commits are retained; under `strict`, required
   untagged changes are lost. Neither is a substitute for auditing the result.
   Histories with no common ancestor need a baseline before replay can work.

3. **Establish a baseline if necessary.** Pause any existing sync automation and
   work on a separate onboarding branch, preserving the original downstream tip
   as a local reference for comparison. Choose an upstream commit that represents
   the fork's existing base and is reachable from the intended source history.
   If old upstream commits are already ancestors of downstream, a shared commit
   is generally the appropriate choice; using an older base can turn later
   upstream changes into apparent carries. Have a maintainer construct a
   carry-reset series with this shape:

   ```text
   baseline merge (parents: original downstream tip, chosen upstream commit)
     -> UPSTREAM: <carry>: Downstream integration
     -> UPSTREAM: 1234: Patch proposed upstream (if applicable)
     -> UPSTREAM: <drop>: Regenerate vendor trees and manifests
   ```

   The baseline merge must have **exactly the upstream parent's tree**, not the
   result of a normal content merge or an `ours` merge retaining downstream's
   tree. Its downstream parent preserves the existing history without a force
   push. The following commits restore the complete current downstream tree:
   durable integration in `<carry>` commits, proposed upstream patches in
   numeric-tagged commits, and disposable generated output in `<drop>` commits.
   Several logically separate carries are fine; a single consolidated carry is
   not required. Do not publish the intermediate upstream-only tree as the
   completed onboarding change.

4. **Verify the reset independently of any upgrade.** For a history-only reset,
   the completed onboarding branch must match the original downstream tree
   byte-for-byte. For example, after saving the original tip as
   `onboarding-before`, and naming the baseline merge `onboarding-baseline`:

   ```sh
   git diff --exit-code onboarding-before HEAD
   git diff --exit-code 'onboarding-baseline^2' onboarding-baseline
   git merge-base --is-ancestor onboarding-before HEAD
   git show --no-patch --format='%H %P' onboarding-baseline
   ```

   The first two checks must show no changes, the ancestor check must succeed,
   and the last command must show the two intended parents in order. Also review
   the contents of each carry/drop commit; matching final trees alone does not
   prove that filtering and regeneration will reconstruct the fork correctly.

5. **Configure the Prow job.** Set `--source`, `--dest`, and a distinct `--rebase`
   branch, provision the [GitHub App credentials](#application-credentials-mode),
   and choose an explicit [tag policy](#tag-policy). A freshly audited, fully
   tagged stack can use `strict`. Configure hooks that regenerate every omitted
   artifact, including project-specific manifests and secondary vendor trees.
   Reference downstream hook scripts through a Git ref such as
   `git:dest/main:hack/post-rebase.sh`, so they are available even before carries
   restore them to the working tree. Replace `main` with the actual dest branch.

6. **Rehearse against the onboarding history.** A job still targeting the old
   dest branch cannot validate an unmerged baseline repair. Publish the completed
   onboarding branch to GitHub for review, then use a temporary job or a local
   dry run with `--dest` pointing to that branch. Even a local dry run fetches
   dest from GitHub; it does not read an unpublished local branch. Use a separate
   intermediate branch so it cannot overwrite the production rebase PR. If source is already contained in that branch, use
   [an explicit replay](#force-an-explicit-replay) for this validation; merely
   running hooks does not exercise carry filtering. Check the selected baseline,
   carry list, regenerated output, build, and tests. Investigate stale files or
   unexpectedly large diffs before enabling periodic runs.

7. **Land and enable automation.** Merge the complete onboarding series while
   preserving both its commits and merge topology. Do not squash or rebase-merge
   it. Enable or update the production Prow periodic, run it, and verify its first
   PR before relying on unattended runs. Keep subsequent contributor changes
   consistent with [the carry conventions](#maintaining-downstream-carries).

## Changing the targeted upstream version

A normal upstream version bump is a **job configuration change**, not a manual
merge of the new upstream release into downstream. Let rebasebot replay the
existing carries onto the new source and produce the update PR. A carry reset
is only needed if the history is unsuitable, not for every release bump.

1. **Choose the new source ref.** A release branch follows future updates on that
   branch; a release tag pins a particular upstream release. Check compatibility
   with downstream APIs, dependencies, build images, and generation tools before
   crossing a release boundary.

2. **Update source selection in the Prow configuration.** For a statically
   configured source, change the ref after the colon, for example:

   ```diff
   - --source https://github.com/upstream-org/project:release-1.2
   + --source https://github.com/upstream-org/project:release-1.3
   ```

   To pin a release instead, the new value could be
   `https://github.com/upstream-org/project:v1.3.0`. If the job uses
   `--source-repo` and `--source-ref-hook`, update the hook or the version-selection
   input it reads instead; do not add `--source` alongside those options. See
   [dynamic source selection](#dynamic-source-git-reference-selection).

   Keep `--dest` unchanged when upgrading the same downstream branch. Keep the
   production `--rebase` branch unless you deliberately want a separate update
   PR. When creating a new downstream release branch, configure a separate job,
   dest branch, intermediate branch, and any branch-specific hook refs instead.

3. **Review history and carries against the new source.** Confirm that the
   previous baseline's upstream parent remains discoverable in the new source
   repository's fetched history. Switching repositories, rewritten upstream
   history, or diverging release lines warrants particular care: if the bot
   falls back to an older merge base, it may replay old imports. Stop and use
   [the onboarding procedure](#onboarding-an-existing-repository) if a new
   baseline is needed. Review numeric-tagged patches too: they are retired only
   when their PR's merge commit is contained in the new source ref. A backport
   with a different merge commit may need explicit maintainer attention.

4. **Rehearse the updated job before enabling it.** In `openshift/release`, edit
   the relevant `ci-operator/config/...` configuration and regenerate job files
   according to that repository's contribution instructions. Open a config PR
   and request `/pj-rehearse <periodic-job-name>` where supported. A rehearsal
   without `--dry-run` can still push and update the rebasebot PR: use an isolated
   intermediate branch for experiments. Alternatively, use the local demo with
   the new source, production hooks, and `--dry-run`.

   Inspect the resolved source commit, the baseline and replayed carries, the
   generated diff, and all downstream CI results. Resolve or refresh incompatible
   carries and adjust regeneration hooks as needed; do not hide a failed upgrade
   by importing upstream manually or retagging required changes as `<drop>`.

5. **Publish and merge the upstream update.** Land the job configuration change,
   trigger or wait for the periodic, and review the resulting rebasebot PR.
   Merge it with its history intact. The job configuration PR selects the source;
   the separate rebasebot PR actually updates downstream code. Following a moving
   release branch needs no further config changes for each upstream commit;
   advancing a pinned tag does.

If the new source is already an ancestor of dest, replay is normally skipped.
Use `--force-rebase` only when deliberately rebuilding from that source tree;
`--always-run-hooks` runs hooks on the existing downstream tree and is not an
upgrade mechanism. Changing the configuration back to an older ref does not by
itself roll back an already-merged upgrade. An intentional downgrade needs its
own reviewed recovery plan; forcing a replay onto an older ref can remove
upstream content.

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

Use `--slack-notify` to choose which outcomes send notifications:

- `all` (default): successes, errors, and no-ops.
- `changes`: PRs created or updated, and errors; skip no-op notifications.
- `errors`: errors and conditions requiring manual intervention only.
- `none`: disable Slack notifications.

For example, add `--slack-notify=changes` to suppress the “already contains the
latest changes” messages. An unchanged existing PR or a rebase that produces no
changes is a no-op; hook-generated changes that create or update a PR still
produce success notifications. Ordinary job logs are unaffected. A webhook must
still be configured, and rehearsal runs never send Slack notifications.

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
