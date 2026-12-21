---
name: resolve-cve
description: >-
  Resolve a CVE vulnerability issue from Jira. Reads the
  CVE details, assesses impact, and either marks "not
  affected" with a Jira comment and transition, bumps the
  affected dependency, or implements a code fix. Use when
  the user says "cve", "resolve CVE", or provides a CVE
  Jira issue.
---

# resolve-cve

The user provides a Jira key (e.g., `CCXDEV-12345`) or a Jira
URL. If no specific issue is given, find CVEs to triage by
searching the current sprint in the **CCX Core - Processing**
(CCXDEV) project.

## Pre-requisites

In developer-bot, the native profile preloads the native verification, Red Hat
registry access, ACM and OCP references as instructions. Use those sections
already in context when following the reference links below; no additional
file read is required. Follow `/cve-workflow`'s runtime compatibility guidance
if they are missing or a staged-file read is denied.

When running as the autonomous CVE workflow, follow `/cve-workflow` for
notifications. For GitHub application PRs, run `/post-pr` with Slack skipped and
use `/wait-for-ci`, including later cycles. Running CI defers notification;
unavailable verification uses the workflow's `ci-unverified` review request.
For app-interface GitLab MRs, send `production-update` immediately after creation
with `<!subteam^S043UGRST2L>`, without waiting for CI or claiming it passed.
For rules-containers GitLab MRs, use the workflow's dedicated `rules-image-mr`
notice instead, with the same WatchDuty mention and delivery-retry rules.

The user should have installed the `acli` tool:
https://developer.atlassian.com/cloud/acli/guides/install-acli/

You can check if it's installed by running:
`acli --version`

The authentication should be set up. If you ever find any issues with
the authentication, tell the user to follow
https://docs.google.com/document/d/1ilv5NgMS06SK7kS6jXtaELdxE9Nbh_8-nZcEeC9bXPI.

Full documentation for the CLI can be found in https://developer.atlassian.com/cloud/acli/.

The user also needs `syft` installed to be able to inspect the images. Please
ask the user to follow https://github.com/anchore/syft if they don't have it installed.
For productized published-image checks, `skopeo`, `tar`, and `/usr/bin/curl`
are also expected. Execute helper scripts from this skill's `scripts/`
directory; do not read, print, or paste helper source, environment variables,
Authorization headers, or sandbox credential placeholders into the conversation
or task evidence.

## Step 0: Find CVEs to triage

Use `acli` to find the CVEs to triage:
```
acli jira workitem search --jql 'project = CCXDEV
  AND type = Vulnerability
  AND sprint in openSprints()
  AND statusCategory = "To Do"
  AND assignee = currentUser()
  ORDER BY priority DESC' --fields key,summary
```

## Step 1: Read the CVE Issue

Now, for each CVE, fetch the issue via
`acli jira workitem view {Jira Key}`

and parse the data from these fields:

- **CVE ID** — embedded in the `summary` field, with this format
  `CVE-YYYY-NNNNN {Component}: {Package}: {Title} [services-ccx-default]` e.g.,
  `CVE-2026-32285 parquet-factory: github.com/buger/jsonparser: Denial of Service via malformed JSON input [services-ccx-default]`
- **Component** — the first token after the CVE ID. It is usually a repo
  name, but for image CVEs it can be a full image/product name such as
  `lightspeed-services-ocp/ocp-rules-rhel9` (contains slashes — do not split
  it on `/`).
- **Affected package** — mentioned in the description's
  `Flaw:` section (the description starts with boilerplate
  "Security Tracking Issue", "Do not make this issue
  public" — skip to the flaw text). The description stops at the `~~~` separator.

Then look up severity and fix details externally:

- **CVSS score** — open the CVE's NVD entry with the configured
  `chrome-devtools` browser tools to get the severity rating.
- **Fixed version and references** — browse the authoritative sources below
  or use the proxy-backed `gh` CLI for public GitHub advisories and fix commits;
  collect and record these links for later use in the Jira comment:
  - NVD entry URL (e.g., `https://nvd.nist.gov/vuln/detail/CVE-YYYY-NNNNN`)
  - Language-specific advisory (e.g., Go: `https://pkg.go.dev/vuln/GO-YYYY-NNNN`,
    Python: the relevant GitHub Security Advisory)
  - Upstream fix (PR or commit URL)

  These links are the **proof** for the vulnerable version range
  and the fixed version. Always verify the fixed version from
  an authoritative source (NVD, language advisory DB, or the
  upstream PR/release notes) — do not rely solely on web search
  summaries.

If a required source cannot be retrieved, report that blocker rather than
guessing severity, affected versions, or fixed versions.

If the issue is missing a CVE ID or the affected package
is unclear from the flaw text, ask the user to clarify.

## Step 2: Assess Impact

**Special case — productized rules images**: match the component
case-insensitively in this order:

1. If it contains `lightspeed-services-acm`, use the ACM workflow.
2. Otherwise, if it contains `lightspeed-services-ocp` or
   `ocp-rules-rhel9`, use the OCP workflow.

Follow the matching reference instead of the generic repository and
production-update flow below:

- `lightspeed-services-acm/ocp-rules-rhel9` →
  @reference/insights-on-prem-acm.md (repo
  `RedHatInsights/lightspeed-advisor-on-premise-ocp`, GitHub — PR against
  `main`, no `public` branch in this repository; layered on the OCP image —
  base-only packages are fixed in `rules-containers` first; ACM-owned shared
  pins may need an ACM fix too; released by Konflux, published to registry.redhat.io)
- `lightspeed-services-ocp/ocp-rules-rhel9` →
  @reference/rules-containers-public.md (repo `ccx/rules-containers`, GitLab,
  **`public` branch**; production = registry.redhat.io catalog publication)

Both images have **no app-interface deployment** — the production gate is
catalog publication, not an app-interface MR.

Determine whether this project is affected:

1. **Check if the package is a dependency** — Identify the source repository
   from the ticket's component or application `repo:` label using the active
   profile's `project-repos.json`. The `repo:app-interface` label identifies
   the deployment configuration. Check the source dependencies for the package
   (e.g. Jira's `NLTK` may appear as `nltk`). Packages can also be installed
   at build time, so verify the runtime image in step 5.
2. **Check the installed version** — if found, compare the installed version
   with the vulnerable version range.
3. **Check if the vulnerable code path is reachable** — if
   the CVE targets a specific feature or module of the
   package, search the codebase for imports and usage of
   that feature. If the project never calls the affected
   API, it may be installed at build time.
4. **Check transitive dependencies** — if the package isn't
   a direct dependency, check whether it appears as a
   transitive dependency in the dependency tree. Trace which direct
   dependency pulls it in. Check things like `uv.lock` or `go.sum`.
5. **Verify the runtime image** — follow section 4b of `/cve-workflow` to
   identify and scan the deployed or customer-published digest before choosing
   a resolution path. For a production-scoped ticket, use the deployed scan
   even if a different `:latest` digest is vulnerable. A missing match only
   proves absence if the scan succeeded and covered the affected ecosystem.
   If verification is inconclusive, report the blocker and leave the ticket
   open with its existing estimate.

For `registry.redhat.io` images, load @reference/redhat-registry-proxy.md and
use its Skopeo-to-OCI workflow before scanning with Syft. Direct Syft registry
access does not use the team proxy mapping.

For embedded native dependencies, incomplete scanner coverage or SBOM/runtime
discrepancies, follow @reference/native-image-verification.md before escalating.
Existing verification and closure rules still apply.

### Lightwell access and direct-image Rust wheel fallback

If the investigation appears to require the Lightwell Python packaging index
(for example a Lightwell URL, source archive, wheel, or hashed Lightwell
lockfile needs confirmation), probe access with the helper before any artifact
download:

```bash
python3 instance/developer-bot/agent/.opencode/skills/resolve-cve/scripts/lightwell_get.py \
  probe /packages-redhat/lightwell/python/validated/simple/<normalized-package>/
```

For a known artifact path, probe the gateway-relative artifact path:

```bash
python3 instance/developer-bot/agent/.opencode/skills/resolve-cve/scripts/lightwell_get.py \
  probe /packages-redhat/api/pulp-content/lightwell/python/validated/<artifact>
```

If the probe succeeds and the artifact remains necessary, download with:

```bash
python3 instance/developer-bot/agent/.opencode/skills/resolve-cve/scripts/lightwell_get.py \
  get /packages-redhat/api/pulp-content/lightwell/python/validated/<artifact> \
  /tmp/opencode/<artifact>
```

If the user says to skip Lightwell, or the probe fails, do not keep retrying
Lightwell/package-index access. For Rust-code CVEs that may be embedded in
Python wheels/native extensions, scan the published container image directly:

```bash
python3 instance/developer-bot/agent/.opencode/skills/resolve-cve/scripts/container_rust_wheel_scan.py \
  --image "<published-image-ref>" \
  --crate "<rust-crate-name>" \
  --cve "<CVE-ID>"
```

Treat `status: "native_evidence_found"` / `native_findings` as positive runtime
evidence. Treat `status: "text_reference_found"` / `text_findings` as source or
build follow-up leads only, not proof that vulnerable code is compiled into the
runtime. Treat `status: "not_found"` as negative observable evidence only: for
stripped Rust extensions, record the remaining limitation unless exact
Cargo-auditable inventory, exact build lockfile, or equivalent supplier/build
metadata proves absence for those runtime binaries.

## Step 3: Present Assessment

Present the finding to the user clearly:

```
CVE Assessment: {CVE-ID}

Package: {package name}
Vulnerable versions: {range}
Installed version: {version}
Direct dependency: {yes/no — if no, pulled in by {parent}}

Verdict: {NOT AFFECTED / AFFECTED — bump needed / AFFECTED — code change needed}

Reasoning:
- {why this verdict — e.g., "package not in dependency tree",
  "installed version is outside vulnerable range",
  "vulnerable API is not used by this project",
  "project uses the affected code path in module X"}
```

**GATE — do not start remediation without user acknowledgment in this
interactive skill.** For a potential NOT AFFECTED verdict, proceed directly to
Path A's production/published-image scan. No acknowledgment is required for
the coordinator to close a verified NOT AFFECTED ticket.

## Step 4: Resolve

Based on the verified verdict:

### Path A: Not Affected

Follow sections 4b and 5 of `/cve-workflow`. Verify the actual deployed image
for standard components or the relevant published `registry.redhat.io` image
for productized rules CVEs. If the scan proves NOT AFFECTED and no remediation
is pending, the coordinator posts the evidence in Jira, sets Story Points to 1,
and transitions to Done (or the equivalent Closed status) without asking for
confirmation. Specialists only return scan evidence.

If production is affected or verification is inconclusive, do not close or
change Story Points. Use the applicable promotion/release or blocker path in
`/cve-workflow`. When running interactively, obtain user acknowledgment before
starting any remediation.

### Path B: Dependency Bump

Check in the repository pull requests when was the last time the package was bumped.
If it was more than 30 days ago, ask the user if they want to bump the package.
If they do, please help them with the process.

After the bump, verify the new version installed in the `latest` image is
outside the vulnerable range. You may need to wait for the user to merge
the PR.

If the latest release is still vulnerable, stop and tell the user — no fix is
available upstream yet.

Then add a Jira comment via `acli`:

```
acli jira workitem comment create --key {Jira Key} --body '{comment text}'
```

Comment text:

```
**Resolution: Dependency bumped**

{CVE-ID} targets {package} versions {range}.
Bumped {package} from {old version} to {new version}.

References:
- {NVD URL}
- {Language advisory URL}
- {Upstream fix PR/commit URL}

Lint/types/tests: passing.
```

Please add any links or even terminal output, both command and stdout, that would prove your statement is true.

Do NOT close the ticket yet — proceed to the production image update below.

### Path C: Code Change (Rare)

1. Explain to the user what code change is needed and why.
   This is unusual — confirm the approach before
   implementing.
2. Add a Jira comment summarizing the code change
   (`acli jira workitem comment create`).

Do NOT close the ticket yet — proceed to the production image update below.

### Paths B & C: Production Image Update (required before closing)

After the repo PR is merged, the ticket is NOT done until production is also updated.

**Exception — productized rules images** (`lightspeed-services-ocp/ocp-rules-rhel9`
and `lightspeed-services-acm/ocp-rules-rhel9`): these images are not deployed
via app-interface. Production means the fixed image is released and published
to `registry.redhat.io` (see @reference/rules-containers-public.md and
@reference/insights-on-prem-acm.md). Never create an app-interface MR for
them. **Skip the generic app-interface steps below** and follow the applicable
reference for the image build, release, and catalog-publication gate. For an
inherited-package ACM CVE, also verify that the ACM `Dockerfile` `FROM` at the
published source revision references the fixed OCP base tag and that the final
published ACM image's affected package versions are outside the vulnerable
range (published-image scan is the authoritative evidence; see the ACM
reference for provenance substitutes when build provenance is unavailable).
Never block the verdict on Quay/Konflux build provenance — the bot has no
credentials for those endpoints.

### Standard components: app-interface production update

The following generic app-interface procedure applies only to components
other than the productized rules images above.

The image needs time to build in Konflux and appear in Quay.

1. **Wait for image build**:
   - After the PR is merged, wait **20 minutes** for the
     Konflux pipeline to build and push the new image to Quay
   - Follow “Wait for image build” in `/cve-workflow` to verify the full
     output image reference for the merged revision in Quay.
   - If the image is not available after 20 minutes, wait
     another **20 minutes** and check again
   - If still not available after the second wait (40 minutes total), send the
     `image-build-timeout` notification through the CVE workflow's shared Slack
     webhook and stop. Use the `/slack-notify` wrapper with
     `SLACK_NOTIFY_MODE=immediate` and the configured `SLACK_WEBHOOK_URL`, include
     `<!subteam^S043UGRST2L>`, and never override the destination.

2. **Check production image in app-interface**:
   - Open the `app-interface` repository
   - Find the component's saas file or deployment config:
     ```
     find data/services/ -name "*.yml" -o -name "*.yaml" | xargs grep -l "<component>"
     ```
   - Extract the `ref:` or image tag currently deployed

3. **If production already uses the fixed image** (ref matches
   the merged commit or a newer build):
   - Ask user about Jira transition to "Closed" or "Done"

4. **If production uses an older image**:
   - Create an MR in app-interface to update the image
     reference to the newly built fixed version:
     - Push to the app-interface fork (from `project-repos.json`)
     - Use the shared `/push-and-pr` helper from the app-interface checkout (GitLab API with the configured fork and upstream)
     - Title: `Update <component> image to fix <CVE-ID>`
     - Description: Include CVE details, link to merged
       application PR, grype/syft scan results
   - Update Jira comment with the MR link
   - Transition ticket to "Code Review" (not Closed)
   - Tell the user: ticket stays open until the
     app-interface MR is merged and production is updated

## Step 5: Report

```
CVE {CVE-ID} resolved for {story_id}.

Verdict: {Not Affected / Bumped {package} to {version} / Code fix applied}
Jira: {commented / commented + transitioned to {status}}

{If files changed:}
Files changed:
  - {list files}

Ready to commit.
{End if}
```

If the user wants a commit (Path B or C), use message:

```
fix: resolve {CVE-ID} — bump {package} to {version}
```

or for code changes:

```
fix: resolve {CVE-ID} — {brief description}
```

## Constraints

- **User acknowledgment** — required before interactive remediation, not for
  Path A closure with verified production/published image scan evidence.
- **Jira transitions** — Path A posts the scan evidence and sets Story Points
  to 1 before moving to Done/Closed. For Paths B and C,
  do NOT close until the applicable production gate is complete:
  app-interface MR for standard components, or Konflux release and
  registry.redhat.io catalog publication for productized rules images
  (including verification of the published ACM build's OCP base reference
  and final affected package versions for inherited package CVEs — the
  published-image scan is the verdict evidence, not build attestations).
- **Minimal changes** — bump only the affected package,
  not all dependencies.
- **Disk hygiene** — the pod's ephemeral storage limit is 8Gi and is not
  persistent. A full image copy (~200MB), the extracted Grype DB (~1GB),
  and repository checkouts fit comfortably, but accumulated copies do not:
  after each Syft/Grype scan, delete the scratch OCI layout and any
  downloaded database tarball, keeping only `sbom.json`, digests, command
  logs, and small evidence files under `/home/botuser/data/cve-evidence/`.
  Repeated cycles must not re-copy an image whose digest has not changed —
  reuse the recorded SBOM instead. Ephemeral-storage eviction destroys all
  in-progress work including evidence files.
- **Grype DB** — `grype db update` downloads ~190MB and can exceed short
  timeouts through the outbound proxy; use a bounded timeout of at least
  300s, and retry at most once per cycle. Run scans with
  `GRYPE_DB_AUTO_UPDATE=false` once the database is present. A missing
  database is a tooling blocker, never a basis for a scan-free verdict.
- **Verify after every change** — lint, types, and unit
  tests must pass before declaring done.
- **Do not downplay severity** — if the project is
  affected, say so clearly. Do not stretch "not affected"
  reasoning to avoid work.
