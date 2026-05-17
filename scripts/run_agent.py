#!/usr/bin/env python3
from __future__ import annotations

import argparse

from slugops.agent import SlugOpsAgent


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the SlugOps campus-life agent.")
    parser.add_argument("request", nargs="+", help="User request for SlugOps")
    args = parser.parse_args()
    agent = SlugOpsAgent()
    print(agent.run(" ".join(args.request)))


if __name__ == "__main__":
    main()
