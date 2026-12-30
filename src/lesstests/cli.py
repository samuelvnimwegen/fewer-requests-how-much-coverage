"""The command line of lesstests."""

import argparse
import sys
from collections.abc import Sequence

from lesstests.commands.auto import AutoCommand
from lesstests.commands.bench import BenchCommand
from lesstests.commands.compare import CompareCommand
from lesstests.commands.coverage import CoverageCommand
from lesstests.commands.faults import FaultsCommand
from lesstests.commands.record import RecordCommand
from lesstests.commands.reduce import ReduceCommand
from lesstests.commands.repair import RepairCommand

COMMANDS = (
    AutoCommand(),
    RecordCommand(),
    ReduceCommand(),
    RepairCommand(),
    CoverageCommand(),
    FaultsCommand(),
    BenchCommand(),
    CompareCommand(),
)


def main(arguments: Sequence[str] | None = None) -> None:
    """Run one command. A known problem prints one line instead of a traceback."""
    parser = argparse.ArgumentParser(prog="lesstests", description=__doc__)
    subparsers = parser.add_subparsers(required=True, metavar="COMMAND")
    for command in COMMANDS:
        subparser = subparsers.add_parser(command.name, help=command.help)
        command.add_arguments(subparser)
        subparser.set_defaults(run=command.run)
    args = parser.parse_args(arguments)
    try:
        sys.exit(args.run(args))
    except (OSError, ValueError, RuntimeError) as error:
        sys.exit(f"lesstests: {error}")
