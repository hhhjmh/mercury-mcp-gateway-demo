"""M4-03 isolated adapter fixtures, no Nacos process. NOT_RUN until M7."""

import asyncio
import copy
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from order_server import create_server

from mercury_mcp import registry


def test_create_race_and_read_only_reuse(monkeypatch, tmp_path):
    monkeypatch.setattr(registry.Path, "home", lambda: tmp_path)

    async def run():
        server = create_server()
        cfg = server.config
        tools = await server.list_tools()
        record = dict(
            name=cfg.name,
            namespaceId=cfg.namespace,
            versionDetail={"version": cfg.version},
            protocol="mcp-streamable",
            frontProtocol="mcp-streamable",
            remoteServerConfig={
                "exportPath": cfg.endpoint,
                "serviceRef": {
                    "namespaceId": cfg.namespace,
                    "groupName": cfg.group,
                    "serviceName": cfg.service,
                },
            },
            toolSpec=registry.specification(tools),
        )
        entry = record["toolSpec"]["toolsMeta"]["queryOrder"]
        entry.update(enabled=False)
        entry["invokeContext"]["stamp"] = "v1"
        original = copy.deepcopy(record)
        requests = []

        def handle(req):
            requests.append(req.method)
            if len(requests) == 1:
                return httpx.Response(404)
            if req.method == "POST":
                return httpx.Response(409)
            assert req.method == "GET"
            return httpx.Response(200, json={"code": 0, "data": record})

        # Both readers observe absence before either can create a definition.
        race = []
        barrier = asyncio.Event()

        async def simultaneous(req):
            race.append(req.method)
            if len(race) <= 2:
                if len(race) == 2:
                    barrier.set()
                await barrier.wait()
                return httpx.Response(404)
            if req.method == "POST":
                await asyncio.sleep(0.02)
                return httpx.Response(200, json={"code": 0})
            if "POST" not in race:
                return httpx.Response(404)
            return httpx.Response(200, json={"code": 0, "data": original})

        async with httpx.AsyncClient(transport=httpx.MockTransport(simultaneous)) as client:
            await asyncio.wait_for(
                asyncio.gather(
                    registry.publish(client, cfg, tools, coordinate=True),
                    registry.publish(client, cfg, tools, coordinate=True),
                ),
                5,
            )
        assert race == ["GET", "GET", "GET", "POST", "GET", "GET"]

        delayed = []

        def handle_delay(req):
            delayed.append(req.method)
            if req.method == "POST":
                return httpx.Response(200, json={"code": 0})
            if len(delayed) <= missing_through:
                return httpx.Response(404)
            if missing_through == 4 and len(delayed) == 5:
                return httpx.Response(400, json={"message": 'argument "content" is null'})
            return httpx.Response(200, json={"code": 0, "data": original})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle_delay)) as client:
            missing_through = 3
            await registry.publish(client, cfg, tools)
            assert delayed == ["GET", "POST", "GET", "GET"]
            delayed.clear()
            missing_through = 4
            await registry.publish(client, cfg, tools)
            assert delayed == ["GET", "POST", "GET", "GET", "GET", "GET"]

        for initial, write, failure, reads in [
            (400, None, None, 0),
            (404, 409, 400, 1),
            (404, 200, 403, 1),
            (404, 200, 400, 6),
        ]:
            seen = []

            def broken(req):
                seen.append(req.method)
                status = initial if len(seen) == 1 else write if req.method == "POST" else failure
                return httpx.Response(status)

            async with httpx.AsyncClient(transport=httpx.MockTransport(broken)) as client:
                with pytest.raises(httpx.HTTPStatusError) as caught:
                    await registry.publish(client, cfg, tools)
                assert caught.value.response.status_code == (failure or initial)
                assert seen == ["GET"] + (["POST"] if write else []) + ["GET"] * reads

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            await registry.publish(client, cfg, tools)
            assert requests == ["GET", "POST", "GET"]
            await registry.publish(client, cfg, list(reversed(tools)))
            assert requests[-1] == "GET" and record == original
            for key in ("input", "output", "reference", "version", "duplicate"):
                record = copy.deepcopy(original)
                if key == "input":
                    record["toolSpec"]["tools"][0]["inputSchema"]["required"] = []
                elif key == "output":
                    record["toolSpec"]["toolsMeta"]["queryOrder"]["invokeContext"][registry.OUTPUT] = (
                        json.dumps({})
                    )
                elif key == "version":
                    record["versionDetail"]["version"] = "2.0.0"
                elif key == "reference":
                    record["remoteServerConfig"]["serviceRef"]["namespaceId"] = "foreign"
                else:
                    record["toolSpec"]["tools"].append(record["toolSpec"]["tools"][0])
                with pytest.raises(ValueError):
                    await registry.publish(client, cfg, tools)
            assert requests.count("POST") == 1 and set(requests) == {"GET", "POST"}

    asyncio.run(run())


@pytest.mark.parametrize("failure", ["publish", "start", "register", "deregister", None])
def test_cleanup_and_idempotency(monkeypatch, failure):
    async def run():
        app = create_server()
        tools = await app.list_tools()
        reg = registry.Registration(app.config)
        publish = AsyncMock()
        proxy = SimpleNamespace(
            start=AsyncMock(),
            close_client=AsyncMock(),
            rpc_client=object(),
            redo_service=SimpleNamespace(
                on_disconnect=AsyncMock(), start_redo_task=AsyncMock(), close_client=AsyncMock()
            ),
        )
        naming = SimpleNamespace(
            grpc_client_proxy=proxy,
            service_info_updater=Mock(),
            register_instance=AsyncMock(return_value=True),
            deregister_instance=AsyncMock(return_value=True),
        )
        factory = Mock(return_value=naming)
        monkeypatch.setattr(registry, "publish", publish)
        monkeypatch.setattr(registry, "_naming", factory)
        monkeypatch.setattr(registry, "_start_naming", lambda client: client.start())
        if failure:
            operation = {
                "publish": publish,
                "start": proxy.start,
                "register": naming.register_instance,
                "deregister": naming.deregister_instance,
            }[failure]
            operation.side_effect = RuntimeError("unavailable")
        if failure in ("publish", "start", "register"):
            with pytest.raises(RuntimeError):
                await reg.start(tools)
            naming.deregister_instance.assert_not_called()
        else:
            await asyncio.gather(reg.start(tools), reg.start(tools))
            naming.register_instance.assert_awaited_once()
            if failure:
                with pytest.raises(RuntimeError):
                    await reg.close()
            else:
                await reg.close()
            naming.deregister_instance.assert_awaited_once()
            for operation in (naming.register_instance, naming.deregister_instance):
                item = operation.await_args.args[0]
                assert (item.service_name, item.group_name, item.ip, item.port) == (
                    app.config.service,
                    app.config.group,
                    app.config.ip,
                    app.config.port,
                )
        await reg.close()
        publish.assert_awaited_once()
        if failure == "publish":
            factory.assert_not_called()
        else:
            proxy.close_client.assert_awaited_once()
            proxy.redo_service.close_client.assert_awaited_once()
            naming.service_info_updater.stop.assert_called_once()
        assert not [task for task in asyncio.all_tasks() if task is not asyncio.current_task()]

    asyncio.run(run())


def test_disconnect_drains_owned_sender(monkeypatch):
    from v2.nacos.naming.remote import naming_grpc_client_proxy as sdk

    async def run():
        started = asyncio.Event()

        async def sender():
            started.set()
            await asyncio.Event().wait()

        class Connection:
            def bi_stream_send(self):
                return SimpleNamespace(_async_request_poller=asyncio.create_task(sender()))

        async def watch(conn):
            stream = conn.bi_stream_send()
            await started.wait()
            assert not stream._async_request_poller.done()

        rpc = SimpleNamespace(
            register_server_request_handler=AsyncMock(),
            register_connection_listener=AsyncMock(),
            _server_request_watcher=watch,
            start=AsyncMock(),
        )
        proxy = SimpleNamespace(
            logger=Mock(),
            uuid="isolated",
            client_config=Mock(),
            nacos_server_connector=SimpleNamespace(init=AsyncMock()),
            service_info_cache=Mock(),
            redo_service=Mock(),
        )
        factory = SimpleNamespace(create_client=AsyncMock(return_value=rpc))
        monkeypatch.setattr(sdk, "RpcClientFactory", lambda logger: factory)
        await registry._start_naming(proxy)
        connection = Connection()
        await rpc._server_request_watcher(connection)
        assert not proxy.mercury_watchers and "bi_stream_send" not in vars(connection)
        assert asyncio.all_tasks() == {asyncio.current_task()}

    asyncio.run(run())
