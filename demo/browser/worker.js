import { loadPyodide } from "./runtime/pyodide.mjs";

let runtime;
let processJson;
let version;

async function localFetch(path, kind) {
  const response = await fetch(new URL(path, import.meta.url), { cache: "no-cache" });
  if (!response.ok) throw new Error("asset unavailable");
  return response[kind]();
}

try {
  const manifest = await localFetch("./manifest.json", "json");
  if (!/^ko_pii-[0-9.]+-py3-none-any\.whl$/.test(manifest.wheel)) throw new Error("invalid manifest");
  const wheel = await localFetch("./" + manifest.wheel, "arrayBuffer");
  const digest = Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", wheel)), b => b.toString(16).padStart(2, "0")).join("");
  if (digest !== manifest.sha256) throw new Error("wheel mismatch");
  runtime = await loadPyodide({ indexURL: new URL("./runtime/", import.meta.url).href });
  runtime.unpackArchive(wheel, "zip", { extractDir: "/ko-pii" });
  runtime.runPython("import sys; sys.path.insert(0, '/ko-pii')");
  runtime.runPython(await localFetch("./engine.py", "text"));
  version = runtime.runPython("__version__");
  if (version !== manifest.version) throw new Error("version mismatch");
  processJson = runtime.globals.get("process_json");
  postMessage({ ready: true, version });
} catch {
  postMessage({ ready: false, error: "engine_setup_failed" });
}

self.onmessage = ({ data }) => {
  if (!processJson || !Number.isSafeInteger(data.id)) return;
  let result;
  try {
    result = JSON.parse(processJson(JSON.stringify(data.payload)));
  } catch {
    result = { error: "processing_failed" };
  }
  postMessage({ id: data.id, result });
};
