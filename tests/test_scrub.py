"""Secrets never reach disk, and replay still matches exactly after scrubbing."""

from __future__ import annotations

from atm import RunStore, TimeMachine
from atm.scrub import Scrubber
from examples.fog_mode import bot
from tests.fake_model import ScriptedModel

EMAIL = "rahul.kumar@example.com"
PHONE = "+91 98765 43210"
CARD = "4111 1111 1111 1111"  # test Visa number, passes Luhn
AADHAAR = "2345 6789 0123"
PAN = "ABCDE1234F"
AWS_KEY = "AKIAABCDEFGHIJKLMNOP"


def test_scrubber_replaces_each_kind_with_stable_placeholders():
    s = Scrubber()
    text = f"mail {EMAIL}, call {PHONE}, card {CARD}, aadhaar {AADHAAR}, pan {PAN}, key {AWS_KEY}"
    out = s.scrub_text(text)
    for secret in (EMAIL, PHONE, CARD, AADHAAR, PAN, AWS_KEY):
        assert secret not in out
    assert "<email_1>" in out and "<phone_1>" in out and "<card_1>" in out
    assert "<aadhaar_1>" in out and "<pan_1>" in out and "<aws_key_1>" in out
    # Same value, same placeholder; placeholders survive a second pass unchanged.
    assert s.scrub_text(f"again {EMAIL}") == "again <email_1>"
    assert s.scrub_text(out) == out


def test_scrubber_leaves_replay_keys_and_travel_data_alone():
    s = Scrubber()
    data = {
        "toolUseId": "tooluse_9876543210abcdef",
        "content": [{"text": "train 12056 at 19:40, platform 16, delay 95, date 2026-12-18"}],
    }
    assert s.scrub(data) == data
    assert s.scrub_text("card 4111 1111 1111 1112") == "card 4111 1111 1111 1112"  # fails Luhn: not a card


def test_no_personal_data_on_disk_and_replay_still_exact(tmp_path):
    store = RunStore(tmp_path / ".atm")
    question = bot.DEFAULT_QUESTION + f" Text me on {PHONE} or mail {EMAIL}."
    script = [
        {"tools": [("get_train_status", {"train_number": "12056"})]},
        {"tools": [("send_alert", {"message": f"Rahul ({PHONE}): you will make it."})]},
        {"text": f"Done. I also emailed {EMAIL}."},
    ]

    def run(mode, source=None, script=script):
        model = ScriptedModel(script)
        agent = bot.build_agent(model=model)
        machine = TimeMachine(store, mode=mode, source_run=source, read_only=bot.READ_ONLY_TOOLS)
        machine.install(agent)
        try:
            agent(question)
        finally:
            machine.finish()
        return machine.run, model

    recorded, _ = run("record")
    assert recorded["scrubbed"] == {"phone": 1, "email": 1}

    replay, model = run("replay", source=recorded["runId"], script=[])
    assert model.calls == 0 and replay["status"] == "completed"

    for path in (tmp_path / ".atm").rglob("*.json"):
        text = path.read_text(encoding="utf-8")
        assert EMAIL not in text, path
        assert "98765" not in text, path
