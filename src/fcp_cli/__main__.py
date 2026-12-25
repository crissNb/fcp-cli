"""Allow running via `python -m fcp_cli`."""

from fcp_cli.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
