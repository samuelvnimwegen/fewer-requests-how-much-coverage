"""The `auto` command."""

import argparse

from lesstests.commands.record import RecordCommand
from lesstests.commands.reduce import ReduceCommand
from lesstests.commands.repair import RepairCommand
from lesstests.traffic.openapi import ApiDescription


class AutoCommand(RecordCommand):
    """Records, reduces and repairs in one go."""

    name = "auto"
    help = "Record, reduce and repair in one go"

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Add the options of `record` and `reduce`."""
        ReduceCommand.add_pick_options(parser)
        super().add_arguments(parser)

    def run(self, args: argparse.Namespace) -> int:
        """Run the three steps and stop at the first that fails.

        Returns:
            The exit code.
        """
        # A wrong description should show before the recording, which can take long.
        if args.openapi:
            ApiDescription.load(args.openapi)
        args.recording = args.out
        return super().run(args) or ReduceCommand().run(args) or RepairCommand().run(args)
