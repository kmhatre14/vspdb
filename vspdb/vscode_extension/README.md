# vspdb auto-listen (VS Code extension)

The in-editor helper for [vspdb](https://pypi.org/project/vspdb/). It keeps a
`debugpy` listener running so:

```bash
python -m vspdb my_script.py 10
```

attaches the debugger and halts on the first line **with zero clicks**.

> You normally don't install this yourself. The `vspdb` Python package bundles it
> and installs it into VS Code automatically the first time you run
> `python -m vspdb` (or `python -m vspdb --setup`). After that, reload the VS Code
> window once to activate it.

## What it does

- On window open, starts a `debugpy` **attach + listen** session on a port unique
  to that workspace, and records it in `<workspace>/.vscode/vspdb.json`.
- Restarts the listener after each session ends, so every run attaches.
- `python -m vspdb` reads `vspdb.json` and connects to the right window.

## Settings

| Setting | Default | Meaning |
| --- | --- | --- |
| `vspdb.host` | `127.0.0.1` | Must match `python -m vspdb --host`. |
| `vspdb.port` | `5678` | Base port (each window offsets from here). |
| `vspdb.autoStart` | `true` | Auto-start/restart the listener. |

Command: `Ctrl+Shift+P` → **"vspdb: Start debug listener now"**.
