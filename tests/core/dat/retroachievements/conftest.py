# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared fixtures for the RetroAchievements tests.

   FakeAPI stands in for the RetroAchievements web API as a transport for
   RetroAchievementsClient, serving canned responses shaped like the
   examples in the API documentation (https://api-docs.retroachievements.org/)
   without any network access. PipelinedAPI is a FakeAPI that can also
   pipeline requests.'''

from contextlib import contextmanager
from typing import TYPE_CHECKING
lazy import json

lazy from urllib.parse import parse_qs, urlsplit

import pytest

lazy from frit.core.dat.retroachievements.api import RetroAchievementsClient

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping
    from typing import Final, Self

    from frit.core.dat.retroachievements.api import Pipeline

API_KEY: Final = 'test-api-key'


class FakeAPI:
    '''A fake transport serving `responses`, keyed by endpoint and the `i` parameter, if any.

       Requests are recorded in `requests` as pairs of the endpoint and the
       query parameters other than the API key, and the headers of the last
       request are kept in `headers`.'''
    __slots__ = ('headers', 'requests', 'responses')

    def __init__(self: Self) -> None:
        self.responses: dict[tuple[str, str | None], object] = {}
        self.requests: list[tuple[str, dict[str, str]]] = []
        self.headers: Mapping[str, str] = {}

    def __call__(self: Self, path: str, headers: Mapping[str, str]) -> bytes:
        url = urlsplit(path)
        endpoint = url.path.removeprefix('/API/')
        params = {k: v[0] for k, v in parse_qs(url.query).items()}

        assert url.path.startswith('/API/')
        assert params.pop('y') == API_KEY

        self.requests.append((endpoint, params))
        self.headers = headers
        response = self.responses[(endpoint, params.get('i'))]

        return response if isinstance(response, bytes) else json.dumps(response).encode('utf-8')


class PipelinedAPI(FakeAPI):
    '''A FakeAPI that can pipeline requests.

       A request is recorded and answered when it is started, but any error
       is only raised when its response is waited for, by `fail` if it
       returns an exception for the path. `outstanding` is the number of
       requests started and not yet waited for, and `peak` the largest
       number there has been. `pipelines` counts the pipelines opened, and
       `open` is True while one is open.'''
    __slots__ = ('fail', 'open', 'outstanding', 'peak', 'pipelines')

    def __init__(self: Self) -> None:
        super().__init__()
        self.fail: Callable[[str], BaseException | None] = lambda path: None
        self.open = False
        self.outstanding = 0
        self.peak = 0
        self.pipelines = 0

    @contextmanager
    def pipeline(self: Self) -> Iterator[Pipeline]:
        assert not self.open
        self.open = True
        self.pipelines += 1
        try:
            yield self.__start
        finally:
            self.open = False

    def __start(self: Self, path: str, headers: Mapping[str, str]) -> Callable[[], bytes]:
        assert self.open
        body = self(path, headers)
        error = self.fail(path)
        self.outstanding += 1
        self.peak = max(self.peak, self.outstanding)
        waited = False

        def result() -> bytes:
            nonlocal waited
            assert self.open and not waited
            waited = True
            self.outstanding -= 1
            if error is not None:
                raise error
            return body

        return result


@pytest.fixture
def api_key() -> str:
    return API_KEY


@pytest.fixture
def fake_api() -> FakeAPI:
    return FakeAPI()


@pytest.fixture
def pipelined_api() -> PipelinedAPI:
    return PipelinedAPI()


@pytest.fixture
def client(fake_api: FakeAPI) -> RetroAchievementsClient:
    return RetroAchievementsClient(API_KEY, transport=fake_api)
