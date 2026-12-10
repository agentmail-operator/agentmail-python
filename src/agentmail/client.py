"""Region-aware clients layered over Fern's generated clients."""

import os
import typing

import httpx
from .base_client import AgentMail as FernAgentMail
from .base_client import AsyncAgentMail as FernAsyncAgentMail
from .core.logging import LogConfig, Logger
from .environment import AgentMailEnvironment

ApiKey = typing.Optional[typing.Union[str, typing.Callable[[], str]]]


def _key_environment(key: typing.Optional[str]) -> AgentMailEnvironment:
    return AgentMailEnvironment.EU_PROD if key is not None and key.startswith("am_eu_") else AgentMailEnvironment.PROD


class _ApiKeyEnvironment(AgentMailEnvironment):
    """Resolve key suppliers lazily, as the Node wrapper does."""

    def __init__(self, api_key: typing.Callable[[], str]):
        self._api_key = api_key
        self._http: typing.Optional[str] = None
        self._websockets: typing.Optional[str] = None

    @property
    def http(self) -> str:
        return self._http if self._http is not None else _key_environment(self._api_key()).http

    @http.setter
    def http(self, value: str) -> None:
        self._http = value

    @property
    def websockets(self) -> str:
        return self._websockets if self._websockets is not None else _key_environment(self._api_key()).websockets

    @websockets.setter
    def websockets(self, value: str) -> None:
        self._websockets = value


def _environment(
    api_key: ApiKey, environment: typing.Optional[AgentMailEnvironment], base_url: typing.Optional[str]
) -> AgentMailEnvironment:
    # Explicit destinations take precedence over key-based inference.
    if base_url is not None:
        return AgentMailEnvironment(
            http=base_url,
            websockets=(environment or AgentMailEnvironment.PROD).websockets,
        )
    if environment is not None:
        return environment
    return _ApiKeyEnvironment(api_key) if callable(api_key) else _key_environment(api_key)


class AgentMail(FernAgentMail):
    """Use EU HTTP and WebSocket hosts for EU keys unless a destination is supplied.

    A callable API key is resolved lazily for routing and authentication. ``base_url`` overrides only HTTP;
    use ``environment`` to configure both HTTP and WebSocket destinations.
    """

    def __init__(
        self,
        *,
        environment: typing.Optional[AgentMailEnvironment] = None,
        base_url: typing.Optional[str] = None,
        api_key: ApiKey = os.getenv("AGENTMAIL_API_KEY"),
        headers: typing.Optional[typing.Dict[str, str]] = None,
        timeout: typing.Optional[float] = None,
        follow_redirects: typing.Optional[bool] = True,
        httpx_client: typing.Optional[httpx.Client] = None,
        logging: typing.Optional[typing.Union[LogConfig, Logger]] = None,
    ):
        super().__init__(
            environment=_environment(api_key, environment, base_url),
            api_key=api_key,
            headers=headers,
            timeout=timeout,
            follow_redirects=follow_redirects,
            httpx_client=httpx_client,
            logging=logging,
        )


class AsyncAgentMail(FernAsyncAgentMail):
    """Async counterpart of :class:`AgentMail`, with the same region selection."""

    def __init__(
        self,
        *,
        environment: typing.Optional[AgentMailEnvironment] = None,
        base_url: typing.Optional[str] = None,
        api_key: ApiKey = os.getenv("AGENTMAIL_API_KEY"),
        headers: typing.Optional[typing.Dict[str, str]] = None,
        timeout: typing.Optional[float] = None,
        follow_redirects: typing.Optional[bool] = True,
        httpx_client: typing.Optional[httpx.AsyncClient] = None,
        logging: typing.Optional[typing.Union[LogConfig, Logger]] = None,
    ):
        super().__init__(
            environment=_environment(api_key, environment, base_url),
            api_key=api_key,
            headers=headers,
            timeout=timeout,
            follow_redirects=follow_redirects,
            httpx_client=httpx_client,
            logging=logging,
        )
