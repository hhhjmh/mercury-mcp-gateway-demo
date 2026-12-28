"""合成订单联调。ADMIN 仅针对全新的独立演示库执行。"""
import json
import os
import sys
import time

import httpx

gateway = "http://127.0.0.1:8080/mcp"
admin = "http://127.0.0.1:19090/api/admin/"
client = httpx.Client(timeout=20, trust_env=False)
user = "order-user-token"
java = "mercury-orders_tools_queryOrder"
python = "mercury-orders-python_tools_queryOrder"


def api(path, method="GET", **body):
    options = dict(json=body) if body else {}
    r = client.request(method, admin + path, headers={
        "Authorization": "Bearer " + os.environ["MERCURY_ADMIN_TOKEN"]}, **options)
    r.raise_for_status()
    if r.content:
        return r.json()


def wait(check):
    for _ in range(40):
        if check():
            return
        time.sleep(0.5)
    raise AssertionError("等待状态收敛超时")


def save(path, **body):
    before = api("view")["policy"]["version"]
    api(path, "POST" if path == "revoke" else "PUT", version=before, **body)
    wait(lambda: api("status")["status"]["loadedVersion"] == before + 1)


def rpc(headers, method, params, status=200):
    request = {"jsonrpc": "2.0", "method": method, "params": params}
    if not method.startswith("notifications/"):
        request["id"] = 1
    r = client.post(gateway, headers=headers, json=request)
    assert r.status_code == status, (method, r.status_code)
    if status != 200:
        return None
    if "mcp-session-id" in r.headers:
        headers["Mcp-Session-Id"] = r.headers["mcp-session-id"]
    if r.headers.get("content-type", "").startswith("text/event-stream"):
        return json.loads(next(line[5:] for line in r.text.splitlines() if line.startswith("data:")))
    return r.json()


def session(token):
    h = {"Accept": "application/json, text/event-stream", "Authorization": "Bearer " + token}
    result = rpc(h, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                   "clientInfo": {"name": "orders", "version": "1"}})
    h["MCP-Protocol-Version"] = result["result"]["protocolVersion"]
    rpc(h, "notifications/initialized", {}, 202)
    return h


def listed(h):
    return {t["name"] for t in rpc(h, "tools/list", {})["result"]["tools"]}


def call(h, name, oid="DEMO-1"):
    return rpc(h, "tools/call", {"name": name, "arguments": {"orderId": oid}})


def orders(h):
    assert listed(h) == {java, python}
    for name in (java, python):
        result = call(h, name)["result"]
        assert not result.get("isError") and name.split("_tools_")[0] in str(result) and "SHIPPED" in str(result)
        denied = call(h, name, "DEMO-2")["result"]
        assert denied["isError"] and "ACCESS_DENIED" in str(denied)
    print("PASS Java + Python, signed identity and order data isolation")


def exercise(h):
    assert client.get(admin + "view").status_code == 401
    assert client.get("http://127.0.0.1:19090/").status_code == 200
    assert not api("view")["policy"]["assets"], "仅在空白 H2 演示库运行"
    assert not listed(h) and "error" in call(h, java)
    api("sync", "POST")
    assets = [item["asset"] for item in api("view")["tools"] if item["asset"]["originalToolName"] == "queryOrder"]
    assert len(assets) == 2
    print("PASS sync, new tools denied")
    for asset in assets:
        save("tool", asset=asset, published=True)
        assert len(listed(h)) == assets.index(asset)
        grant = dict(asset=asset, application="order-demo", subjectType="DEPARTMENT", subjectId="orders", enabled=True)
        save("grant", grant=grant)
    orders(h)
    for token in ("order-peer-token", "order-other-token", "order-app-token"):
        other = session(token)
        assert not listed(other) and "error" in call(other, java)
        client.delete(gateway, headers=other)
    save("revoke", grant=grant)
    tool = grant["asset"]["serverId"] + "_tools_queryOrder"
    assert tool not in listed(h) and "error" in call(h, tool)
    print("PASS cross-department, application isolation, same-session revocation")
    for kind, subject in [("USER", "buyer"), ("ROLE", "reader"), ("APPLICATION", "order-demo")]:
        rule = dict(grant, subjectType=kind, subjectId=subject)
        save("grant", grant=rule)
        principal = session("order-app-token") if kind == "APPLICATION" else h
        assert tool in listed(principal) and "SHIPPED" in str(call(principal, tool))
        if kind == "APPLICATION":
            assert tool not in listed(h)
            client.delete(gateway, headers=principal)
        save("revoke", grant=rule)
    save("grant", grant=grant)
    save("tool", asset=grant["asset"], published=False)
    assert tool not in listed(h) and "error" in call(h, tool)
    save("tool", asset=grant["asset"], published=True)
    assert tool in listed(h)
    print("PASS four grant types, disable and re-enable")


def audit():
    rows = api("logs")
    assert {"SUCCESS", "ACCESS_DENIED", "NOT_AUTHORIZED"} <= {r["OUTCOME"] for r in rows}
    assert api("logs?management=true&keyword=REVOKE")
    assert all(s not in str(rows) for s in (user, "DEMO-1", "DEMO-2", "SHIPPED"))
    print("PASS H2 audit and management records")


if __name__ == "__main__":
    mode = sys.argv[1]
    rpc({"Authorization": "Bearer invalid"}, "tools/list", {}, 401)
    headers = session(user)
    try:
        rpc(dict(headers, Authorization="Bearer order-peer-token"), "tools/list", {}, 404)
        if mode == "admin-check":
            exercise(headers)
            audit()
        elif mode == "offline-check":
            assert listed(headers) == {java} and "error" in call(headers, python)
        elif mode in ("local-check", "restart-check", "multi-check"):
            orders(headers)
            if mode == "restart-check":
                audit()
            if mode == "multi-check":
                assert any(t["gatewayToolName"] == python and len(t["instances"]) >= 2 for t in api("status")["tools"])
        else:
            raise ValueError(mode)
        print("PASS", mode)
    finally:
        client.delete(gateway, headers=headers)
        client.close()
