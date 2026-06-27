"""vspdb — run a Python script under the VS Code debugger straight from the terminal.

    python -m vspdb my_script.py arg1 arg2

See :mod:`vspdb.cli` for the implementation.
"""

from vspdb.cli import main

__all__ = ["main"]
__version__ = "0.1.0"
