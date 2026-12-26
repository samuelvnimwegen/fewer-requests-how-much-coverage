"""Optional memory limits for Record."""

from collections.abc import Callable
from dataclasses import dataclass, replace

from lesstests.subject.service import ContainerMemory, DatabaseService, DockerService
from lesstests.subject.subjects import Connection


@dataclass(frozen=True, slots=True)
class MemoryLimits:
    """The memory caps requested for one recording, in MiB."""

    app: int | None = None
    database: int | None = None
    test_heap: int | None = None

    def facts(self) -> dict[str, int]:
        """Keep only the limits the caller actually set.

        Returns:
            The limits in MiB, empty for an ordinary recording.
        """
        values = {"app_mib": self.app, "database_mib": self.database, "test_heap_mib": self.test_heap}
        return {key: value for key, value in values.items() if value is not None}

    def apply(self, connection: Connection) -> Callable[[], None] | None:
        """Configure the connection before discovery and service startup.

        Returns:
            A check to run before saving each attempt when a container has a limit.

        Raises:
            ValueError: If a limit has no matching process or conflicts with existing settings.
        """
        service = connection.service
        if self.test_heap is not None:
            connection.settings = replace(connection.settings, heap_mib=self.test_heap)
            connection.settings.heap_arguments([])
        if self.database is not None:
            if not isinstance(service, DatabaseService):
                raise ValueError("--database-memory-mib needs a database container")
            service.database_memory = ContainerMemory(self.database)
        if self.app is not None:
            if not isinstance(service, DockerService | DatabaseService):
                raise ValueError("--app-memory-mib needs an application container")
            service.memory = ContainerMemory(self.app)
        if (self.database or self.app) and isinstance(service, DockerService | DatabaseService):
            return service.check_memory
        return None
