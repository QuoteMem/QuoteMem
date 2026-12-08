"""`python -m quotemem`: the `quotemem` command (the desktop app runs the service this way)."""

from quotemem.api.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
