"""AIRSS registers Hermes auxiliary slots instead of its own reasoning params."""

from plugins.airss import _register_aux_tasks


class _Ctx:
    def __init__(self, supports=True):
        self.calls = []
        if supports:
            self.register_auxiliary_task = self._register

    def _register(self, key, **kwargs):
        self.calls.append((key, kwargs))


def test_registers_summary_and_reading_slots_only():
    ctx = _Ctx()
    tasks = _register_aux_tasks(ctx)
    assert tasks == {
        "summary": "airss_summary",
        "reading": "airss_reading",
    }
    by_key = {key: kwargs for key, kwargs in ctx.calls}
    assert set(by_key) == {"airss_summary", "airss_reading"}
    assert by_key["airss_summary"]["defaults"]["reasoning_effort"] == "medium"
    assert by_key["airss_reading"]["defaults"]["provider"] == "auto"
    assert by_key["airss_reading"]["defaults"]["reasoning_effort"] == "low"


def test_old_host_without_aux_slots_is_supported():
    ctx = _Ctx(supports=False)
    assert _register_aux_tasks(ctx) == {}
