import json
from unittest import mock

import httpx
from jsonschema import ValidationError

from boefjes.clients.scheduler_client import SchedulerAPIClient
from boefjes.worker.interfaces import WorkerManager
from octopoes.models.exception import ObjectNotFoundException
from tests.loading import get_dummy_data

TASK_ID = "70da7d4f-f41f-4940-901b-d98a92e9014b"
# Real task hashes are 32-character hex strings (see BoefjeTask.hash), and
# the deschedule endpoint enforces max_length=32 on them.
TASK_HASH = "70da7d4ff41f4940901bd98a92e9014b"


def _pop_response() -> bytes:
    """The dummy pop response, with a realistic 32-character task hash."""
    response = json.loads(get_dummy_data("scheduler/pop_response_boefje.json"))
    response["results"][0]["hash"] = TASK_HASH
    return json.dumps(response).encode()


def _mock_session(requests: list) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        requests.append((request.method, request.url.path, json.loads(request.content) if request.content else None))

        if request.method == "POST" and request.url.path == "/schedulers/boefje/pop":
            return httpx.Response(200, content=_pop_response())

        return httpx.Response(200, json={})

    return httpx.Client(transport=httpx.MockTransport(handler), base_url="http://test")


def _create_client(requests: list, bytes_api_client: mock.MagicMock) -> SchedulerAPIClient:
    client = SchedulerAPIClient(
        mock.MagicMock(),
        "http://test",
        bytes_api_client=bytes_api_client,  # plugin_service
    )
    client._session = _mock_session(requests)
    return client


def test_pop_items_deschedules_task_for_deleted_ooi():
    """When the input OOI of a popped task no longer exists, the worker
    should write the deschedule output to bytes, deschedule the job, and
    complete the task instead of failing it (#5667)."""
    requests: list = []
    bytes_api_client = mock.MagicMock()
    client = _create_client(requests, bytes_api_client)

    connector = mock.MagicMock()
    connector.get.side_effect = ObjectNotFoundException("gone")

    with mock.patch("boefjes.clients.scheduler_client.get_octopoes_api_connector", return_value=connector):
        tasks = client.pop_items(WorkerManager.Queue.BOEFJES)

    # The task is not handed to the boefje runner
    assert tasks == []

    # The worker saved the output the boefje could not produce itself
    boefje_meta = bytes_api_client.save_boefje_meta.call_args[0][0]
    assert str(boefje_meta.id) == TASK_ID
    assert boefje_meta.ended_at is not None

    bytes_api_client.save_raw.assert_called_once_with(
        TASK_ID,
        "Input OOI Hostname|internet|test.test does not exist anymore; job was descheduled.",
        {"openkat/deschedule"},
    )

    # The job is descheduled, just to be sure: the request carries the
    # 32-character task hash the deschedule endpoint validates
    assert ("POST", "/schedules/deschedule", {"hash": TASK_HASH}) in requests

    # The task is completed instead of failed
    assert ("PATCH", f"/tasks/{TASK_ID}", {"status": "completed"}) in requests


def test_pop_items_fails_task_when_environment_validation_fails():
    """A task that cannot be hydrated for any other reason than a deleted
    OOI (here: the boefje environment does not validate against its schema)
    keeps the error state (#5667)."""
    requests: list = []
    bytes_api_client = mock.MagicMock()
    client = _create_client(requests, bytes_api_client)

    connector = mock.MagicMock()
    with (
        mock.patch("boefjes.clients.scheduler_client.get_octopoes_api_connector", return_value=connector),
        mock.patch("boefjes.clients.scheduler_client.get_environment_settings", side_effect=ValidationError("no env")),
    ):
        tasks = client.pop_items(WorkerManager.Queue.BOEFJES)

    assert tasks == []
    assert ("PATCH", f"/tasks/{TASK_ID}", {"status": "failed"}) in requests

    bytes_api_client.save_boefje_meta.assert_not_called()
    bytes_api_client.save_raw.assert_not_called()
    assert ("POST", "/schedules/deschedule", mock.ANY) not in requests
