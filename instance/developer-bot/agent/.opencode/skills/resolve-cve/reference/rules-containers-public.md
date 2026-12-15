# rules-containers public image (`lightspeed-services-ocp/ocp-rules-rhel9`)

Full remediation workflow for CVEs reported against the productized rules
image `lightspeed-services-ocp/ocp-rules-rhel9`. Team confirmation (Slack):
we manage this image in
[ccx/rules-containers](https://gitlab.cee.redhat.com/ccx/rules-containers),
and **the image comes from the `public` branch, not `master`**.

## Detection

The Jira summary names the image itself as the component:

```
CVE-YYYY-NNNNN lightspeed-services-ocp/ocp-rules-rhel9: {package}: {title} [services-ccx-default]
```

Treat the CVE as this workflow when the component (text between the CVE ID
and the first `:`) matches, case-insensitively, any of:

- `lightspeed-services-ocp/ocp-rules-rhel9` (exact product name)
- any component containing `ocp-rules-rhel9` or `lightspeed-services-ocp`

Check the ACM rule first: if the component contains `lightspeed-services-acm`,
use `insights-on-prem-acm.md` instead of this OCP workflow.

The component may contain slashes — do not split it on `/`.

## Repository and branch routing

| Item | Value |
| --- | --- |
| Repository | `https://gitlab.cee.redhat.com/ccx/rules-containers` (key `rules-containers` in `project-repos.json`) |
| Bot fork | `https://gitlab.cee.redhat.com/platform-experience-services-bot/rules-containers.git` |
| **Working branch** | **`public`** — explicitly fetch `upstream/public`, branch from it, and open MRs targeting `public` |
| Containerfile | `public.Containerfile` at the repo root of the `public` branch |
| Rules content | `ccx-rules-ocp/` — git submodule; run `git submodule update --init --recursive` after cloning |

**CRITICAL**: `master` builds a different image (`rules-containers-private`,
Konflux component `rules-containers-private`). Changes merged to `master` do
NOT fix CVEs against `lightspeed-services-ocp/ocp-rules-rhel9`. Always work on
`public`.

Before preparing the checkout, follow the productized-image repository preparation
override in `/cve-workflow`, including on retries. `origin` is the bot fork;
`upstream` is `ccx/rules-containers`. A default-branch single-branch clone may
not contain `origin/public`. Verify fork access with the bot identity; if it is
missing or inaccessible, report `needs_help` rather than switching identities.

## Image locations

| Stage | Image | Tags |
| --- | --- | --- |
| Built (dev) | `quay.io/redhat-user-workloads/obsint-processing-tenant/rules-containers/rules-containers-public` | commit SHA + date tag from `konflux.additional-tags` (e.g. `2026.10.28`) |
| Released (internal) | `quay.io/redhat-services-prod/obsint-processing-tenant/rules-containers/rules-containers-public` | same tags after Konflux release |
| Published (customers) | `registry.redhat.io/lightspeed-services-ocp/ocp-rules-rhel9` | `<date>-N` (e.g. `2026.10.28-1`), `latest`; see the [catalog page](https://catalog.redhat.com/en/software/containers/lightspeed-services-ocp/ocp-rules-rhel9/69a045356630515bf591ce04) |

## Build pipeline

- Konflux component `rules-containers-public` in the `obsint-processing-tenant`
  namespace; `.tekton/rules-containers-public-push.yaml` triggers on every push
  to `public` (PR pipeline: `rules-containers-public-pull-request.yaml`).
- Hermetic build via Hermeto. Python deps are prefetched from the pinned
  lockfiles; RPMs come from `deps/rpms.lock.yaml`.
- Integration tests (`pipelines/check-rules-are-runnable.yaml`) run the rules
  against a sample archive on every PR/push.
- Local (non-hermetic) build for verification falls back to public PyPI:
  `podman build -f public.Containerfile .`

## Where vulnerable code lives (public branch)

| Vulnerable item | Pinned in | Regenerate with |
| --- | --- | --- |
| Python runtime deps (most) | `deps/requirements-gitlab.in` → `deps/requirements-gitlab.txt` (hashed Lightwell lockfile) | `bash scripts/update_requirements.sh` (needs Lightwell netrc credentials for `packages.redhat.com`) |
| Source/VCS Python packages (e.g. `ccx-ocp-core`) | `deps-source/requirements.txt` plus matching resolver inputs in `deps/requirements-gitlab.in` / `scripts/pip_compile_deps.sh` | Synchronize the affected source and resolver pins, then `bash scripts/update_requirements.sh` |
| Build-time Python pins (e.g. `uv`) | `deps/requirements-build.in` → `deps/requirements-build.txt` | `bash scripts/update_requirements.sh` |
| RPMs (`python312`, `openssl`, `tar`) and runtime base image layers | `public.Containerfile` `FROM registry.access.redhat.com/ubi9-minimal:<tag>` + `microdnf install` list; `deps/rpms.in.yaml` → `deps/rpms.lock.yaml` | `bash scripts/update_rpm_lockfile.sh` (must run inside a `linux/amd64` UBI9 container; resolves against public UBI repos, no entitlement needed) |
| Rules content | `ccx-rules-ocp` submodule | normally handled by the rules release pipeline, not CVE fixes |

Notes:

- For `ccx-ocp-core`, keep the commit in `deps-source/requirements.txt` and
  `deps/requirements-gitlab.in` identical: installation uses the former while
  dependency resolution uses the latter. For `insights-core` / `rpm`, also
  update the temporary source URL/hash in `scripts/pip_compile_deps.sh` when
  changing their source pins. Stage every changed input and generated lockfile.
  Do not use `prepare_rules_bump.sh` for a dependency-only fix: it also changes
  the rules submodule and release tag. Do not assume release automation has
  kept these inputs synchronized; inspect the actual source revisions.
- When updating the runtime UBI base, change **both** the runtime `FROM` in
  `public.Containerfile` and `context.image` in `deps/rpms.in.yaml` to the same
  reference before regenerating `deps/rpms.lock.yaml`. The RPM helper reads
  the YAML context first; changing only `FROM` leaves resolution on the old base.
- The builder stage base (`registry.access.redhat.com/ubi9/python-312`) does
  not ship in the runtime image; verify with `syft` before treating its CVEs
  as affecting this image.
- `ARG/LABEL TAG_NAME` in `public.Containerfile` is the release date tag
  managed by the release pipeline. Leave it and the submodule untouched for
  dependency/base-image CVE fixes.
- Lockfile regeneration caveats (see the repo README): pip lockfiles resolve
  against the Lightwell validated index (curated; may not carry the fixed
  version yet), and after pip changes the RPM lockfile may need regeneration
  too (e.g. `rustc`/MSRV constraints for build backends like `maturin`).

## Resolution workflow

1. **Assess**: for the published `registry.redhat.io` image, follow
   @reference/redhat-registry-proxy.md to download through Skopeo and scan the
   local OCI image with Syft (use the affected catalog tag, or `:latest` when
   appropriate). Direct Syft registry scans apply only to internal Quay images.
   Map each affected package to its pin
   location in the table above. Compare against the vulnerable range. For exact
   supplier artifacts, check the paired published `-source` tag for prefetched
   wheels and source archives. Match their hashes to the historical lockfile
   and the wheel's native file hashes to the runtime image.
2. **Fix on `public`**: create a branch from freshly fetched `upstream/public`, bump the pin
   (or base image tag), regenerate the matching lockfile(s). In dispatcher
   sandboxes, use [Lightwell artifact downloads](#lightwell-artifact-downloads)
   to inspect or retrieve packages. If lockfile regeneration cannot run
   (missing an authenticated index client or a UBI9 container), report the
   exact blocker and request manual help with regeneration. Leave hashed
   lockfile entries to the generator.
3. **Verify locally**: `podman build -f public.Containerfile .` (or Buildah
   using @reference/redhat-registry-proxy.md) then
   `syft`/`grype` the local image to confirm the package version moved
   outside the vulnerable range.
4. **MR to `public`**: push the task branch to the bot fork
   (`platform-experience-services-bot/rules-containers`). Use `glab api`, not `glab mr create`:
   the proxy executes remotely without the local checkout context.
   First read the upstream project ID:
   ```bash
   glab api 'projects/ccx%2Frules-containers' --hostname gitlab.cee.redhat.com
   ```
   Create the cross-project MR on the **source fork**, explicitly naming the
   upstream target project ID returned above and the `public` target branch:
   ```bash
   glab api 'projects/platform-experience-services-bot%2Frules-containers/merge_requests' \
     --hostname gitlab.cee.redhat.com --method POST \
     --field target_project_id='<upstream-project-id>' \
     --raw-field source_branch='<task-branch>' --raw-field target_branch=public \
     --raw-field title='<title>' --raw-field description='<description>'
   ```
   Substitute the real values; pass the description as one safely quoted
   argument with actual newlines. Record the returned upstream MR URL and
   `iid` in task `metadata.prs` with `repo: "rules-containers"` and
   `host: "gitlab"`. Add the standard attribution comment, link it in Jira,
   transition to "Code Review", and send the `rules-image-mr` notification.
   See the [GitLab create-MR API](https://docs.gitlab.com/api/merge_requests/#create-a-merge-request)
   for the source-project endpoint and `target_project_id` field.
5. **Konflux build**: after merge, the push pipeline builds hermetically.
   Wait ~20 minutes, then verify the new image with
   `skopeo inspect` / `syft` on
   `quay.io/redhat-user-workloads/obsint-processing-tenant/rules-containers/rules-containers-public:<merge-sha>`.
6. **Production = catalog publication, NOT app-interface**:
   - This image has **no app-interface deployment**. Never create an
     app-interface MR for it and do not add the `repo:app-interface` label.
   - Production for this image means the fixed build is **released** to
     `quay.io/redhat-services-prod/obsint-processing-tenant/rules-containers/rules-containers-public`
     and **published** to `registry.redhat.io/lightspeed-services-ocp/ocp-rules-rhel9`
     (visible on the catalog page). Release/publishing normally happens
     through the Konflux release flow driven by
     [ccx-rules-releaser](https://gitlab.cee.redhat.com/ccx/ccx-rules-releaser)
     during a rules release.
   - If a new release/publish needs a manual action the bot cannot perform
     (Konflux release, new rules tag), send the WatchDuty `needs_help`
     notification with the blocker and keep the ticket in "Code Review".
   - After a successful rules release, the releaser's `trigger-insights-on-prem`
     job starts the `.gitlab/standalone-pipelines/insights-on-prem.yaml` child.
     It waits for the OCP tag in Pyxis, refreshes the ACM base and lockfiles,
     and opens a GitHub PR. `INSIGHTS_ON_PREM_PIPELINE` is the variable for
     running that workflow separately, not the child job's name. The child is
     asynchronous and allowed to fail without failing the parent release;
     an ad-hoc image publication alone does not trigger it. Check the child
     result and resulting ACM PR, and reuse an existing matching PR. If the
     handoff is missing or failed, record it and request `needs_help`; for a
     related ACM ticket, follow its manual base-bump workflow if authorized.
     Do not claim the ACM update completed from OCP publication alone.
7. **Close** only after the fixed image is published to registry.redhat.io
   (clear the prod gate with the standard marker sequence).

## Lightwell artifact downloads

In a fresh dispatcher sandbox, get the services gateway origin from
`EXECUTOR_HTTP_URL`. The index is mounted at `/packages-redhat/lightwell/python/validated/simple/`
on that origin. The gateway requires an OpenShell bearer even though the proxy
provides the upstream Lightwell credentials. Use the dispatcher-authorized
`/usr/bin/curl` declared by this profile's Rehor #786 `sandbox.binaries` entry,
and the existing `EXECUTOR_TOKEN` placeholder. The supervisor resolves the
placeholder for the gateway. Leave its proxy environment in place and keep
Lightwell credentials in the proxy Secret.

Run this in the same Bash invocation as the `lightwell_get` calls.

```bash
set +x
lightwell_origin=$(python3 - <<'PY'
import os
import re
from urllib.parse import urlsplit

endpoint = os.environ.get("EXECUTOR_HTTP_URL", "")
if not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::[0-9]+)?/executor/execute", endpoint):
    raise SystemExit("Expected the HTTPS services gateway executor endpoint")
try:
    route = urlsplit(endpoint)
    if route.port == 0 or not all(
        re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
        for label in route.hostname.split(".")
    ):
        raise ValueError
except ValueError:
    raise SystemExit("Invalid services gateway origin") from None

placeholder = r"openshell:resolve:" r"env:[A-Za-z0-9_]+"
if not re.fullmatch(placeholder, os.environ.get("EXECUTOR_TOKEN", "")):
    raise SystemExit("Missing or invalid OpenShell executor placeholder")
print(f"https://{route.netloc}")
PY
) || exit 1

lightwell_get() {
    local path="$1" output="$2" temporary response
    case "$path" in
        /packages-redhat/lightwell/python/validated/*|/packages-redhat/api/pypi/*|/packages-redhat/api/pulp-content/*) ;;
        *) printf '%s\n' 'Expected a gateway-relative Lightwell path' >&2; return 1 ;;
    esac
    temporary=$(mktemp -- "${output}.XXXXXX") || return 1
    if response=$(/usr/bin/curl --disable --silent --show-error --globoff \
        --proto '=https' --proto-redir '=https' --location --max-redirs 5 \
        --connect-timeout 15 --max-time 120 \
        --header "Authorization: Bearer $EXECUTOR_TOKEN" \
        --output "$temporary" --write-out '%{http_code} %{url_effective}' \
        --url "$lightwell_origin$path") && [[ "${response%% *}" == 200 ]]; then
        if [[ "${response#* }" == "$lightwell_origin/packages-redhat/"* ]]; then
            mv -- "$temporary" "$output" && return 0
        else
            printf '%s\n' 'Lightwell gateway redirected outside its package paths' >&2
        fi
    else
        printf 'Lightwell gateway download failed (HTTP %s)\n' "${response%% *}" >&2
    fi
    rm -f -- "$temporary"
    return 1
}
```

Call `lightwell_get` with `/packages-redhat/lightwell/python/validated/simple/<normalized-package>/`
and a scratch filename to inspect available versions. Select a compatible wheel
or the requested source archive from the index and call `lightwell_get` with its
gateway-relative `/packages-redhat/...` path and a scratch filename. Resolve
relative links against the package page and compare the artifact's SHA-256 to
the lockfile. A wheel can then be installed from disk with `uv --offline`. The
gateway bearer is required on both index and artifact requests. An ordinary
`pip` or `uv` index invocation does not send this bearer. Report the exact HTTP
status and request path if the authenticated request fails.

## Notification differences

- MRs here are GitLab MRs like app-interface: `/wait-for-ci` is GitHub-only,
  so do not run it. Send the dedicated `rules-image-mr` WatchDuty
  notification from `/cve-workflow` right after MR creation (WatchDuty mention,
  resource ID `ccx/rules-containers!<MR-NUMBER>`).
- State clearly in every notification that the fix targets the `public`
  branch image and that production completion is catalog publication.
