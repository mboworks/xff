<!-- SPDX-FileCopyrightText: Copyright (c) M. Boerger, the MBO Works authors -->
<!-- SPDX-License-Identifier: Apache-2.0 -->

# Release website

Release notes use [`.github/release-notes.md.template`](../.github/release-notes.md.template),
rendered by [`tools/release_notes.sh TAG`](../tools/release_notes.sh), to link to that tag's
versioned website and related release resources. The existing changelog and installation notes
remain included.

The [website](https://mboworks.github.io/xff/) forwards to the latest published stable release at
`site/tag/<tag>/`, preserving the exact Git tag name. Each release keeps its converted HTML,
images, and configured files. Retrying publication leaves an existing snapshot unchanged; a
different commit cannot replace it. Older versions remain directly accessible.

[`release-site.json`](../release-site.json) defines the layout. Source names are relative to the
repository root; destinations are relative to that release's site directory. For example:

```json
{
  "pages": {
    "README.md": "index.html",
    "docs/guide.md": "guide/index.html"
  },
  "files": {
    "schema/example.json": "schema/v1.json"
  },
  "links": [
    {
      "label": "Release",
      "href": "https://github.com/{owner}/{repo}/releases/tag/{tag}"
    }
  ]
}
```

Use existing source files in the actual configuration. `pages` converts Markdown; optional `files`
copies other files unchanged. `generated_html` maps a tracked Markdown source name to a generated
standalone HTML source and its destination. This lets repository links to `XFF.md` resolve to the
native `XFF.html` emitted by the released binary instead of a second rendering of the Markdown.
`README.md` must map to `index.html`. The generated
`documents.html`, `release.json`, `release-site.json`, and `assets/` paths are reserved.
Destination paths cannot have hidden components (names starting with a dot), because the Pages
artifact uploader excludes them. Hidden source paths remain valid; for example,
`.github/workflows/README.md` maps to `workflows/index.html`.

Navigation links support `{owner}`, `{repo}`, `{tag}`, `{version}`, and `{commit}`. `{version}`
omits a leading `v` for compatibility with coverage report paths. By default, the configuration
and content come from the release tag. Every linked local Markdown page, including directory
README links, must have a `pages` or `generated_html` mapping. Publication fails for an omitted mapping, a missing
generated file, or a broken anchor within the snapshot. Links to configured pages follow their
destination mappings; other local source links use the exact release commit. Embedded images are
copied, including remote badges. Markdown conversion uses the
[GitHub Markdown API](https://docs.github.com/en/rest/markdown/markdown) at publication time.
The publisher retries transient transport errors, timeouts and HTTP 500, 502, 503 or 504 responses
twice, waiting one then two seconds. Each attempt has a 60-second timeout. Browsing the result
requires no Markdown renderer or CDN.

Run `pre-commit run check-release-site-links --all-files` to check the mappings locally.
The hook uses Mistune to find links in configured pages and the publisher's resolver to check
their targets. Once pre-commit has installed its environment, the check runs offline without
GitHub credentials. CI still verifies the GitHub-rendered HTML, images and anchors.

After the Release workflow succeeds, `Publish release site` retains the snapshot on
`coverage-pages`. Coverage, benchmark, and release producers share a writer queue to preserve every
incoming report. A separate `Deploy retained site` workflow deploys the latest complete branch
snapshot after a producer succeeds. GitHub's latest stable release selects the root redirect;
backfilling an older release does not make it latest. The workflow can also be dispatched with a
published tag to retry publication. Enable GitHub Pages with **GitHub Actions** as its source, and
set the repository's About website to `https://mboworks.github.io/xff/`.

Deployment notifications coalesce; report ingestion does not. An active deployment completes, and
one pending deployment reads the newest retained snapshot when it starts. The deployment never
updates the retained branch. Producers and deployment explicitly require `main`; removing the Pages
environment from producers does not relax that branch restriction. A Pages timeout therefore cannot
hold the writer queue or discard source measurements. The deployment verifies the served benchmark index before updating PR
comments from that same snapshot, rechecking each PR's current head and workflow attempt.
To retry deployment of already retained data without downloading or regenerating reports:

```sh
gh workflow run pages_deploy.yml --repo mboworks/xff --ref main
```

This separation does not recover source events previously rejected by GitHub's full writer queue.
Those require a separate ingestion replay. Runs already queued with an older workflow definition
retain their original steps, including deployment; allow for that overlap during rollout. Rendering
still occurs inside each producer's writer lock and can remain the ingestion bottleneck.

The release site renders `NOTICE.md` as `NOTICE.html`, with the same navigation as other pages.
The Markdown notice is generated from the all-extras binary via `--help=notice --help-format=markdown`. `LICENSE` links remain pinned to the tagged commit on
GitHub, where readers can use GitHub's license analysis.

Navigation starts with Home and Release & downloads, followed by configured links in their
authored order, then Source and Documentation. The xff configuration orders those links as
CLI reference, Coverage, and Benchmarks.

## Backfill a historical release

### Recover an unpublished release

`Release backfill` recovers the original `v0.9.0` release without moving its signed tag or
changing any executable bytes. Run it from `main`:

```sh
gh workflow run release_backfill.yml --repo mboworks/xff --ref main -f tag=v0.9.0
```

This is a reviewed exception for source run `40432376834` at commit
`8e95f5546187b2a6f4ec165af9cf794af18ac4a1`, not a general option to ignore failed release gates.
Both platform builds and their staged smoke tests passed. Coverage ran 298 test targets and
failed only because the rg invocation test expected development version `0.0.0` from the correctly
stamped `0.9.0` executable. The assertion has no effect on release behavior.

The workflow checks that exact source and failure, verifies GitHub's original artifact digests,
reruns each platform's staged smoke tests, and compares archived executables with their raw
downloads. It publishes checksums, recovery attestations, and `release-backfill.json` identifying
the original run, source commit, artifact digests, and exception. It does not claim a successful
tag coverage report or weaken the normal Release workflow. Expired or missing artifacts are a
hard error. Any different recovery needs a separately reviewed change to the allowlist.

The recovered release uses `--latest=false` and explicitly dispatches the existing documentation
and benchmark publishers. It does not open another changelog PR. If publication needs retrying
after the GitHub release already exists, rerun those publishers directly rather than overwriting
release assets.

### Republish documentation for an existing release

No new release or tag change is needed. Manually dispatch `Publish release site` with `tag` set to
the historical release and `config_path` set to a tracked JSON file on `main`. Leave `config_path`
empty to use a configuration already in the tag. For example, after selecting a compatible
configuration and an existing tag:

```sh
gh workflow run pages.yml --repo mboworks/xff --ref main \
  -f tag="${RELEASE_TAG}" -f config_path=release-site.json
```

The override controls only publication layout; all Markdown and copied files come from the selected
tag. Each new snapshot retains the exact configuration as `release-site.json`, with its SHA-256,
origin, and source commit in `release.json`. A configuration can serve several historical tags when
its sources exist in each. For another layout, commit another configuration and select its path.
Missing sources or links fail publication instead of using newer content. Retrying a published tag
without an override preserves its original HTML and configuration. An explicit `config_path`
rebuilds an existing site for the same tagged commit, including its navigation. Rendering and link
validation finish before replacing the retained site; a failed rebuild preserves the previous
files. An override cannot replace a release with a different source commit.

Local regression tests:

```sh
python3 -m unittest discover -s tools -p release_site_test.py
```

CI also converts the configured documentation and checks the generated links in a disposable
runner directory. It never commits, retains, or deploys that preview.

Publication downloads the immutable, attested `xff_full-linux-x86_64` release executable and runs
the reference generator from the same trusted release tag, whose arguments match the released
binary. Current generators use `--help=full --help-format=html`. The resulting standalone document is copied byte-for-byte into the snapshot and
participates in the same link and anchor validation as Markdown-rendered pages. `release.json`
records its SHA-256 alongside the release commit and configuration hash.

Release coverage links select `https://mboworks.github.io/xff/coverage/tag/<version>/`, matching the
coverage publisher rather than the moving main-branch report.

## Site artwork

The README uses the original transparent MBO Works logo in
`docs/assets/mboworks-logo.png`. Release-site rendering copies this image with the README.
The favicon assets are derived from that same artwork: a 32-pixel PNG, a 180-pixel Apple
Touch icon, and an ICO containing 16-, 32-, 48-, and 256-pixel PNG images.

`Deploy retained site` runs `tools/site_artwork.py` on the final deployment directory.
This supplies favicons to documentation, native HTML references, redirects, coverage
reports, and benchmark reports, including existing releases. Relative links work at every nesting depth and under
xff's project URL. Only the deployment copy receives these links; retained release files and
their recorded hashes stay unchanged. The standalone CLI HTML output remains self-contained.

To regenerate the images on macOS, resize the original square PNG with `sips -z SIZE SIZE`
for each size, preserving transparency. The ICO stores those four PNG images in a standard
ICO directory. Keep the existing artwork unchanged when generating icon sizes.

The release site publishes [Lean build notices](../NOTICE.lean.md) for `xff-*` downloads
and [Full build notices](../NOTICE.md) for `xff_full-*` downloads. Release notes link
to both inventories. `./notice-update.sh` regenerates both from their corresponding
binaries; Bazel drift tests verify each. Custom builds report their own inventory with
`--help=notice`, exportable with `--help-format=markdown`.
