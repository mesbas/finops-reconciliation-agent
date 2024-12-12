"""Demo: reconcile October 2026 cash.

Run with:  python -m recon.demo
"""

from __future__ import annotations

from .agent import ReconciliationAgent
from .data import PERIOD, sample_period


def main() -> None:
    print(ReconciliationAgent().run(sample_period(), PERIOD).to_markdown())


if __name__ == "__main__":
    main()
