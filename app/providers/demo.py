import json
from pathlib import Path

from app.providers.base import DataProvider, ProviderResult


class DemoProvider(DataProvider):
    name = "fixture-demo-v1"
    kind = "aggregate"

    def __init__(self, fixture_path: Path):
        self.fixture_path = fixture_path

    async def fetch(self) -> ProviderResult:
        try:
            payload = json.loads(self.fixture_path.read_text(encoding="utf-8"))
            return ProviderResult(provider=self.name, data=payload, demo=True)
        except (OSError, json.JSONDecodeError) as exc:
            return ProviderResult(
                provider=self.name,
                data={},
                demo=True,
                errors=[f"Fixture demo non disponibile: {exc}"],
                missing=["macro", "sectors", "stocks", "news"],
            )

