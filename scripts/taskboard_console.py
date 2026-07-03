#!/usr/bin/env python3
"""Console encoding helper for TASKBOARD control-plane entrypoints.

Control-plane payloads contain Chinese status names. Windows consoles and
pipes default to the locale code page (GBK), which garbles them (field
finding P2-6). Every CLI entrypoint reconfigures stdout/stderr to UTF-8 so
output is one consistent encoding for consoles, pipes, and subprocess
captures.
"""

import sys


def configure_utf8_output() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (OSError, ValueError):
            pass
