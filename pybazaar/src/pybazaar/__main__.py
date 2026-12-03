"""``python -m pybazaar [-room ROOM -launch ...]``: run the agent whose runtime folder is the
current directory (or ``--runtime DIR``). Same as the ``pybazaar`` command; see
:mod:`pybazaar.agents.operation` for the options."""

from .agents.operation import main

if __name__ == "__main__":
    main()
