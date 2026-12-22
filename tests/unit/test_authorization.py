import json
from unittest.mock import AsyncMock, Mock, patch

import pytest
from aiohttp import web
from aiohttp.test_utils import make_mocked_request
from aiohttp_security import AbstractAuthorizationPolicy, AbstractIdentityPolicy, setup
from yarl import URL

from platform_service_accounts_api.api import (
    SERVICE,
    ApiHandler,
    ServiceAccountsApiHandler,
)
from platform_service_accounts_api.config import Config
from platform_service_accounts_api.service import AccountCreateData, AccountsService
from platform_service_accounts_api.storage.in_memory import InMemoryStorage

from .test_service import MockAuthClient

DEFAULTS = {
    "default_cluster": "cluster-a",
    "default_org": "org-a",
    "default_project": "project-a",
}


@pytest.fixture
def auth_client() -> MockAuthClient:
    return MockAuthClient()


@pytest.fixture
def identity() -> Mock:
    return Mock(
        spec=AbstractIdentityPolicy, identify=AsyncMock(return_value="alice-token")
    )


@pytest.fixture
def policy() -> Mock:
    return Mock(
        spec=AbstractAuthorizationPolicy,
        authorized_userid=AsyncMock(return_value="alice"),
        get_user_name_from_identity=Mock(return_value="alice"),
    )


@pytest.fixture
def app(auth_client: MockAuthClient, identity: Mock, policy: Mock) -> web.Application:
    app = web.Application()
    app[SERVICE] = AccountsService(
        storage=InMemoryStorage(),
        auth_client=auth_client,
        api_base_url=URL("https://dev.neu.ro/api/v1"),
    )
    setup(app, identity, policy)
    return app


@pytest.fixture
def handler(app: web.Application) -> ServiceAccountsApiHandler:
    return ServiceAccountsApiHandler(app, Mock(spec=Config))


@pytest.mark.parametrize(
    ("method", "action"),
    [
        ("GET", "handle_secured_ping"),
        ("GET", "list"),
        ("GET", "get"),
        ("POST", "create"),
        ("DELETE", "delete"),
    ],
)
async def test_anonymous(
    app: web.Application,
    handler: ServiceAccountsApiHandler,
    identity: Mock,
    auth_client: MockAuthClient,
    method: str,
    action: str,
) -> None:
    account = await app[SERVICE].create(
        AccountCreateData(name="private", owner="alice", **DEFAULTS)
    )
    auth_client.created_users.clear()
    identity.identify.return_value = None
    request = make_mocked_request(
        method, f"/{account.id}", app=app, match_info={"id_or_name": account.id}
    )
    endpoint = (
        ApiHandler().handle_secured_ping
        if action == "handle_secured_ping"
        else getattr(handler, action)
    )
    with (
        patch.object(web.Request, "json", return_value=DEFAULTS),
        pytest.raises(web.HTTPUnauthorized),
    ):
        await endpoint(request)
    assert not auth_client.created_users
    assert not auth_client.deleted_users
    assert [item.id async for item in app[SERVICE].list("alice")] == [account.id]


@pytest.mark.parametrize("method", ["GET", "DELETE"])
async def test_other_owner_by_id(
    app: web.Application,
    handler: ServiceAccountsApiHandler,
    auth_client: MockAuthClient,
    method: str,
) -> None:
    account = await app[SERVICE].create(
        AccountCreateData(name="private", owner="bob", **DEFAULTS)
    )
    request = make_mocked_request(
        method, f"/{account.id}", app=app, match_info={"id_or_name": account.id}
    )
    with pytest.raises(web.HTTPNotFound):
        if method == "GET":
            await handler.get(request)
        else:
            await handler.delete(request)
    assert (await app[SERVICE].get(account.id)).owner == "bob"
    assert not auth_client.deleted_users


@pytest.mark.parametrize("method", ["GET", "DELETE"])
async def test_name_lookup_is_caller_scoped(
    app: web.Application,
    handler: ServiceAccountsApiHandler,
    auth_client: MockAuthClient,
    method: str,
) -> None:
    foreign = await app[SERVICE].create(
        AccountCreateData(name="shared", owner="bob", **DEFAULTS)
    )
    own = await app[SERVICE].create(
        AccountCreateData(name="shared", owner="alice", **DEFAULTS)
    )
    request = make_mocked_request(
        method, "/shared", app=app, match_info={"id_or_name": "shared"}
    )
    if method == "GET":
        response = await handler.get(request)
        assert response.status == 200
        assert json.loads(response.text or "")["id"] == own.id
    else:
        response = await handler.delete(request)
        assert response.status == 204
        assert auth_client.deleted_users == [own.role]
        assert [item.id async for item in app[SERVICE].list("alice")] == []
    assert (await app[SERVICE].get(foreign.id)).owner == "bob"


@pytest.mark.parametrize("method", ["GET", "DELETE"])
async def test_name_of_other_owner_only(
    app: web.Application,
    handler: ServiceAccountsApiHandler,
    auth_client: MockAuthClient,
    method: str,
) -> None:
    foreign = await app[SERVICE].create(
        AccountCreateData(name="shared", owner="bob", **DEFAULTS)
    )
    request = make_mocked_request(
        method, "/shared", app=app, match_info={"id_or_name": "shared"}
    )
    with pytest.raises(web.HTTPNotFound):
        if method == "GET":
            await handler.get(request)
        else:
            await handler.delete(request)
    assert (await app[SERVICE].get(foreign.id)).owner == "bob"
    assert not auth_client.deleted_users
