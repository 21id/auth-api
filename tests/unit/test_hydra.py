import json

import httpx

from app.infrastructure.hydra import HydraAdminClient
from tests.fakes import STUDENT


async def test_sandbox_subject_is_stable_and_client_specific() -> None:
    client_ids = iter(("test-client-one", "test-client-two", "test-client-one", "public-client"))
    accepted = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            client_id = next(client_ids)
            sandbox = client_id.startswith("test-")
            return httpx.Response(
                200,
                json={
                    "client": {
                        "client_id": client_id,
                        "metadata": {"test_app_id": "app"} if sandbox else {},
                        "subject_type": "pairwise" if sandbox else "public",
                    }
                },
            )
        accepted.append(json.loads(request.content))
        return httpx.Response(200, json={"redirect_to": "https://issuer.example/continue"})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle), base_url="https://issuer.example"
    ) as http:
        hydra = HydraAdminClient(http, b"key" * 16)
        for _ in range(4):
            await hydra.accept_login(
                "challenge",
                subject=STUDENT.id,
                amr=["email"],
                acr="",
                remember=False,
                remember_for=0,
            )
    one, two, repeated, public = accepted
    assert all(call["subject"] == STUDENT.id for call in accepted)
    assert one["force_subject_identifier"] != two["force_subject_identifier"]
    assert one["force_subject_identifier"] == repeated["force_subject_identifier"]
    assert STUDENT.id not in one["force_subject_identifier"]
    assert "force_subject_identifier" not in public
