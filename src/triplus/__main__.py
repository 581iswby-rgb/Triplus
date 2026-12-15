"""Allow running `python3 -m triplus ...` directly from source or bundled pylib."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
