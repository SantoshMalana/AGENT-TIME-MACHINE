"""Rule 1 from the pre-event tests: volatile Strands fields must not change the request hash."""

from atm.hashing import model_request_payload, request_hash
from atm.serialize import from_jsonable, sha256_json, to_jsonable
from tests.fake_model import ScriptedModel


def _payload(messages, system_prompt="be helpful"):
    return model_request_payload(
        model=ScriptedModel([]), messages=messages, system_prompt=system_prompt, tool_specs=[], tool_choice=None
    )


def test_tracking_id_and_metadata_are_ignored():
    a = [{"role": "user", "content": [{"text": "hi"}], "tracking_id": "aaa", "metadata": {"latencyMs": 10}}]
    b = [{"role": "user", "content": [{"text": "hi"}], "tracking_id": "bbb", "metadata": {"latencyMs": 99}}]
    assert request_hash(_payload(a)) == request_hash(_payload(b))


def test_content_and_prompt_changes_are_detected():
    base = [{"role": "user", "content": [{"text": "hi"}]}]
    other = [{"role": "user", "content": [{"text": "hello"}]}]
    assert request_hash(_payload(base)) != request_hash(_payload(other))
    assert request_hash(_payload(base)) != request_hash(_payload(base, system_prompt="be brief"))


def test_hash_ignores_key_order_and_survives_bytes():
    assert sha256_json({"a": 1, "b": 2}) == sha256_json({"b": 2, "a": 1})
    blob = {"signature": b"\x00\x01binary"}
    assert from_jsonable(to_jsonable(blob)) == blob
