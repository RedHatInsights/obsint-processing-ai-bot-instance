# Obsint proxy — sandbox services gateway

`deploy/proxy-template.yaml` exposes the **existing**
`devbot-obsint-processing-proxy` Deployment as an authenticated services
gateway for cross-cluster sandboxed agents. The change is additive: no second
Deployment, no new proxy image, and no changes to the legacy bot Service,
bot/monitoring NetworkPolicy rules, listeners, KEDA schedules, params, or
secret references. `deploy/template.yaml` (bot deployment) is untouched.

## Objects added to the existing proxy

| Object | Purpose |
| --- | --- |
| `oauth-services` sidecar (`:8453`) | oauth-proxy in front of the loopback mux `127.0.0.1:8454` |
| `Service ${PROXY_NAME}-gateways` | ClusterIP exposing only `:8453` |
| `Route ${PROXY_NAME}-services` | Edge TLS (Redirect), host `${SERVICE_GATEWAY_URL}` |
| NetworkPolicy rule | Router ingress (`network.openshift.io/policy-group: ingress`) on `:8453` only |

The cookie-signing secret is projected from the existing `${PROXY_SECRET_NAME}`
(`devbot-secrets`) key `session_secret`; no Secret objects are created or
duplicated.

## Pod service-account identity (important)

The Deployment pod spec uses the existing `devbot-proxy` ServiceAccount,
which is managed by the shared proxy deployment and bound to
`system:auth-delegator`. The sidecar's projected token is minted for that
pod ServiceAccount. This template does not create or manage the shared
ServiceAccount or its binding.

This changes the identity of the proxy container too, but it is harmless:
`automountServiceAccountToken` stays `false`, the proxy container has zero
`volumeMounts`, so it never sees any API token — it only loses its nominal
(unused) membership in `default`.

## Authentication contract

Mirrors the reviewed shared-proxy template in `OpenShift-Fleet/rehor`
(`deploy/template.yaml`):

- Clients present a dispatcher-minted service-account bearer token.
- The sidecar validates it via TokenReview and authorizes via
  `--openshift-delegate-urls` requiring `create` on
  `serviceaccounts/token` for `${MODEL_PROXY_TOKEN_SERVICE_ACCOUNT}`
  (default `devbot-memory-server`) — exactly the credential the dispatcher
  delivers to sandboxed agents.
- The mux itself never validates bearers; the sidecar is the authentication
  boundary.

## Projected API token (important)

The pod keeps `automountServiceAccountToken: false` so the secrets-holding
proxy container never receives an API token. The sidecar instead mounts a
projected volume (`token` with `expirationSeconds: 3600`, `kube-root-ca.crt`
as `ca.crt`, downward-API `namespace`; `defaultMode: 0644`) at the standard
path `/var/run/secrets/kubernetes.io/serviceaccount` — the pinned
`ose-oauth-proxy-rhel9` image uses client-go `rest.InClusterConfig()`, which
hardcodes that path. Do not use a custom mount path.

## Parameters

| Parameter | Default | Meaning |
| --- | --- | --- |
| `AGENT_HTTP_GATEWAY_ENABLED` | `false` | Gates the loopback mux `:8454`; sidecar returns 502 while off |
| `SERVICE_GATEWAY_URL` | `""` | Route host; empty = router-assigned. Pin a stable host when enabling |
| `MODEL_PROXY_TOKEN_SERVICE_ACCOUNT` | `devbot-memory-server` | SA identity the dispatcher mints tokens for |

## Status and rollout

This template alone does **not** activate the endpoint. It renders with the
gateway disabled (`AGENT_HTTP_GATEWAY_ENABLED=false`,
`SERVICE_GATEWAY_URL` empty) — the mux stays off and the sidecar returns 502.
The `session_secret` key in `devbot-secrets` is a mandatory volume for the
oauth sidecar, even while the gateway is disabled, so it must exist before
the template is first deployed.

To enable (separate app-interface change, not in this repo):

1. Set `AGENT_HTTP_GATEWAY_ENABLED=true` and pin `SERVICE_GATEWAY_URL` on the
   proxy template parameters in the app-interface SaaS file.
2. Grant the token-identity SA (`MODEL_PROXY_TOKEN_SERVICE_ACCOUNT`)
   `create` on `serviceaccounts/token` for itself (Role/RoleBinding), mirroring
   the dispatcher's token-request role.


## Lightwell Python package index credentials

Lightwell Python package access is distinct from registry/Skopeo access. The
ObsInt proxy template reserves `LIGHTWELL_SECRET_NAME` for a Vault-backed
Kubernetes Secret containing the package-index credential fields
`lightwell-username` and `lightwell-token`. The team Vault path is:

```text
insights/secrets/insights-stage/ccx-data-pipeline-stage/rehor-obsint/lightwell-python
```

These values are proxy-only credentials. App-interface maps that Vault path to
the `obsint-processing-lightwell-python` Secret, sets `LIGHTWELL_SECRET_NAME` on
the ObsInt proxy target, and enables the proxy and dispatcher Lightwell gateway
flags. The Lightwell index lives under `/packages-redhat/lightwell/python/validated/simple/`
on the services gateway origin. In dispatcher sandboxes, the ObsInt profile
declares `/usr/bin/curl` through dispatcher `sandbox.binaries`; use that
authorized curl with the OpenShell bearer for services-gateway access. The
proxy strips the sandbox bearer before injecting Lightwell credentials upstream.
See [Lightwell artifact downloads](../instance/developer-bot/agent/.opencode/skills/resolve-cve/reference/rules-containers-public.md#lightwell-artifact-downloads).

## Registry mirror rollout

[Rehor #736](https://github.com/OpenShift-Fleet/rehor/pull/736) adds the
dispatcher policy and proxy handlers needed by the existing sandbox
[registry client configuration](../instance/developer-bot/agent/.opencode/skills/resolve-cve/reference/redhat-registry-proxy.md).
The runner needs `/usr/bin/skopeo`; its image and the separately deployed
proxy/dispatcher images are independent.

Two additional proxy-template parameters control rollout:

- `AGENT_HTTP_REGISTRY_GATEWAY_ENABLED`, default `"false"`, enables the mirror
  handler on the existing HTTP mux.
- `REGISTRY_GATEWAY_SKIP_AUTH_REGEX`, default `"^$"`, exempts no HTTP paths.
  It is applied only to `oauth-services`. The narrow enabling value below
  allows the discovery ping and public digest signature objects.

### Check existing clients first

Before enabling the mirror on a hostname, check its existing canonical
`GET /v2/` consumers with their owners. The mirror replaces discovery for
every client on that mux with a local `401` and a bare `Bearer` challenge,
without a token realm. Skopeo uses its preset gateway bearer, but clients
expecting the previous response may fail. The internal `:8451` listener is
unaffected.

Absence of registry requests in incomplete logs does not establish that
there are no consumers. If any need the original behavior, or this cannot
be established, use a separate gateway deployment and hostname. This template
can be instantiated separately with a different `PROXY_NAME` and
`SERVICE_GATEWAY_URL`; changing the hostname alone while targeting the same
mux does not isolate discovery. Select that gateway through the consuming
profile's `PROXY_URL` only after its services have been verified. This changes
all of that profile's services-gateway routes, not just registry pulls.

### Apply through app-interface in order

The proxy target is in
`data/services/insights/platform-frontend-ai-dev/obsint-deploy.yaml`.
The `platform-frontend-ai-dev-agent-dispatcher` resource template in
`data/services/insights/platform-frontend-ai-dev/deploy.yml` has its own
template ref and `IMAGE_TAG` parameter.
Changing this instance's `dev-bot` submodule does not update either deployment.

1. Pin the proxy target to a revision of this repository containing these
   template parameters. Deploy the proxy image containing merge commit
   `2120561971736afb70a06abb91ecbd29546e567b` (or a later compatible release).
   That full commit tag is published for
   `quay.io/redhat-services-prod/hcc-platex-services/rehor-proxy`.
   Initially keep `REGISTRY_GATEWAY_SKIP_AUTH_REGEX: '^$'`.
2. After the client check above, set `AGENT_HTTP_GATEWAY_ENABLED: 'true'`
   and `AGENT_HTTP_REGISTRY_GATEWAY_ENABLED: 'true'` on the chosen proxy
   target. Confirm the upgraded deployment is ready before adding exemptions;
   a health check alone does not verify registry credentials or entitlements.
3. Set the OAuth exemption parameter to exactly this value on that target:

   ```yaml
   REGISTRY_GATEWAY_SKIP_AUTH_REGEX: '^(/v2/|/registry[.]redhat[.]io/containers/sigstore/registry[.]redhat[.]io/[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*(?:/[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*)*@sha256=[0-9a-f]{64}/signature-[1-9][0-9]*)$'
   ```

   Do not exempt `/v2/.*` or the manifest/blob subtree. oauth-proxy matches
   decoded paths independently of method; the upgraded mux must reject
   unsupported methods, encoded paths and queries. It serves the ping locally,
   and fetches only validated signature objects from the fixed public HTTPS
   store at `https://access.redhat.com/webassets/docker/content/sigstore/`.
   The gateway bearer and registry credentials never go to that store.
4. Deploy the dispatcher image containing the same merge commit (the full
   commit tag is published for
   `quay.io/redhat-services-prod/hcc-platex-services/rehor-agent-dispatcher`).
   Its deployment template must also contain the new
   `AGENT_DISPATCHER_REGISTRY_GATEWAY_ENABLED` parameter. Set it to `'true'`.
   Keep `AGENT_DISPATCHER_PROFILE_GATEWAY_ENABLED: 'true'` for profiles using
   `PROXY_URL`. The registry policy applies to the selected services origin.
5. Verify from a fresh sandbox: anonymous discovery returns `401` with
   `WWW-Authenticate: Bearer`; a pull without a valid gateway bearer is denied;
   authenticated `inspect --no-tags` and digest-pinned `copy` succeed with
   source signature verification enabled. Check existing canonical clients
   too, on their original hostname. Use an explicit published image tag,
   since not every repository supports `latest`.

The client uses the runtime-supplied `EXECUTOR_TOKEN` placeholder. Registry
credentials continue to come from the existing proxy-only
`REGISTRY_SECRET_NAME`; do not add them to `sandbox.env`.

### Rollback

Disable the dispatcher registry flag for new sessions and let active registry
operations finish before withdrawing the endpoint. Restore
`REGISTRY_GATEWAY_SKIP_AUTH_REGEX: '^$'` and reconcile the OAuth sidecar
**before** disabling the proxy mirror flag or reverting its image. Otherwise
an anonymous discovery request could reach the old credentialed backend.
If using a separate mirror deployment, restore the profile gateway selection
before retiring it. Recheck discovery for the original clients.
