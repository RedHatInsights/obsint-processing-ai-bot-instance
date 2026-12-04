// Opt-in acceptance test against the unchanged, pinned runtime and CLI.
// All model requests stay on loopback; no production services or credentials.
import assert from "node:assert/strict";
import { spawn, spawnSync } from "node:child_process";
import { mkdir, mkdtemp, readFile, realpath, rm, writeFile } from "node:fs/promises";
import { createServer as createHttpServer } from "node:http";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = fileURLToPath(new URL("../", import.meta.url));
const coordinator = join(root, "dev-bot/coordinator");
const require = createRequire(join(coordinator, "package.json"));
const { createServer } = await import(pathToFileURL(require.resolve("vite")).href);
const binary = process.env.REHOR_TEST_OPENCODE_BINARY;

test("native coordinator and CVE child receive references without external file access", {
  skip: !binary,
  timeout: 60000,
}, async () => {
  const version = spawnSync(binary, ["--version"], { encoding: "utf8" });
  assert.equal(version.status, 0, version.stderr);
  assert.equal(version.stdout.trim(), "opencode v2.1.2");
  const state = await realpath(await mkdtemp(join(tmpdir(), "developer-native-")));
  const workspace = join(state, "workspace");
  await mkdir(workspace);
  const outside = join(state, "outside.txt");
  await writeFile(outside, "OUTSIDE_CONTENT_MUST_NOT_LOAD");
  const requests = [];
  let call = 0;
  const model = createHttpServer(async (request, response) => {
    let body = "";
    for await (const chunk of request) body += chunk;
    const input = JSON.parse(body);
    requests.push(input);
    const user = input.messages.filter((message) => message.role === "user").at(-1);
    const text = typeof user?.content === "string" ? user.content
      : (user?.content ?? []).map((part) => part.text ?? "").join("");
    const read = text.startsWith("READ:")
      && !input.messages.some((message) => message.role === "tool");
    const delta = read ? { tool_calls: [{
      index: 0, id: `call_${++call}`, type: "function",
      function: { name: "read", arguments: JSON.stringify({ path: text.slice(5) }) },
    }] } : { content: "Fixture complete." };
    const chunk = (value, finish) => `data: ${JSON.stringify({
      id: "fixture", object: "chat.completion.chunk", created: 1, model: "fixture",
      choices: [{ index: 0, delta: value, finish_reason: finish }],
    })}\n\n`;
    response.writeHead(200, { "content-type": "text/event-stream" });
    response.end(`${chunk(delta, null)}${chunk({}, read ? "tool_calls" : "stop")}data: [DONE]\n\n`);
  });
  const loader = await createServer({
    root: coordinator, configFile: false,
    server: { middlewareMode: true, watch: null, ws: false },
  });
  let supervisor;
  try {
    await new Promise((resolve) => model.listen(0, "127.0.0.1", resolve));
    const { OpenCode } = await loader.ssrLoadModule("@opencode/client");
    const { loadOpenCodeProjectConfig } = await loader.ssrLoadModule(
      "/src/runtimes/opencode/project-config.ts",
    );
    const { renderOpenCodeConfigForCycle } = await loader.ssrLoadModule(
      "/src/runtimes/opencode/render.ts",
    );
    const { OpenCodeServerSupervisor } = await loader.ssrLoadModule(
      "/src/runtimes/opencode/process-supervisor.ts",
    );
    const profile = await loadOpenCodeProjectConfig(join(root, "instance/developer-bot/agent"), {
      scriptDir: join(root, "dev-bot"), workflow: "jira-sprint",
    });
    const deployment = JSON.parse(await readFile(
      join(root, "instance/developer-bot/opencode-deployment.json"), "utf8",
    ));
    // Keep the real profile/agent definitions; replace only model transport.
    deployment.providers = [{
      id: "rehor-openai", package: "@opencode/ai/providers/openai-compatible",
      settings: { baseURL: `http://127.0.0.1:${model.address().port}/v1` },
      models: deployment.providers[0].models,
    }];
    const renderedConfig = renderOpenCodeConfigForCycle(
      { model: "gpt-6.1-sol", allowedTools: ["Read", "Skill", "Task"] },
      "rehor-openai", deployment, profile,
    );
    supervisor = new OpenCodeServerSupervisor({
      command: binary, renderedConfig, workspaceRoot: workspace,
      workspaceOwnerUid: process.getuid(),
      base: { PATH: process.env.PATH, HOME: state, XDG_CACHE_HOME: join(state, "cache") },
      // Indexing is unrelated to instruction loading and excluded in this fixture.
      spawnProcess: (command, args, options) => spawn(command, args, {
        ...options, env: { ...options.env, OPENCODE_DISABLE_FFF: "1" },
      }),
    });
    const info = await supervisor.start(workspace, new AbortController().signal);
    const client = OpenCode.make({ baseUrl: info.baseUrl, headers: {
      authorization: `Basic ${Buffer.from(`opencode:${info.password}`).toString("base64")}`,
    } });
    const options = { signal: AbortSignal.timeout(30000) };
    const references = profile.settings.instructions.filter((path) => path.includes("/reference/"));
    assert.equal(references.length, 4);
    const referenceContents = references.map((path) => profile.files.find(
      (file) => file.path === path.replace(/^\.opencode\//, ""),
    ).content.trim());
    let parentID;
    for (const agent of ["developer-coordinator", "cve"]) {
      const session = await client.session.create({
        agent, parentID, location: { directory: workspace }, title: "Profile reference fixture",
        model: { providerID: "rehor-openai", id: "gpt-6.1-sol" },
      }, options);
      const start = requests.length;
      await client.session.prompt({ sessionID: session.id, text: "Check loaded instructions." }, options);
      await client.session.wait({ sessionID: session.id }, options);
      assert.equal((await client.session.get({ sessionID: session.id }, options)).outcome, "succeeded");
      const messages = requests.slice(start).flatMap((request) => request.messages);
      const context = messages.map((message) => typeof message.content === "string"
        ? message.content : (message.content ?? []).map((part) => part.text ?? "").join("\n")).join("\n");
      for (const content of referenceContents) {
        assert.ok(context.includes(content), `${agent} is missing a preloaded reference`);
      }
      if (!parentID) parentID = session.id;

      const denied = await client.session.create({
        agent, parentID, location: { directory: workspace }, title: "Directory boundary fixture",
        model: { providerID: "rehor-openai", id: "gpt-6.1-sol" },
      }, options);
      await client.session.prompt({ sessionID: denied.id, text: `READ:${outside}` }, options);
      await client.session.wait({ sessionID: denied.id }, options);
      const result = JSON.stringify(await client.session.context({ sessionID: denied.id }, options));
      assert.match(result, /Permission denied|Blocked by configuration policy/);
      assert.ok(!result.includes("OUTSIDE_CONTENT_MUST_NOT_LOAD"));
    }
  } finally {
    try {
      if (supervisor) await supervisor.stop();
    } finally {
      model.closeAllConnections();
      await new Promise((resolve) => model.close(resolve));
      await loader.close();
      await rm(state, { recursive: true, force: true });
    }
  }
});
