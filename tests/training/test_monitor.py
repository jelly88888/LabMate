import hashlib
import json

from fastapi.testclient import TestClient

from labmate.api.app import create_app
from labmate.training.grpo import save
from labmate.training.runner import rollout


def test_no_private_data_in_metrics(tmp_path):
    root = tmp_path / ".labmate" / "grpo" / ("c" * 32)
    folder = root / "group-1"
    folder.mkdir(parents=True)
    record = rollout("lab64-ds-05-record")
    save(folder / "samples.json", [dict(record=record, reward=1, passed=True, private="hidden")])
    data = (folder / "samples.json").read_bytes()
    g = dict(
        index=1,
        task=record["task_id"],
        advantages=[0],
        rewards=[1],
        records=hashlib.sha256(data).hexdigest(),
        mean=1,
        loss=0,
        kl=0,
        updates=0,
        delta=0,
        passed=1,
        tokens=12,
    )
    cfg = dict(
        version="grpo70", tasks=[record["task_id"]], reward="r2", k=1, lr=0.0001, private="hidden"
    )
    save(root / "progress.json", dict(config=cfg, groups=[g]))
    with TestClient(create_app(tmp_path), base_url="http://localhost") as client:
        res = client.get("/api/training/grpo")
        assert res.json()[0]["groups"][0]["samples"][0]["turns"][0] == ["list_materials"]
        assert not any(k in res.text for k in ("messages", "hidden", "arguments", "document_id"))
        (folder / "samples.json").write_text(json.dumps([]), "utf8")
        assert client.get("/api/training/grpo").json() == []
