// vspdb auto-listen — keeps a debugpy listener alive so `python -m vspdb`
// attaches and stops on entry with zero clicks.
//
// This extension is installed automatically by the `vspdb` Python package
// (`python -m vspdb` copies it into VS Code on first run). You normally never
// install it by hand.
//
// Multi-window safe: each VS Code window picks a port derived from its workspace
// folder (so two projects don't fight over one port) and records the chosen
// host/port in <workspace>/.vscode/vspdb.json. `python -m vspdb` reads that file
// to connect to THIS project's window, not some other open window.

const vscode = require("vscode");
const net = require("net");
const fs = require("fs");
const path = require("path");

const CONFIG_NAME = "vspdb auto-listen";
let restarting = false;
let currentPort = null;

function settings() {
  const cfg = vscode.workspace.getConfiguration("vspdb");
  return {
    host: cfg.get("host", "127.0.0.1"),
    basePort: cfg.get("port", 5678),
    autoStart: cfg.get("autoStart", true),
  };
}

function workspaceFolder() {
  const folders = vscode.workspace.workspaceFolders;
  return folders && folders.length ? folders[0] : undefined;
}

// Stable per-workspace starting port so different windows don't all start at the
// same number (which would race for one port).
function startingPort(basePort, key) {
  let h = 0;
  for (let i = 0; i < key.length; i++) h = (h * 31 + key.charCodeAt(i)) >>> 0;
  return basePort + (h % 200); // basePort .. basePort+199
}

function findFreePort(host, from) {
  return new Promise((resolve) => {
    let port = from;
    const tryPort = () => {
      const srv = net.createServer();
      srv.once("error", () => {
        port += 1;
        if (port > from + 250) return resolve(from);
        tryPort();
      });
      srv.once("listening", () => srv.close(() => resolve(port)));
      srv.listen(port, host);
    };
    tryPort();
  });
}

function writePortFile(folder, host, port) {
  try {
    const dir = path.join(folder.uri.fsPath, ".vscode");
    fs.mkdirSync(dir, { recursive: true });
    fs.writeFileSync(
      path.join(dir, "vspdb.json"),
      JSON.stringify({ host, port }, null, 2) + "\n"
    );
  } catch (e) {
    /* ignore */
  }
}

async function startListener(reusePort) {
  const { host, basePort } = settings();
  const folder = workspaceFolder();
  const from = reusePort || startingPort(basePort, folder ? folder.uri.fsPath : "default");
  const port = await findFreePort(host, from);
  currentPort = port;
  if (folder) writePortFile(folder, host, port);

  const config = {
    name: CONFIG_NAME,
    type: "debugpy",
    request: "attach",
    listen: { host, port },
    justMyCode: false,
  };
  vscode.debug.startDebugging(folder, config).then(
    (ok) => {
      if (ok) {
        vscode.window.setStatusBarMessage(`vspdb: listening on ${host}:${port}`, 4000);
      } else {
        vscode.window.setStatusBarMessage(
          `vspdb: could not start listener on ${host}:${port}`,
          4000
        );
      }
    },
    () => {}
  );
}

function activate(context) {
  if (settings().autoStart) startListener();

  context.subscriptions.push(
    vscode.commands.registerCommand("vspdb.startListener", () => startListener())
  );

  // After a vspdb session ends (debuggee disconnected), bring the listener back
  // on the same port so the next terminal run attaches with no clicks.
  context.subscriptions.push(
    vscode.debug.onDidTerminateDebugSession((session) => {
      if (session.name === CONFIG_NAME && settings().autoStart && !restarting) {
        restarting = true;
        setTimeout(() => {
          restarting = false;
          startListener(currentPort);
        }, 300);
      }
    })
  );
}

function deactivate() {}

module.exports = { activate, deactivate };
