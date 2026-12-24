"""What the backend asks of the system's malloc, and the memory it gives back."""

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from claudio_maestro import malloc
from claudio_maestro.agent.fake import FakeAgentClient
from claudio_maestro.app import create_app
from claudio_maestro.config import Settings


class FakeLibc:
    def __init__(self) -> None:
        self.options: list[tuple[int, int]] = []
        self.trims = 0

    def mallopt(self, option: int, value: int) -> int:
        self.options.append((option, value))
        return 1

    def malloc_trim(self, pad: int) -> int:
        self.trims += 1
        return 1


@pytest.fixture
def libc(monkeypatch: pytest.MonkeyPatch) -> FakeLibc:
    fake = FakeLibc()
    monkeypatch.setattr(malloc, "_glibc", lambda: fake)
    monkeypatch.delenv("MALLOC_ARENA_MAX", raising=False)
    monkeypatch.delenv("GLIBC_TUNABLES", raising=False)
    return fake


def test_threads_share_a_few_arenas(libc: FakeLibc) -> None:
    malloc.limit_arenas()
    assert libc.options == [(malloc.M_ARENA_MAX, malloc.ARENAS)]


@pytest.mark.parametrize(("name", "value"), [
    ("MALLOC_ARENA_MAX", "8"), ("GLIBC_TUNABLES", "glibc.malloc.arena_max=8"),
])
def test_a_limit_chosen_in_the_environment_wins(
    libc: FakeLibc, monkeypatch: pytest.MonkeyPatch, name: str, value: str,
) -> None:
    monkeypatch.setenv(name, value)
    malloc.limit_arenas()
    assert libc.options == []


def test_an_unrelated_tunable_does_not_count(libc: FakeLibc, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GLIBC_TUNABLES", "glibc.malloc.check=1")
    malloc.limit_arenas()
    assert libc.options == [(malloc.M_ARENA_MAX, malloc.ARENAS)]


def test_without_glibc_nothing_happens(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(malloc, "_glibc", lambda: None)
    malloc.limit_arenas()
    malloc.trim()


@pytest.mark.anyio
async def test_free_memory_goes_back_periodically(libc: FakeLibc) -> None:
    task = asyncio.create_task(malloc.run_periodic(0.001))
    async with asyncio.timeout(2):
        while libc.trims < 2:
            await asyncio.sleep(0.001)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.anyio
async def test_without_glibc_there_is_no_periodic_work(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(malloc, "_glibc", lambda: None)
    async with asyncio.timeout(2):
        await malloc.run_periodic(3600)


def test_the_app_limits_the_arenas_and_trims_while_it_runs(
    libc: FakeLibc, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    running: list[str] = []

    async def periodic() -> None:
        running.append("início")
        try:
            await asyncio.Event().wait()
        finally:
            running.append("fim")

    monkeypatch.setattr(malloc, "run_periodic", periodic)
    settings = Settings(home_dir=tmp_path, data_dir=tmp_path / "dados", update_check=False, usage_check=False)
    app = create_app(settings, agent_factory=lambda options: FakeAgentClient(options), history_exists=lambda *_: False)
    with TestClient(app, base_url="http://127.0.0.1:6660"):
        assert libc.options == [(malloc.M_ARENA_MAX, malloc.ARENAS)]
        assert running == ["início"]
    assert running == ["início", "fim"]
