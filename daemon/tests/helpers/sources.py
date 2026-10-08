"""Źródła testowe dla Supervisora."""

from pydantic import BaseModel

from deskstation.core.supervisor import PollingSource


class Value(BaseModel):
    n: int


class ScriptedSource(PollingSource):
    """Zwraca kolejne pozycje skryptu; ostatnia powtarza się. Wyjątek w skrypcie jest rzucany."""

    def __init__(
        self, topic: str, script: list[BaseModel | Exception], interval: float = 0.001
    ) -> None:
        self.topic = topic
        self._script = list(script)
        self._interval = interval
        self.calls = 0

    async def poll(self) -> BaseModel:
        self.calls += 1
        item = self._script.pop(0) if len(self._script) > 1 else self._script[0]
        if isinstance(item, Exception):
            raise item
        return item

    def interval(self) -> float:
        return self._interval
