"""Smoke-test the wheel independently of the source checkout (python -I)."""

from __future__ import annotations

import os
import sys
from importlib.metadata import distributions
from pathlib import Path


def main() -> None:
    wheel, = Path(sys.argv[1]).resolve().glob("desktop_market_ticker-*.whl")
    sys.path.insert(0, str(wheel))
    distribution, = distributions(path=[str(wheel)])
    entry, = distribution.entry_points.select(group="console_scripts", name="desktop-ticker")
    assert callable(entry.load())

    import ticker

    assert str(wheel) in ticker.__file__
    assert distribution.version == ticker.__version__
    print(f"Checked {entry.name} {ticker.__version__} from {wheel.name}")
    tag = os.environ.get("GITHUB_REF", "")
    if tag.startswith("refs/tags/"):
        assert tag.removeprefix("refs/tags/").lower() == f"v{ticker.__version__}"


if __name__ == "__main__":
    main()
