// Exercise the instance profile against the actual pinned coordinator loader.
// Install dev-bot/coordinator dependencies before running `node --test`.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = fileURLToPath(new URL("../", import.meta.url));
const coordinator = join(root, "dev-bot/coordinator");
const require = createRequire(join(coordinator, "package.json"));
const { createServer } = await import(pathToFileURL(require.resolve("vite")).href);

test("registry preflight accepts placeholders forwarded by the pinned runtime unchanged", async () => {
  const server = await createServer({
    root: coordinator, configFile: false,
    server: { middlewareMode: true, watch: null, ws: false },
  });
  const state = await mkdtemp(join(tmpdir(), "registry-runtime-contract-"));
  try {
    const { buildOpenCodeEnvironment } = await server.ssrLoadModule(
      "/src/runtimes/opencode/environment.ts",
    );
    const doc = await readFile(join(root,
      "instance/developer-bot/agent/.opencode/skills/resolve-cve/reference/redhat-registry-proxy.md"), "utf8");
    const sandbox = doc.split("### Dispatcher sandbox")[1].split("## Inspect and scan")[0];
    const block = sandbox.match(/```bash\n([\s\S]*?)```/)[1]
      .replace(/^scratch=.*$/m, 'scratch="$1"');
    for (const [index, reference] of ["executor", "memory_token", "BOT_MEMORY_TOKEN", "_provider42", "0"].entries()) {
      const placeholder = ["openshell", "resolve", "env", reference].join(":");
      // Exercise both explicit forwarding and the bootstrap's memory alias.
      for (const source of ["EXECUTOR_TOKEN", "BOT_MEMORY_TOKEN"]) {
        const environment = buildOpenCodeEnvironment({ base: {
          PATH: process.env.PATH,
          REHOR_INPUT_SOURCE: "sandbox",
          EXECUTOR_HTTP_URL: "https://gateway.example.test/executor/execute",
          [source]: placeholder,
        } });
        assert.equal(environment.EXECUTOR_TOKEN, placeholder);
        assert.equal(environment.BOT_MEMORY_TOKEN, undefined);
        const scratch = join(state, `${index}-${source}`);
        const result = spawnSync("bash", ["-c", block, "registry-setup", scratch], {
          env: environment, encoding: "utf8",
        });
        assert.equal(result.status, 0, `runtime-approved placeholder rejected: ${result.stderr}`);
        const conf = await readFile(join(scratch, "registries.conf.d/90-rehor-redhat.conf"), "utf8");
        assert.ok(conf.includes('location = "gateway.example.test/registry.redhat.io"'));
        assert.ok(!(result.stdout + result.stderr + conf).includes(placeholder));
        assert.equal(environment.EXECUTOR_TOKEN, placeholder);
      }
    }
  } finally {
    await server.close();
    await rm(state, { recursive: true, force: true });
  }
});

test("CVE references are staged as instructions without widening directory access", async () => {
  const server = await createServer({
    root: coordinator,
    configFile: false,
    server: { middlewareMode: true, watch: null, ws: false },
  });
  const state = await mkdtemp(join(tmpdir(), "developer-profile-"));
  try {
    const { loadOpenCodeProjectConfig } = await server.ssrLoadModule(
      "/src/runtimes/opencode/project-config.ts",
    );
    const { renderOpenCodeConfigForCycle, writeOpenCodeConfig } = await server.ssrLoadModule(
      "/src/runtimes/opencode/render.ts",
    );
    const profileRoot = join(root, "instance/developer-bot/agent");
    const profile = await loadOpenCodeProjectConfig(profileRoot, {
      scriptDir: join(root, "dev-bot"),
      workflow: "jira-sprint",
    });
    const deployment = JSON.parse(await readFile(
      join(root, "instance/developer-bot/opencode-deployment.json"), "utf8",
    ));
    const rendered = renderOpenCodeConfigForCycle(
      { model: "gpt-6.1-sol", allowedTools: ["Read", "Bash", "Skill", "Task"] },
      "rehor-openai", deployment, profile,
    );
    const references = [
      "native-image-verification.md",
      "redhat-registry-proxy.md",
      "insights-on-prem-acm.md",
      "rules-containers-public.md",
    ];
    // New cycles stage into new paths. Both must resolve to the captured files.
    for (const cycle of ["first", "resumed"]) {
      const files = await writeOpenCodeConfig(join(state, cycle), rendered);
      const config = JSON.parse(await readFile(files.configPath, "utf8"));
      for (const name of references) {
        const relative = `skills/resolve-cve/reference/${name}`;
        const staged = join(files.globalConfigDirectory, relative);
        assert.ok(config.instructions.includes(staged), `${name} not preloaded`);
        assert.equal(await readFile(staged, "utf8"),
          await readFile(join(profileRoot, ".opencode", relative), "utf8"));
      }
      const global = JSON.parse(await readFile(files.globalConfigPath, "utf8"));
      assert.deepEqual(global.policies, rendered.config.policies);
      assert.ok(global.policies.some((rule) => rule.resource === "external_directory:*"
        && rule.effect === "deny"));
      assert.deepEqual(
        global.permissions.filter((rule) => rule.action === "external_directory"
          && rule.effect === "allow").map((rule) => rule.resource).sort(),
        deployment.additionalDirectories.map((path) => `${path}/*`).sort(),
      );
    }
  } finally {
    await server.close();
    await rm(state, { recursive: true, force: true });
  }
});
