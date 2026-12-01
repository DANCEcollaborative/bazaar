#!/usr/bin/env python3
"""Run the echo agent: ``python agent.py -room ROOM01 -launch`` (from any directory)."""

from pathlib import Path

from pybazaar.agents.operation import main

if __name__ == "__main__":
    main(runtime_dir=str(Path(__file__).resolve().parent))
