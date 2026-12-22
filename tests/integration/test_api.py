import base64
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import datetime

import aiohttp
import pytest
from aiohttp import ClientResponseError
from aiohttp.web import HTTPOk
from aiohttp.web_exceptions import (
    HTTPBadRequest,
    HTTPCreated,
    HTTPForbidden,
    HTTPNoContent,
    HTTPNotFound,
    HTTPUnauthorized,
)
from neuro_auth_client import AuthClient, User

from platform_service_accounts_api.api import create_app
from platform_service_accounts_api.config import Config

from .auth import _User
from .conftest import ApiAddress, create_local_app_server


@dataclass(frozen=True)
class ServiceAccountsApiEndpoints:
    address: ApiAddress

    @property
    def server_base_url(self) -> str:
        return f"http://{self.address.host}:{self.address.port}"

    @property
    def api_v1_endpoint(self) -> str:
        return f"{self.server_base_url}/api/v1"

    @property
    def ping_url(self) -> str:
        return f"{self.api_v1_endpoint}/ping"

    @property
    def secured_ping_url(self) -> str:
        return f"{self.api_v1_endpoint}/secured-ping"

    @property
    def openapi_json_url(self) -> str:
        return f"{self.server_base_url}/api/docs/v1/service_accounts/ui/swagger.json"

    @property
    def accounts_url(self) -> str:
        return f"{self.server_base_url}/api/v1/service_accounts"

    def account_url(self, id: str) -> str:
        return f"{self.accounts_url}/{id}"


@pytest.fixture
async def service_accounts_api(
    config: Config,
) -> AsyncIterator[ServiceAccountsApiEndpoints]:
    app = await create_app(config)
    async with create_local_app_server(app, port=8080) as address:
        yield ServiceAccountsApiEndpoints(address=address)


class TestApi:
    async def test_doc_available_when_enabled(
        self, config: Config, client: aiohttp.ClientSession
    ) -> None:
        config = replace(config, enable_docs=True)
        app = await create_app(config)
        async with create_local_app_server(app, port=8080) as address:
            endpoints = ServiceAccountsApiEndpoints(address=address)
            async with client.get(endpoints.openapi_json_url) as resp:
                assert resp.status == HTTPOk.status_code
                assert await resp.json()

    async def test_no_docs_when_disabled(
        self, config: Config, client: aiohttp.ClientSession
    ) -> None:
        config = replace(config, enable_docs=False)
        app = await create_app(config)
        async with create_local_app_server(app, port=8080) as address:
            endpoints = ServiceAccountsApiEndpoints(address=address)
            async with client.get(endpoints.openapi_json_url) as resp:
                assert resp.status == HTTPNotFound.status_code

    async def test_ping(
        self,
        service_accounts_api: ServiceAccountsApiEndpoints,
        client: aiohttp.ClientSession,
    ) -> None:
        async with client.get(service_accounts_api.ping_url) as resp:
            assert resp.status == HTTPOk.status_code
            text = await resp.text()
            assert text == "Pong"

    async def test_secured_ping(
        self,
        service_accounts_api: ServiceAccountsApiEndpoints,
        client: aiohttp.ClientSession,
        admin_token: str,
    ) -> None:
        headers = {"Authorization": f"Bearer {admin_token}"}
        async with client.get(
            service_accounts_api.secured_ping_url, headers=headers
        ) as resp:
            assert resp.status == HTTPOk.status_code
            text = await resp.text()
            assert text == "Secured Pong"

    async def test_secured_ping_no_token_provided_unauthorized(
        self,
        service_accounts_api: ServiceAccountsApiEndpoints,
        client: aiohttp.ClientSession,
    ) -> None:
        url = service_accounts_api.secured_ping_url
        async with client.get(url) as resp:
            assert resp.status == HTTPUnauthorized.status_code

    async def test_secured_ping_non_existing_token_unauthorized(
        self,
        service_accounts_api: ServiceAccountsApiEndpoints,
        client: aiohttp.ClientSession,
        token_factory: Callable[[str], str],
    ) -> None:
        url = service_accounts_api.secured_ping_url
        token = token_factory("non-existing-user")
        headers = {"Authorization": f"Bearer {token}"}
        async with client.get(url, headers=headers) as resp:
            assert resp.status == HTTPUnauthorized.status_code

    async def test_ping_unknown_origin(
        self,
        service_accounts_api: ServiceAccountsApiEndpoints,
        client: aiohttp.ClientSession,
    ) -> None:
        async with client.get(
            service_accounts_api.ping_url, headers={"Origin": "http://unknown"}
        ) as response:
            assert response.status == HTTPOk.status_code, await response.text()
            assert "Access-Control-Allow-Origin" not in response.headers

    async def test_ping_allowed_origin(
        self,
        service_accounts_api: ServiceAccountsApiEndpoints,
        client: aiohttp.ClientSession,
    ) -> None:
        async with client.get(
            service_accounts_api.ping_url, headers={"Origin": "https://neu.ro"}
        ) as resp:
            assert resp.status == HTTPOk.status_code, await resp.text()
            assert resp.headers["Access-Control-Allow-Origin"] == "https://neu.ro"
            assert resp.headers["Access-Control-Allow-Credentials"] == "true"

    async def test_ping_options_no_headers(
        self,
        service_accounts_api: ServiceAccountsApiEndpoints,
        client: aiohttp.ClientSession,
    ) -> None:
        async with client.options(service_accounts_api.ping_url) as resp:
            assert resp.status == HTTPForbidden.status_code, await resp.text()
            assert await resp.text() == (
                "CORS preflight request failed: "
                "origin header is not specified in the request"
            )

    async def test_ping_options_unknown_origin(
        self,
        service_accounts_api: ServiceAccountsApiEndpoints,
        client: aiohttp.ClientSession,
    ) -> None:
        async with client.options(
            service_accounts_api.ping_url,
            headers={
                "Origin": "http://unknown",
                "Access-Control-Request-Method": "GET",
            },
        ) as resp:
            assert resp.status == HTTPForbidden.status_code, await resp.text()
            assert await resp.text() == (
                "CORS preflight request failed: origin 'http://unknown' is not allowed"
            )

    async def test_ping_options(
        self,
        service_accounts_api: ServiceAccountsApiEndpoints,
        client: aiohttp.ClientSession,
    ) -> None:
        async with client.options(
            service_accounts_api.ping_url,
            headers={
                "Origin": "https://neu.ro",
                "Access-Control-Request-Method": "GET",
            },
        ) as resp:
            assert resp.status == HTTPOk.status_code, await resp.text()
            assert resp.headers["Access-Control-Allow-Origin"] == "https://neu.ro"
            assert resp.headers["Access-Control-Allow-Credentials"] == "true"
            assert resp.headers["Access-Control-Allow-Methods"] == "GET"

    async def make_subrole(self, user: _User, auth_client: AuthClient) -> str:
        role_name = f"{user.name}/roles/test"
        role = User(name=role_name)
        await auth_client.add_user(role)
        return role_name

    @pytest.mark.parametrize(
        "sa_name",
        [
            "test-name",
            "test--name",
            "test.name",
        ],
    )
    async def test_account_create(
        self,
        service_accounts_api: ServiceAccountsApiEndpoints,
        regular_user: _User,
        client: aiohttp.ClientSession,
        auth_client: AuthClient,
        sa_name: str,
    ) -> None:
        role_name = f"{regular_user.name}/service-accounts/{sa_name}"

        async with client.post(
            url=service_accounts_api.accounts_url,
            json={
                "name": sa_name,
                "default_cluster": "default",
                "default_project": "some-project",
            },
            headers=regular_user.headers,
        ) as resp:
            assert resp.status == HTTPCreated.status_code, await resp.text()
            payload = await resp.json()
            assert payload["name"] == sa_name
            assert payload["owner"] == regular_user.name
            assert payload["default_cluster"] == "default"
            assert payload["role"] == role_name
            assert datetime.fromisoformat(payload["created_at"])
            assert not payload["role_deleted"]
            assert "id" in payload
            token = payload["token"]

        token_data = json.loads(base64.b64decode(token.encode()).decode())
        assert token_data["cluster"] == "default"
        assert token_data["url"] == "https://dev.neu.ro/api/v1"
        assert token_data["project_name"] == "some-project"

        auth_token = token_data["token"]

        fetched_role = await auth_client.get_user(role_name, token=auth_token)
        assert fetched_role.name == role_name

    async def test_account_create_no_name(
        self,
        service_accounts_api: ServiceAccountsApiEndpoints,
        regular_user: _User,
        client: aiohttp.ClientSession,
        auth_client: AuthClient,
    ) -> None:
        async with client.post(
            url=service_accounts_api.accounts_url,
            json={"default_cluster": "default", "default_project": "some-project"},
            headers=regular_user.headers,
        ) as resp:
            assert resp.status == HTTPCreated.status_code, await resp.text()
            payload = await resp.json()
            role_name = payload["role"]
            token = payload["token"]

        token_data = json.loads(base64.b64decode(token.encode()).decode())
        assert token_data["cluster"] == "default"
        assert token_data["url"] == "https://dev.neu.ro/api/v1"
        assert token_data["project_name"] == "some-project"

        auth_token = token_data["token"]

        fetched_role = await auth_client.get_user(role_name, token=auth_token)
        assert fetched_role.name == role_name

    @pytest.mark.parametrize(
        "sa_name",
        [
            "test_name",
            "test/name",
            "test..name",
            "test-.name",
            "test.-name",
            "-test",
            "test-",
            ".test",
            "test.",
            "",
        ],
    )
    async def test_account_create_invalid_name(
        self,
        service_accounts_api: ServiceAccountsApiEndpoints,
        regular_user: _User,
        client: aiohttp.ClientSession,
        auth_client: AuthClient,
        sa_name: str,
    ) -> None:
        async with client.post(
            url=service_accounts_api.accounts_url,
            json={
                "name": sa_name,
                "default_cluster": "default",
                "default_project": "some-project",
            },
            headers=regular_user.headers,
        ) as resp:
            assert resp.status == HTTPBadRequest.status_code, await resp.text()
            payload = await resp.json()
            assert "Invalid service account name" in payload["error"]

    async def test_account_create_no_cluster(
        self,
        service_accounts_api: ServiceAccountsApiEndpoints,
        regular_user: _User,
        client: aiohttp.ClientSession,
        auth_client: AuthClient,
    ) -> None:
        async with client.post(
            url=service_accounts_api.accounts_url,
            json={},
            headers=regular_user.headers,
        ) as resp:
            assert resp.status == HTTPBadRequest.status_code, await resp.text()
            payload = await resp.json()
            assert "Missing data for required field" in payload["error"]

    async def test_account_create_default_org(
        self,
        service_accounts_api: ServiceAccountsApiEndpoints,
        regular_user: _User,
        client: aiohttp.ClientSession,
        auth_client: AuthClient,
    ) -> None:
        role_name = f"{regular_user.name}/service-accounts/sa-name"
        async with client.post(
            url=service_accounts_api.accounts_url,
            json={
                "name": "sa-name",
                "default_cluster": "default",
                "default_project": "some-project",
                "default_org": "some-org",
            },
            headers=regular_user.headers,
        ) as resp:
            assert resp.status == HTTPCreated.status_code, await resp.text()
            payload = await resp.json()
            assert payload["name"] == "sa-name"
            assert payload["owner"] == regular_user.name
            assert payload["default_cluster"] == "default"
            assert payload["default_project"] == "some-project"
            assert payload["default_org"] == "some-org"
            assert datetime.fromisoformat(payload["created_at"])
            assert not payload["role_deleted"]
            assert "id" in payload
            token = payload["token"]

        token_data = json.loads(base64.b64decode(token.encode()).decode())
        assert token_data["cluster"] == "default"
        assert token_data["url"] == "https://dev.neu.ro/api/v1"
        assert token_data["org_name"] == "some-org"
        assert token_data["cluster"] == "default"
        assert token_data["project_name"] == "some-project"

        auth_token = token_data["token"]

        fetched_role = await auth_client.get_user(role_name, token=auth_token)
        assert fetched_role.name == role_name

    async def test_account_get(
        self,
        service_accounts_api: ServiceAccountsApiEndpoints,
        regular_user: _User,
        client: aiohttp.ClientSession,
        auth_client: AuthClient,
    ) -> None:
        sa_name = "test"
        role_name = f"{regular_user.name}/service-accounts/{sa_name}"

        async with client.post(
            url=service_accounts_api.accounts_url,
            json={
                "name": sa_name,
                "default_cluster": "default",
                "default_project": "some-project",
            },
            headers=regular_user.headers,
        ) as resp:
            assert resp.status == HTTPCreated.status_code, await resp.text()
            payload = await resp.json()
            account_id = payload["id"]

        async with client.get(
            url=service_accounts_api.account_url(account_id),
            headers=regular_user.headers,
        ) as resp:
            assert resp.status == HTTPOk.status_code, await resp.text()
            payload = await resp.json()
            assert "token" not in payload
            assert payload["id"] == account_id
            assert payload["name"] == sa_name
            assert payload["owner"] == regular_user.name
            assert payload["default_cluster"] == "default"
            assert payload["default_project"] == "some-project"
            assert payload["role"] == role_name
            assert datetime.fromisoformat(payload["created_at"])
            assert not payload["role_deleted"]

    async def test_account_get_by_name(
        self,
        service_accounts_api: ServiceAccountsApiEndpoints,
        regular_user: _User,
        client: aiohttp.ClientSession,
        auth_client: AuthClient,
    ) -> None:
        sa_name = "test"
        role_name = f"{regular_user.name}/service-accounts/{sa_name}"

        async with client.post(
            url=service_accounts_api.accounts_url,
            json={
                "name": sa_name,
                "default_cluster": "default",
                "default_project": "some-project",
            },
            headers=regular_user.headers,
        ) as resp:
            assert resp.status == HTTPCreated.status_code, await resp.text()
            payload = await resp.json()
            account_id = payload["id"]

        async with client.get(
            url=service_accounts_api.account_url("test"),
            headers=regular_user.headers,
        ) as resp:
            assert resp.status == HTTPOk.status_code, await resp.text()
            payload = await resp.json()
            assert "token" not in payload
            assert payload["id"] == account_id
            assert payload["name"] == sa_name
            assert payload["owner"] == regular_user.name
            assert payload["default_cluster"] == "default"
            assert payload["default_project"] == "some-project"
            assert payload["role"] == role_name
            assert datetime.fromisoformat(payload["created_at"])
            assert not payload["role_deleted"]

    async def test_accounts_list_none(
        self,
        service_accounts_api: ServiceAccountsApiEndpoints,
        regular_user: _User,
        client: aiohttp.ClientSession,
    ) -> None:
        async with client.get(
            url=service_accounts_api.accounts_url,
            headers=regular_user.headers,
        ) as resp:
            assert resp.status == HTTPOk.status_code, await resp.text()
            payloads = await resp.json()
            assert len(payloads) == 0

    async def test_accounts_list_one(
        self,
        service_accounts_api: ServiceAccountsApiEndpoints,
        regular_user: _User,
        client: aiohttp.ClientSession,
        auth_client: AuthClient,
    ) -> None:
        sa_name = "test"
        role_name = f"{regular_user.name}/service-accounts/{sa_name}"

        async with client.post(
            url=service_accounts_api.accounts_url,
            json={
                "name": sa_name,
                "default_cluster": "default",
                "default_project": "some-project",
            },
            headers=regular_user.headers,
        ) as resp:
            assert resp.status == HTTPCreated.status_code, await resp.text()
            payload = await resp.json()
            account_id = payload["id"]

        async with client.get(
            url=service_accounts_api.accounts_url,
            headers=regular_user.headers,
        ) as resp:
            assert resp.status == HTTPOk.status_code, await resp.text()
            payloads = await resp.json()
            assert len(payloads) == 1
            payload = payloads[0]
            assert "token" not in payload
            assert payload["id"] == account_id
            assert payload["name"] == sa_name
            assert payload["owner"] == regular_user.name
            assert payload["default_cluster"] == "default"
            assert payload["default_project"] == "some-project"
            assert payload["role"] == role_name
            assert datetime.fromisoformat(payload["created_at"])
            assert not payload["role_deleted"]

    async def test_accounts_list_many(
        self,
        service_accounts_api: ServiceAccountsApiEndpoints,
        regular_user: _User,
        client: aiohttp.ClientSession,
        auth_client: AuthClient,
    ) -> None:
        async with client.post(
            url=service_accounts_api.accounts_url,
            json={
                "name": "test1",
                "default_cluster": "default",
                "default_project": "some-project",
            },
            headers=regular_user.headers,
        ) as resp:
            assert resp.status == HTTPCreated.status_code, await resp.text()
            payload = await resp.json()
            account_id1 = payload["id"]

        async with client.post(
            url=service_accounts_api.accounts_url,
            json={
                "name": "test2",
                "default_cluster": "default",
                "default_project": "some-project",
            },
            headers=regular_user.headers,
        ) as resp:
            assert resp.status == HTTPCreated.status_code, await resp.text()
            payload = await resp.json()
            account_id2 = payload["id"]

        async with client.get(
            url=service_accounts_api.accounts_url,
            headers=regular_user.headers,
        ) as resp:
            assert resp.status == HTTPOk.status_code, await resp.text()
            payload = await resp.json()
            assert {item["id"] for item in payload} == {account_id1, account_id2}

    async def test_account_delete(
        self,
        service_accounts_api: ServiceAccountsApiEndpoints,
        regular_user: _User,
        client: aiohttp.ClientSession,
        auth_client: AuthClient,
    ) -> None:
        sa_name = "test"
        role_name = f"{regular_user.name}/service-accounts/{sa_name}"

        async with client.post(
            url=service_accounts_api.accounts_url,
            json={
                "name": sa_name,
                "default_cluster": "default",
                "default_project": "some-project",
            },
            headers=regular_user.headers,
        ) as resp:
            assert resp.status == HTTPCreated.status_code, await resp.text()
            payload = await resp.json()
            account_id = payload["id"]
            token = payload["token"]

        async with client.delete(
            url=service_accounts_api.account_url(account_id),
            headers=regular_user.headers,
        ) as resp:
            assert resp.status == HTTPNoContent.status_code, await resp.text()

        token_data = json.loads(base64.b64decode(token.encode()).decode())
        auth_token = token_data["token"]

        with pytest.raises(ClientResponseError):
            await auth_client.get_user(role_name, token=auth_token)

    async def test_account_delete_role_deleted(
        self,
        service_accounts_api: ServiceAccountsApiEndpoints,
        regular_user: _User,
        client: aiohttp.ClientSession,
        auth_client: AuthClient,
    ) -> None:
        sa_name = "test"
        role_name = f"{regular_user.name}/service-accounts/{sa_name}"

        async with client.post(
            url=service_accounts_api.accounts_url,
            json={
                "name": sa_name,
                "default_cluster": "default",
                "default_project": "some-project",
            },
            headers=regular_user.headers,
        ) as resp:
            assert resp.status == HTTPCreated.status_code, await resp.text()
            payload = await resp.json()
            account_id = payload["id"]

        # Drop role
        path = auth_client._get_user_path(role_name)
        async with auth_client._request(method="DELETE", path=path):
            pass

        async with client.delete(
            url=service_accounts_api.account_url(account_id),
            headers=regular_user.headers,
        ) as resp:
            assert resp.status == HTTPNoContent.status_code, await resp.text()

    async def test_account_delete_role_recreated(
        self,
        service_accounts_api: ServiceAccountsApiEndpoints,
        regular_user: _User,
        client: aiohttp.ClientSession,
        auth_client: AuthClient,
    ) -> None:
        sa_name = "test"
        role_name = f"{regular_user.name}/service-accounts/{sa_name}"

        async with client.post(
            url=service_accounts_api.accounts_url,
            json={
                "name": sa_name,
                "default_cluster": "default",
                "default_project": "some-project",
            },
            headers=regular_user.headers,
        ) as resp:
            assert resp.status == HTTPCreated.status_code, await resp.text()
            payload = await resp.json()
            account_id = payload["id"]

        # Drop role
        path = auth_client._get_user_path(role_name)
        async with auth_client._request(method="DELETE", path=path):
            pass

        await auth_client.add_user(User(role_name))

        async with client.delete(
            url=service_accounts_api.account_url(account_id),
            headers=regular_user.headers,
        ) as resp:
            assert resp.status == HTTPNoContent.status_code, await resp.text()


class TestAuthorization:
    defaults = {
        "default_cluster": "cluster-a",
        "default_org": "org-a",
        "default_project": "project-a",
    }

    @pytest.fixture
    async def other_user(
        self, regular_user_factory: Callable[[], Awaitable[_User]]
    ) -> _User:
        return await regular_user_factory()

    @pytest.fixture
    def create_account(
        self,
        client: aiohttp.ClientSession,
        service_accounts_api: ServiceAccountsApiEndpoints,
    ) -> Callable[..., Awaitable[str]]:
        async def create(user: _User, name: str) -> str:
            async with client.post(
                service_accounts_api.accounts_url,
                headers=user.headers,
                json=self.defaults | {"name": name},
            ) as resp:
                assert resp.status == HTTPCreated.status_code, await resp.text()
                payload = await resp.json()
                assert payload["owner"] == user.name
                return payload["id"]

        return create

    @pytest.mark.parametrize("path", ["/ping", "/api/v1/ping"])
    async def test_public_ping(
        self,
        client: aiohttp.ClientSession,
        service_accounts_api: ServiceAccountsApiEndpoints,
        path: str,
    ) -> None:
        async with client.get(service_accounts_api.server_base_url + path) as resp:
            assert resp.status == HTTPOk.status_code
            assert await resp.text() == "Pong"

    @pytest.mark.parametrize(
        ("method", "path"),
        [
            ("GET", "/secured-ping"),
            ("HEAD", "/secured-ping"),
            ("GET", "/service_accounts"),
            ("HEAD", "/service_accounts"),
            ("POST", "/service_accounts"),
            ("GET", "/service_accounts/{id}"),
            ("HEAD", "/service_accounts/{id}"),
            ("DELETE", "/service_accounts/{id}"),
        ],
    )
    async def test_requires_credentials(
        self,
        client: aiohttp.ClientSession,
        service_accounts_api: ServiceAccountsApiEndpoints,
        regular_user: _User,
        create_account: Callable[..., Awaitable[str]],
        method: str,
        path: str,
    ) -> None:
        account = await create_account(regular_user, "private")
        async with client.request(
            method,
            service_accounts_api.api_v1_endpoint + path.format(id=account),
            json=self.defaults if method == "POST" else None,
        ) as resp:
            assert resp.status == HTTPUnauthorized.status_code
        async with client.get(
            service_accounts_api.account_url(account), headers=regular_user.headers
        ) as resp:
            assert resp.status == HTTPOk.status_code

    @pytest.mark.parametrize("method", ["GET", "HEAD", "DELETE"])
    async def test_foreign_account_by_id(
        self,
        client: aiohttp.ClientSession,
        service_accounts_api: ServiceAccountsApiEndpoints,
        regular_user: _User,
        other_user: _User,
        create_account: Callable[..., Awaitable[str]],
        method: str,
    ) -> None:
        local = await create_account(regular_user, "local")
        foreign = await create_account(other_user, "private")
        async with client.request(
            method,
            service_accounts_api.account_url(foreign),
            headers=regular_user.headers,
            params={"owner": other_user.name, "id": local},
        ) as resp:
            assert resp.status == HTTPNotFound.status_code
        async with client.get(
            service_accounts_api.account_url(foreign), headers=other_user.headers
        ) as resp:
            assert resp.status == HTTPOk.status_code
            assert (await resp.json())["id"] == foreign

    @pytest.mark.parametrize("method", ["GET", "DELETE"])
    async def test_query_does_not_select_account(
        self,
        client: aiohttp.ClientSession,
        service_accounts_api: ServiceAccountsApiEndpoints,
        regular_user: _User,
        other_user: _User,
        create_account: Callable[..., Awaitable[str]],
        method: str,
    ) -> None:
        foreign = await create_account(other_user, "private")
        local = await create_account(regular_user, "local")
        async with client.request(
            method,
            service_accounts_api.account_url(local),
            headers=regular_user.headers,
            params={"id": foreign, "owner": other_user.name},
        ) as resp:
            if method == "GET":
                assert resp.status == HTTPOk.status_code
                assert (await resp.json())["id"] == local
            else:
                assert resp.status == HTTPNoContent.status_code
        async with client.get(
            service_accounts_api.account_url(foreign), headers=other_user.headers
        ) as resp:
            assert resp.status == HTTPOk.status_code
        if method == "DELETE":
            async with client.get(
                service_accounts_api.account_url(local), headers=regular_user.headers
            ) as resp:
                assert resp.status == HTTPNotFound.status_code

    @pytest.mark.parametrize("method", ["GET", "DELETE"])
    async def test_name_lookup_is_caller_scoped(
        self,
        client: aiohttp.ClientSession,
        service_accounts_api: ServiceAccountsApiEndpoints,
        regular_user: _User,
        other_user: _User,
        create_account: Callable[..., Awaitable[str]],
        method: str,
    ) -> None:
        foreign = await create_account(other_user, "shared")
        local = await create_account(regular_user, "shared")
        async with client.request(
            method,
            service_accounts_api.account_url("shared"),
            headers=regular_user.headers,
        ) as resp:
            if method == "GET":
                assert resp.status == HTTPOk.status_code
                assert (await resp.json())["id"] == local
            else:
                assert resp.status == HTTPNoContent.status_code
        async with client.get(
            service_accounts_api.account_url(foreign), headers=other_user.headers
        ) as resp:
            assert resp.status == HTTPOk.status_code
            assert (await resp.json())["id"] == foreign
        if method == "DELETE":
            async with client.get(
                service_accounts_api.account_url(local), headers=regular_user.headers
            ) as resp:
                assert resp.status == HTTPNotFound.status_code

    @pytest.mark.parametrize("accept", ["application/json", "application/x-ndjson"])
    async def test_list_owner_only(
        self,
        client: aiohttp.ClientSession,
        service_accounts_api: ServiceAccountsApiEndpoints,
        regular_user: _User,
        other_user: _User,
        create_account: Callable[..., Awaitable[str]],
        accept: str,
    ) -> None:
        await create_account(other_user, "shared")
        local = await create_account(regular_user, "shared")
        async with client.get(
            service_accounts_api.accounts_url,
            headers=regular_user.headers | {"Accept": accept},
            params={"owner": other_user.name},
        ) as resp:
            assert resp.status == HTTPOk.status_code
            assert resp.content_type == accept
            if accept == "application/x-ndjson":
                rows = [json.loads(line) async for line in resp.content]
            else:
                rows = await resp.json()
            assert [row["id"] for row in rows] == [local]
            assert rows[0]["owner"] == regular_user.name
            assert "token" not in rows[0]

    @pytest.mark.parametrize("field", ["owner", "role", "id"])
    async def test_create_rejects_identity_fields(
        self,
        client: aiohttp.ClientSession,
        service_accounts_api: ServiceAccountsApiEndpoints,
        regular_user: _User,
        other_user: _User,
        field: str,
    ) -> None:
        async with client.post(
            service_accounts_api.accounts_url,
            headers=regular_user.headers,
            json=self.defaults | {field: other_user.name},
        ) as resp:
            assert resp.status == HTTPBadRequest.status_code

    @pytest.mark.parametrize(
        "name",
        [
            ".",
            "..",
            "../private",
            "a//private",
            "/private",
            "a%2Fprivate",
            "a%5Cprivate",
            "",
        ],
    )
    async def test_create_rejects_paths(
        self,
        client: aiohttp.ClientSession,
        service_accounts_api: ServiceAccountsApiEndpoints,
        regular_user: _User,
        name: str,
    ) -> None:
        async with client.post(
            service_accounts_api.accounts_url,
            headers=regular_user.headers,
            json=self.defaults | {"name": name},
        ) as resp:
            assert resp.status == HTTPBadRequest.status_code
            assert "Invalid service account name" in (await resp.json())["error"]

    async def test_create_ignores_query_identity(
        self,
        client: aiohttp.ClientSession,
        service_accounts_api: ServiceAccountsApiEndpoints,
        regular_user: _User,
        other_user: _User,
        create_account: Callable[..., Awaitable[str]],
    ) -> None:
        foreign = await create_account(other_user, "private")
        async with client.post(
            service_accounts_api.accounts_url,
            headers=regular_user.headers,
            params={"owner": other_user.name, "id": foreign},
            json=self.defaults | {"name": "local"},
        ) as resp:
            assert resp.status == HTTPCreated.status_code
            account = await resp.json()
            assert account["id"] != foreign
            assert account["owner"] == regular_user.name
            assert account["role"] == f"{regular_user.name}/service-accounts/local"
