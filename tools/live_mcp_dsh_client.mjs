// G24: smoke the gx3ctl MCP stdio server through the MCP client bundled with
// DSH (the same @modelcontextprotocol/client that @deepseek-ai/dsh-mcp-client
// uses).  Run with ELECTRON_RUN_AS_NODE=1 and the DeepSeek Harness executable
// (or any Node with the extracted packages).  The Python orchestrator
// (tools/live_mcp_dsh_client.py) starts the daemon/session and supplies:
//   GX3_MCP_PYTHON, GX3_MCP_CWD, GX3_MCP_SESSION_ID, GX3_MCP_OUT,
//   GX3_STATE_DIR, GX3_DSH_ASAR.
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

const env = process.env;
const asar = env.GX3_DSH_ASAR || "D:/Program/DeepSeek Harness/resources/app.asar";
const dist = `${asar}/dsh/node_modules/@modelcontextprotocol/client/dist/`;
const { Client } = await import(pathToFileURL(dist + "index.mjs").href);
const { StdioClientTransport } = await import(pathToFileURL(dist + "stdio.mjs").href);

const python = env.GX3_MCP_PYTHON;
const cwd = env.GX3_MCP_CWD;
const sid = env.GX3_MCP_SESSION_ID;
const outPath = env.GX3_MCP_OUT;
const serverEnv = {
  PYTHONPATH: cwd,
  PYTHONUTF8: "1",
};
if (env.GX3_STATE_DIR) serverEnv.GX3_STATE_DIR = env.GX3_STATE_DIR;

const out = {
  client: "DSH bundled @modelcontextprotocol/client (dsh-mcp-client dependency)",
  node: process.version,
  electron: process.versions.electron || null,
  server: { command: python, args: ["-m", "gxw3ctl", "mcp"], cwd },
  calls: {},
};

function payload(result) {
  if (result && result.structuredContent && typeof result.structuredContent === "object") {
    return result.structuredContent;
  }
  const text = result?.content?.[0]?.text;
  if (typeof text === "string") {
    try { return JSON.parse(text); } catch { return { raw: text }; }
  }
  return result;
}

const transport = new StdioClientTransport({
  command: python,
  args: ["-m", "gxw3ctl", "mcp"],
  cwd,
  env: serverEnv,
  stderr: "ignore",
});
const client = new Client({ name: "gx3-dsh-mcp-smoke", version: "1.0.0" });
try {
  await client.connect(transport);
  const listed = await client.listTools();
  out.tools = listed.tools.map((tool) => tool.name);
  out.tool_count = out.tools.length;
  const call = async (name, args) => {
    const res = await client.callTool({ name, arguments: args });
    return { isError: Boolean(res.isError), payload: payload(res) };
  };
  out.calls.ping = await call("ping", {});
  out.calls.sessions_list = await call("sessions_list", {});
  out.calls.project_info = await call("project_info", { session_id: sid });
  out.calls.read_ladder = await call("read_ladder", { session_id: sid, pou: "ProgPou" });

  const preview = await call("save", { session_id: sid });
  out.calls.save_preview = preview;
  const pdata = preview.payload?.data || {};
  const token = pdata.token;
  const runDir = pdata.run_dir || pdata.run_id;
  out.preview = { token: Boolean(token), run_id: pdata.run_id || null,
                  run_dir: pdata.run_dir || null };
  if (token && runDir) {
    const readToken = () => {
      try {
        const p = path.join(pdata.run_dir || "", "token.json");
        if (!pdata.run_dir || !fs.existsSync(p)) return null;
        return JSON.parse(fs.readFileSync(p, "utf8"));
      } catch { return null; }
    };
    out.calls.save_verify_only = await call("save", {
      session_id: sid, token, run_dir: runDir, dry_run: true });
    const tv = readToken();
    out.token_after_verify = tv ? { consumed_at: tv.consumed_at, applied_at: tv.applied_at } : null;
    out.calls.save_apply = await call("save", {
      session_id: sid, token, run_dir: runDir });
    const ta = readToken();
    out.token_after_apply = ta ? { consumed_at: ta.consumed_at, applied_at: ta.applied_at } : null;
    out.calls.project_info_after = await call("project_info", { session_id: sid });
    out.calls.save_replay = await call("save", {
      session_id: sid, token, run_dir: runDir });
  }
  out.ok = true;
} catch (exc) {
  out.ok = false;
  out.error = { type: exc?.constructor?.name || "Error", message: String(exc).slice(0, 800) };
} finally {
  try { await client.close(); } catch { /* best effort */ }
  if (outPath) fs.writeFileSync(outPath, JSON.stringify(out, null, 2), "utf8");
  console.log(JSON.stringify({ out: outPath, ok: out.ok, tool_count: out.tool_count }));
}
process.exit(out.ok ? 0 : 1);
