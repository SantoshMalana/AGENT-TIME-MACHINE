"""Lets `python -m atm ...` work the same as the `atm` command."""

from .cli import main

raise SystemExit(main())
