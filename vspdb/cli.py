"""vspdb — run a Python script under the VS Code debugger from the terminal.

The goal: instead of hand-editing ``.vscode/launch.json`` every time you want to
debug a script that takes arguments, you just run::

    python -m vspdb my_script.py arg1 arg2

vspdb starts a ``debugpy`` debug server, makes VS Code attach to it, and halts on
the first line of *your* script — exactly as if you had set ``stopOnEntry``.

It supports two flows (and picks the right one automatically):

* **Listen flow (zero clicks per run).** Start the auto-generated
  "vspdb: Listen" configuration in VS Code once. VS Code then listens on the
  port; every ``python -m vspdb ...`` connects straight to it.
* **Attach flow (one F5 per run).** If nothing is listening, vspdb opens the
  port itself and waits. Press F5 and pick "vspdb: Attach" to attach.

Either way the ``.vscode/launch.json`` entries are created for you on first run.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import socket
import sys
from pathlib import Path

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 5678

ATTACH_CONFIG_NAME = "vspdb: Attach (connect to running script)"
LISTEN_CONFIG_NAME = "vspdb: Listen (zero-click, start me first)"


# --------------------------------------------------------------------------- #
# Argument handling
# --------------------------------------------------------------------------- #
def _split_argv(argv):
    """Split our own options from the target script and its arguments.

    Everything up to the first positional token is treated as a vspdb option;
    that first positional is the script, and everything after it belongs to the
    script (so the script can freely use ``--port`` etc. without clashing).
    """
    value_flags = {"--port", "-p", "--host"}
    opts = []
    i = 0
    while i < len(argv):
        tok = argv[i]
        if not tok.startswith("-"):
            return opts, tok, argv[i + 1:]
        opts.append(tok)
        # consume the value of "--port 5678" style flags (but not "--port=5678")
        if tok in value_flags and "=" not in tok:
            if i + 1 < len(argv):
                opts.append(argv[i + 1])
                i += 2
                continue
        i += 1
    return opts, None, []


def _build_parser():
    parser = argparse.ArgumentParser(
        prog="python -m vspdb",
        description="Run a Python script under the VS Code debugger, halting on the first line.",
        usage="python -m vspdb [options] <script.py> [script args...]",
    )
    parser.add_argument("--port", "-p", type=int, default=None,
                        help="Debug port. Default: read from .vscode/vspdb.json if the "
                             f"auto-listen extension wrote one, else {DEFAULT_PORT}.")
    parser.add_argument("--host", default=None,
                        help=f"Debug host/interface (default: {DEFAULT_HOST}).")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--listen", action="store_true",
                      help="Force listen mode: open the port and wait for VS Code to attach.")
    mode.add_argument("--connect", action="store_true",
                      help="Force connect mode: attach to a VS Code that is already listening.")
    parser.add_argument("--no-wait", action="store_true",
                        help="Don't block waiting for VS Code; run immediately (no stop-on-entry).")
    parser.add_argument("--no-stop", action="store_true",
                        help="Attach but do not halt on the first line.")
    parser.add_argument("--no-launch-json", action="store_true",
                        help="Do not create/update .vscode/launch.json.")
    parser.add_argument("--setup", action="store_true",
                        help="(Re)install the bundled VS Code helper extension and exit.")
    parser.add_argument("--no-ext", action="store_true",
                        help="Don't auto-install the VS Code helper extension on this run.")
    return parser


# --------------------------------------------------------------------------- #
# .vscode/launch.json management
# --------------------------------------------------------------------------- #
def _vspdb_configs(host, port):
    """The two attach configurations vspdb keeps in launch.json."""
    return [
        {
            "name": ATTACH_CONFIG_NAME,
            "type": "debugpy",
            "request": "attach",
            "connect": {"host": host, "port": port},
            "justMyCode": False,
        },
        {
            "name": LISTEN_CONFIG_NAME,
            "type": "debugpy",
            "request": "attach",
            "listen": {"host": host, "port": port},
            "justMyCode": False,
        },
    ]


def _strip_jsonc(text):
    """Best-effort strip of // and /* */ comments and trailing commas (JSONC)."""
    out = []
    i, n = 0, len(text)
    in_str = False
    quote = ""
    while i < n:
        c = text[i]
        if in_str:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if c == quote:
                in_str = False
            i += 1
            continue
        if c in ('"', "'"):
            in_str = True
            quote = c
            out.append(c)
            i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "*":
            i += 2
            while i + 1 < n and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(c)
        i += 1
    result = "".join(out)
    return re.sub(r",(\s*[}\]])", r"\1", result)


def _load_launch_json(path):
    raw = path.read_text()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return json.loads(_strip_jsonc(raw))


def ensure_launch_json(root, host, port):
    """Create/merge vspdb's attach configs into ``<root>/.vscode/launch.json``.

    Existing user configurations are preserved; we only add ours if a config of
    the same name isn't present. If the file exists but can't be parsed, we leave
    it untouched and print the configs so the user can add them manually.
    """
    vscode_dir = root / ".vscode"
    path = vscode_dir / "launch.json"
    data = {"version": "0.2.0", "configurations": []}

    if path.exists():
        try:
            parsed = _load_launch_json(path)
        except Exception:
            print(f"vspdb: could not parse {path}; not modifying it. "
                  "Add these configurations manually if needed:", file=sys.stderr)
            print(json.dumps(_vspdb_configs(host, port), indent=4), file=sys.stderr)
            return
        if isinstance(parsed, dict):
            data = parsed
        data.setdefault("version", "0.2.0")
        data.setdefault("configurations", [])

    existing_names = {c.get("name") for c in data["configurations"] if isinstance(c, dict)}
    added = False
    for cfg in _vspdb_configs(host, port):
        if cfg["name"] not in existing_names:
            data["configurations"].append(cfg)
            added = True

    if added:
        vscode_dir.mkdir(exist_ok=True)
        path.write_text(json.dumps(data, indent=4) + "\n")
        print(f"vspdb: wrote attach configs to {path}", file=sys.stderr)


# --------------------------------------------------------------------------- #
# Connection handling
# --------------------------------------------------------------------------- #
def _extension_source():
    """Path to the bundled VS Code extension shipped inside the package."""
    return Path(__file__).resolve().parent / "vscode_extension"


def _vscode_extension_bases():
    """Existing VS Code extensions directories (local + Remote/SSH server)."""
    home = Path.home()
    bases = []
    for rel in (".vscode/extensions", ".vscode-server/extensions", ".vscode-remote/extensions"):
        p = home / rel
        if p.is_dir():
            bases.append(p)
    return bases


def ensure_extension_installed(force=False):
    """Install the bundled auto-listen extension into VS Code if not already there.

    Returns (newly_installed, folder_name). Best-effort: never raises. Skips
    cleanly when no VS Code extensions directory exists (e.g. VS Code not used).
    """
    src = _extension_source()
    try:
        pkg = json.loads((src / "package.json").read_text())
    except Exception:
        return False, None

    folder = "{}.{}-{}".format(
        pkg.get("publisher", "vspdb"), pkg.get("name", "vspdb-autolisten"),
        pkg.get("version", "0.0.0"))
    files = ["package.json", "extension.js", "README.md"]
    newly = False

    for base in _vscode_extension_bases():
        dest = base / folder
        # Remove stale/older copies of this extension so VS Code doesn't load two
        # listeners (e.g. an earlier manual install under a different publisher).
        for old in base.glob("*vspdb-autolisten*"):
            if old.resolve() != dest.resolve():
                shutil.rmtree(old, ignore_errors=True)
        if force or not dest.exists():
            try:
                shutil.rmtree(dest, ignore_errors=True)
                dest.mkdir(parents=True, exist_ok=True)
                for name in files:
                    s = src / name
                    if s.exists():
                        shutil.copy2(s, dest / name)
                newly = True
            except Exception:
                pass

    return newly, (folder if _vscode_extension_bases() else None)


def discover_endpoint(start_dir, explicit_host, explicit_port):
    """Resolve (host, port, source) for the debug connection.

    An explicit ``--port`` always wins. Otherwise we walk up from ``start_dir``
    (the script's directory) looking for ``.vscode/vspdb.json`` — written by the
    auto-listen VS Code extension — so the run attaches to the window that owns
    the script's project, not some other open window. Falls back to the defaults.
    """
    host, port, source = explicit_host, explicit_port, "default"

    if explicit_port is not None:
        source = "--port"
    else:
        d = start_dir
        while True:
            candidate = d / ".vscode" / "vspdb.json"
            if candidate.is_file():
                try:
                    data = json.loads(candidate.read_text())
                except Exception:
                    data = {}
                if data.get("port"):
                    port = int(data["port"])
                    if host is None:
                        host = data.get("host")
                    source = str(candidate)
                    break
            if d.parent == d:
                break
            d = d.parent

    return host or DEFAULT_HOST, port if port is not None else DEFAULT_PORT, source


def _is_listening(host, port):
    """True if something is already accepting connections on host:port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.3)
        return sock.connect_ex((host, port)) == 0


def _decide_mode(ns, host, port):
    if ns.listen:
        return "listen"
    if ns.connect:
        return "connect"
    # Auto: if VS Code is already listening (Listen config running), connect to it.
    return "connect" if _is_listening(host, port) else "listen"


# --------------------------------------------------------------------------- #
# Running the target with stop-on-entry
# --------------------------------------------------------------------------- #
def _set_location(node, lineno, col):
    for child in ast.walk(node):
        child.lineno = lineno
        child.col_offset = col
        if hasattr(child, "end_lineno"):
            child.end_lineno = lineno
        if hasattr(child, "end_col_offset"):
            child.end_col_offset = col + 1


def _compile_with_entry_breakpoint(source, filename):
    """Compile ``source`` with a ``debugpy.breakpoint()`` injected at the first
    real statement, so the debugger halts on the first line of the user's code.

    The injected call carries the line number of the first executable statement,
    so VS Code shows the stop on that line. Original line numbers are preserved,
    so tracebacks remain accurate.
    """
    tree = ast.parse(source, filename)
    body = tree.body
    insert_at = 0

    # Skip a leading module docstring.
    if (body and isinstance(body[0], ast.Expr)
            and isinstance(getattr(body[0], "value", None), ast.Constant)
            and isinstance(body[0].value.value, str)):
        insert_at = 1
    # Skip __future__ imports (which must remain first).
    while (insert_at < len(body) and isinstance(body[insert_at], ast.ImportFrom)
           and body[insert_at].module == "__future__"):
        insert_at += 1

    if insert_at >= len(body):
        return compile(tree, filename, "exec")  # nothing to stop on

    anchor = body[insert_at]
    injected = ast.parse("__import__('debugpy').breakpoint()").body
    for stmt in injected:
        _set_location(stmt, anchor.lineno, anchor.col_offset)
    body[insert_at:insert_at] = injected
    ast.fix_missing_locations(tree)
    return compile(tree, filename, "exec")


def run_script(script_path, script_args, stop_on_entry):
    """Execute ``script_path`` as ``__main__`` with ``script_args`` as argv."""
    source = script_path.read_text()
    if stop_on_entry:
        try:
            code = _compile_with_entry_breakpoint(source, str(script_path))
        except SyntaxError:
            code = compile(source, str(script_path), "exec")  # surface real error on exec
    else:
        code = compile(source, str(script_path), "exec")

    sys.argv = [str(script_path)] + list(script_args)
    sys.path.insert(0, str(script_path.parent))

    namespace = {
        "__name__": "__main__",
        "__file__": str(script_path),
        "__package__": None,
        "__doc__": None,
        "__loader__": None,
        "__spec__": None,
    }
    exec(code, namespace)


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #
def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    opts, script, script_args = _split_argv(argv)

    parser = _build_parser()
    ns = parser.parse_args(opts)

    # `--setup`: just (re)install the VS Code helper and exit. No script needed.
    if ns.setup:
        newly, folder = ensure_extension_installed(force=True)
        if folder:
            print(f"vspdb: installed VS Code helper '{folder}'.", file=sys.stderr)
            print("vspdb: reload VS Code once (Ctrl+Shift+P -> 'Developer: Reload "
                  "Window') to activate it.", file=sys.stderr)
        else:
            print("vspdb: no VS Code extensions directory found; nothing to install.",
                  file=sys.stderr)
        return 0

    if script is None:
        parser.print_help()
        return 2

    try:
        import debugpy
    except ImportError:
        print("vspdb requires 'debugpy'. Install it with:\n    pip install debugpy",
              file=sys.stderr)
        return 1

    script_path = Path(script).resolve()
    if not script_path.exists():
        print(f"vspdb: script not found: {script}", file=sys.stderr)
        return 1

    # Auto-install the bundled VS Code helper so a single `pip install vspdb` is
    # all the user needs. Opt out with --no-ext or VSPDB_NO_AUTO_EXTENSION=1.
    if not ns.no_ext and not os.environ.get("VSPDB_NO_AUTO_EXTENSION"):
        newly, folder = ensure_extension_installed()
        if newly and folder:
            print(f"vspdb: installed its VS Code helper '{folder}'. Reload VS Code once "
                  "(Ctrl+Shift+P -> 'Developer: Reload Window') to enable zero-click "
                  "attach.", file=sys.stderr)

    host, port, source = discover_endpoint(script_path.parent, ns.host, ns.port)
    if source not in ("default", "--port"):
        print(f"vspdb: using {host}:{port} from {source}", file=sys.stderr)

    if not ns.no_launch_json:
        ensure_launch_json(Path.cwd(), host, port)

    mode = _decide_mode(ns, host, port)
    client_attached = False

    if mode == "connect":
        print(f"vspdb: connecting to VS Code listener at {host}:{port} ...", file=sys.stderr)
        try:
            debugpy.connect((host, port))
            client_attached = True
            print("vspdb: attached to VS Code.", file=sys.stderr)
        except Exception as exc:  # noqa: BLE001 - report and fall back to listen
            print(f"vspdb: could not connect ({exc}); falling back to listen mode.",
                  file=sys.stderr)
            mode = "listen"

    if mode == "listen":
        debugpy.listen((host, port))
        print(f"vspdb: debug server listening on {host}:{port}", file=sys.stderr)
        if ns.no_wait:
            print("vspdb: --no-wait set; running without waiting for VS Code.", file=sys.stderr)
        else:
            print(f"vspdb: in VS Code, press F5 and choose '{ATTACH_CONFIG_NAME}'.",
                  file=sys.stderr)
            print("vspdb: waiting for the debugger to attach ...", file=sys.stderr)
            debugpy.wait_for_client()
            client_attached = True
            print("vspdb: attached. Running script.", file=sys.stderr)

    stop_on_entry = client_attached and not ns.no_stop
    run_script(script_path, script_args, stop_on_entry)
    return 0
