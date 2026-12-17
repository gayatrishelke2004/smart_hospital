import os

os.environ["SH_SKIP_MODULE_APP"] = "1"
os.environ["AGENTS_OFFLINE"] = "1"
os.environ.setdefault("SERVICE_NAME", "orchestrator")

import pytest  # noqa: E402

from agents.core.fakes import FakeBackend, FakeToolClient  # noqa: E402
from agents.core.registry import build_all  # noqa: E402


class FakeActions:
    def __init__(self):
        self.executed, self.nurse, self.patient = [], [], []

    async def execute(self, action, payload, approve, token, edits=None):
        self.executed.append({"action": action, "payload": payload, "approve": approve, "edits": edits})
        return {"status": "approved" if approve else "rejected", **payload}

    async def notify_nurse_station(self, reference, rules):
        self.nurse.append(rules)
        return {"ok": True}

    async def notify_patient(self, patient_id, key, message):
        self.patient.append(patient_id)
        return {"ok": True}


@pytest.fixture
def backend():
    return FakeBackend()


@pytest.fixture
def agents(backend):
    return build_all(FakeToolClient(backend))
