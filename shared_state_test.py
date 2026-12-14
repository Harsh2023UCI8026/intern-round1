"""Exercise the Vercel shared-state middleware without external services."""
from __future__ import annotations

import asyncio
import io
import json
import os
from unittest.mock import patch

os.environ["VERCEL"] = "1"
os.environ["KV_REST_API_URL"] = "https://redis-mock.example"
os.environ["KV_REST_API_TOKEN"] = "local-test-only"
os.environ["VERA_STATE_KEY"] = "self-test:magicpin:state"
os.environ["VERA_TEARDOWN_TOKEN"] = "local-shared-state-test-token"

import bot  # noqa: E402
import httpx  # noqa: E402


class MemoryRedis:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    async def command(self, *parts: str):
        name = parts[0].upper()
        if name == "SET":
            key, value = str(parts[1]), str(parts[2])
            if "NX" in [str(part).upper() for part in parts[3:]] and key in self.values:
                return None
            self.values[key] = value
            return "OK"
        if name == "GET":
            return self.values.get(str(parts[1]))
        if name == "EVAL":
            key, expected = str(parts[3]), str(parts[4])
            if self.values.get(key) == expected:
                self.values.pop(key, None)
                return 1
            return 0
        raise AssertionError(f"unexpected Redis command: {name}")


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def test_rest_command_adapter() -> None:
    captured = {}

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["headers"] = request.headers
        captured["body"] = json.loads(request.data)
        captured["timeout"] = timeout
        return io.BytesIO(b'{"result":"OK"}')

    with patch("urllib.request.urlopen", fake_urlopen):
        result = bot._redis_command_sync("SET", "state-key", "payload", "NX", "PX", "60000")
    check(result == "OK", "REST command result")
    check(captured["body"] == ["SET", "state-key", "payload", "NX", "PX", "60000"], "REST command serialization")
    check(captured["headers"].get("Authorization") == "Bearer local-test-only", "REST bearer auth header")
    check(captured["timeout"] == 5, "REST request timeout")


async def test_routes() -> None:
    redis = MemoryRedis()
    bot._redis_command = redis.command
    token = os.environ["VERA_TEARDOWN_TOKEN"]
    transport = httpx.ASGITransport(app=bot.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        code_health = await client.get("/v1/healthz")
        check(code_health.status_code == 200, "shared health status")
        health = code_health.json()
        check(health["state_storage"] == "upstash_redis" and health["stateful_api_ready"], "shared health readiness")

        schema = (await client.get("/openapi.json")).json()
        check("/v1/teardown" not in schema["paths"], "teardown hidden from OpenAPI")

        context = {"scope": "category", "context_id": "shared-category", "version": 1, "payload": {"slug": "shared-category"}, "delivered_at": "2026-12-15T00:00:00Z"}
        pushed = await client.post("/v1/context", json=context)
        check(pushed.status_code == 200 and pushed.json().get("accepted"), "context push")

        # Clear this worker's process memory to simulate a cold Vercel instance.
        bot.contexts.clear()
        other_health = (await client.get("/v1/healthz")).json()
        check(other_health["contexts_loaded"]["category"] == 1, "context restored from shared state")

        reply = {"conversation_id": "shared-conversation", "merchant_id": "shared-merchant", "message": "Thank you for contacting us. Our team will get back to you.", "received_at": "2026-12-15T00:01:00Z"}
        first_reply = await client.post("/v1/reply", json=reply)
        check(first_reply.status_code == 200 and first_reply.json()["action"] == "wait", "first auto-reply handling")
        bot.conversations.clear()
        bot.merchant_auto_reply_counts.clear()
        second_reply = await client.post("/v1/reply", json=reply)
        check(second_reply.status_code == 200 and second_reply.json()["action"] == "end", "conversation restored from shared state")

        unauthorized = await client.post("/v1/teardown", json={})
        check(unauthorized.status_code == 404, "unauthenticated teardown blocked")
        cleared = await client.post("/v1/teardown", json={}, headers={"Authorization": f"Bearer {token}"})
        check(cleared.status_code == 200 and cleared.json().get("cleared"), "authenticated teardown")
        bot.contexts.clear()
        final_health = (await client.get("/v1/healthz")).json()
        check(final_health["contexts_loaded"]["category"] == 0, "teardown persisted to shared state")

        bot.SHARED_STATE_READY = False
        unavailable = await client.post("/v1/context", json=context)
        degraded_health = (await client.get("/v1/healthz")).json()
        bot.SHARED_STATE_READY = True
        check(unavailable.status_code == 503, "fail-closed context push without shared storage")
        check(not degraded_health["stateful_api_ready"] and degraded_health["state_storage"] == "unconfigured", "health warns when shared storage is missing")


def main() -> None:
    test_rest_command_adapter()
    asyncio.run(test_routes())
    print("PASS: Upstash REST adapter, cold-instance state restore, reply state sharing, protected teardown, and fail-closed storage readiness.")


if __name__ == "__main__":
    main()
