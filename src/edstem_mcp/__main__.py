"""Entry point: `python -m edstem_mcp` or `edstem-mcp`."""

from __future__ import annotations

import sys

from edstem_mcp.server import run


def main() -> None:
    try:
        run()
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
