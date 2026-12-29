from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ProviderResult:
    provider: str
    data: dict[str, Any]
    demo: bool
    errors: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


class DataProvider(ABC):
    name: str
    kind: str

    @abstractmethod
    async def fetch(self) -> ProviderResult:
        """Retrieve normalized data without allowing provider errors to escape."""

