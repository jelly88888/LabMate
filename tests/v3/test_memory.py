import pytest
from fastapi import HTTPException

from labmate.api.memory import Entry, recall, rows, save
from labmate.api.schemas import NewTask, Start
from labmate.api.tasks import Tasks


def test_scope_expiry_and_conflict(tmp_path):
    t = Tasks(tmp_path)
    uid = t.create(NewTask(request="核查", job="01", course_id="mcu"))["id"]

    def recalled():
        return recall(t, uid, Start(memory=True))

    base = Entry(kind="procedural", topic="排版", scope="course", target="mcu", text="先放代码")
    a = save(t, base)
    assert not recalled()
    data = base.model_copy(update={"version": 1, "confirmed": True})
    current = save(t, data, a["id"])
    assert recalled() == ["先放代码"] and current["history"][0]["version"] == 1
    with pytest.raises(HTTPException):
        save(t, data, a["id"])
    for update in [
        {"target": "ds"},
        {"scope": "experiment", "target": "mcu/02"},
        {"scope": "task", "target": "0" * 32},
    ]:
        if update.get("scope") == "task":
            with pytest.raises(HTTPException):
                save(t, Entry(**(base.model_dump() | update)))
        else:
            save(t, Entry(**(base.model_dump() | update | {"confirmed": True})))
    save(
        t,
        Entry(
            **(
                base.model_dump()
                | {"confirmed": True, "expires": "2001-01-01T00:00:00Z", "text": "已过期"}
            )
        ),
    )
    assert recalled() == ["先放代码"] and not recall(t, uid, Start())
    save(t, Entry(**(base.model_dump() | {"text": "后放代码", "confirmed": True})))
    assert not recalled()
    assert sum(e["status"] == "conflict" for e in rows(t)) == 2
    t.close()
    assert len(rows(Tasks(tmp_path))) == 5
