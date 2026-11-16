# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Shared fixtures for the RetroAchievements tests.

   FakeAPI stands in for the RetroAchievements web API as a transport for
   RetroAchievementsClient, serving canned responses shaped like the
   examples in the API documentation (https://api-docs.retroachievements.org/)
   without any network access.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.dat.retroachievements.api',
    'json',
    'pytest',
    'typing',
    'urllib.parse',
)

import json

from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlsplit

import pytest

from frit.dat.retroachievements.api import RetroAchievementsClient

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Final, Self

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


@pytest.fixture
def api_key() -> str:
    return API_KEY


@pytest.fixture
def fake_api() -> FakeAPI:
    return FakeAPI()


@pytest.fixture
def client(fake_api: FakeAPI) -> RetroAchievementsClient:
    return RetroAchievementsClient(API_KEY, transport=fake_api)
