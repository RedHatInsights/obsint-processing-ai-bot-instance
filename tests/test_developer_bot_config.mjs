// Exercise the instance profile against the actual pinned coordinator loader.
// Install dev-bot/coordinator dependencies before running `node --test`.
import assert from "node:assert/strict";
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

test("CVE references are staged as instructions without widening directory access", async () => {
  const server = await createServer({
    root: coordinator,
    configFile: false,
    server: { middlewareMode: true, watch: null },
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
