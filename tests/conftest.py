import pytest

from shared.messaging import InMemoryEventBroker


class FakeEurekaClient:
    def __init__(self, response=None, error=None):
        self.response = (
            response
            if response is not None
            else {"id": "BIKE-01", "model": "Veturilo Standard", "status": "free"}
        )
        self.error = error
        self.calls = []
        self.started = False
        self.stopped = False

    async def start(self):
        self.started = True

    async def stop(self):
        self.stopped = True

    async def do_service(self, service_name, path, return_type=None, timeout=None):
        self.calls.append((service_name, path, return_type, timeout))
        if self.error is not None:
            raise self.error
        return self.response


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def fake_eureka_factory():
    return FakeEurekaClient


# fabryka prostego brokera w pamieci do testow jednostkowych
@pytest.fixture
def fake_broker_factory():
    return InMemoryEventBroker
