#!/usr/bin/env python3
"""Run the Jeopardy agent with the Python port: ``python agent.py -room jeopardybigwgu01 -launch``.

Uses the same agent.xml and properties as the Java jar. Behaviours not yet ported
to Python are skipped (each is logged as an error at startup).
"""

from pathlib import Path

from pybazaar.agents.operation import main

if __name__ == "__main__":
    main(runtime_dir=str(Path(__file__).resolve().parent))
