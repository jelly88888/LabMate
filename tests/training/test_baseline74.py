"""纯离线协议和验收测试，不下载检查点，不执行其他模型。"""

import hashlib
import json
from copy import deepcopy
from io import BytesIO

import pytest

from labmate.training import baseline74 as runner
from labmate.training.env import PROFILE, Environment
from labmate.training.runner import replay
from posttrain import qwen74 as model
from posttrain import snapshot
from posttrain.shared import Busy, check_idle


@pytest.fixture
def initial():
    with Environment(profile=PROFILE) as env:
        return env.reset(runner.TASKS[0])[0]


def block(name, **args):
    params = "".join(f"<parameter={k}>\n{v}\n</parameter>\n" for k, v in args.items())
    return f"<tool_call>\n<function={name}>\n{params}</function>\n</tool_call>"


def test_parallel_native_calls(initial):
    text = block("list_materials") + "\n" + block("search_knowledge", query="00001", top_k=3)
    calls = model.parse(text, initial["tools"])
    assert calls == [
        dict(name="list_materials", arguments={}),
        dict(name="search_knowledge", arguments={"query": "00001", "top_k": 3}),
    ]
    with Environment(profile=PROFILE) as env:
        env.reset(runner.TASKS[0])
        obs, *_ = env.step(calls)
        assert [m["tool_call_id"] for m in obs["messages"][-2:]] == ["t1_0", "t1_1"]
        assert all(json.loads(m["content"])["ok"] for m in obs["messages"][-2:])


@pytest.mark.parametrize(
    "text",
    [
        "",
        "list_materials()",
        block("execute"),
        "<think>reason</think>" + block("list_materials"),
        block("list_materials") + "answer",
        block("list_materials", extra="private"),
        block("ask_user", question="<tool_call>"),
        block("search_knowledge", query="x", top_k="NaN"),
        block("ask_user", question="abc").replace(
            "</function>", "<parameter=question>again</parameter></function>"
        ),
        block("list_materials") * 33,
    ],
)
def test_bad_generation_rejected(initial, text):
    with pytest.raises(model.ProtocolError):
        model.parse(text, initial["tools"])


def test_visible_only(initial):
    with pytest.raises(ValueError):
        model.render(None, {**initial, "reward": 1})


def test_template_roundtrip():
    class T:
        def apply_chat_template(self, messages, **kw):
            assert not kw["enable_thinking"] and kw["add_generation_prompt"]
            assert messages[0]["tool_calls"][0]["function"]["arguments"] == {"query": "关键词"}
            return "prompt"

        def encode(self, s, add_special_tokens):
            assert not add_special_tokens
            return [42]

    obs = {
        "messages": [{"tool_calls": [{"function": {"arguments": '{"query":"关键词"}'}}]}],
        "tools": [],
    }
    before = deepcopy(obs)
    assert model.render(T(), obs) == [42] and obs == before


def test_partial_replay_and_tamper(tmp_path):
    def predict(obs):
        assert set(obs) == {"messages", "tools"}
        if len(obs["messages"]) == 2:
            return {
                "calls": model.parse(block("list_materials"), obs["tools"]),
                "input": 20,
                "output": 4,
            }
        return dict(error="invalid_tool_call", input=50, output=1)

    uid = runner.TASKS[0]
    row = runner.episode(uid, predict)
    r = row["record"]
    assert replay(r) and r["reason"] == "provider_error" and r["step_count"] == 1
    assert not row["rating"]["passed"] and row["rating"]["reward"] == 0
    path = tmp_path / (uid + ".json")
    path.write_text(json.dumps(row), "utf8")
    report = runner.summary(tmp_path, "shared")
    assert not report["complete"] and report["count"] == 1
    assert report["tasks"][0]["input_tokens"] == 70
    row["rating"]["passed"] = True
    path.write_text(json.dumps(row), "utf8")
    with pytest.raises(ValueError):
        runner.summary(tmp_path, "shared")


def test_probe_refuses_cpu(monkeypatch):
    monkeypatch.delenv("LABMATE_SHARED_GPU_UUID", raising=False)
    with pytest.raises(Busy):
        model.probe()


def test_vacancy_required():
    with pytest.raises(Busy):
        check_idle(25294, 0, 23 * 1024)
    check_idle(46000, 0, 23 * 1024)


def test_block_range(monkeypatch):
    class Response(BytesIO):
        status = 206
        headers = {"Content-Range": "bytes 4-7/12"}

        def geturl(self):
            return "https://huggingface.co"

    monkeypatch.setattr(snapshot, "urlopen", lambda *a, **kw: Response(b"data"))
    assert snapshot.fetch(snapshot.INDEX, 4, 8, 12) == b"data"
    with pytest.raises(ValueError):
        snapshot.fetch(snapshot.INDEX, 3, 7, 12)


def test_partial_download(monkeypatch, tmp_path):
    name = snapshot.INDEX
    data = b"checked bytes"
    monkeypatch.setattr(snapshot, "sources", lambda: {name: len(data)})
    monkeypatch.setattr(snapshot, "FILES", {name: hashlib.sha256(data).hexdigest()})
    monkeypatch.setattr(snapshot, "verify_weights", lambda p: None)
    part = tmp_path / (name + ".partial")
    part.write_bytes(data[:5])
    starts = []

    def fetch(k, start, end, size):
        starts.append(start)
        return data[start:end]

    monkeypatch.setattr(snapshot, "fetch", fetch)
    snapshot.download(tmp_path, 2)
    snapshot.download(tmp_path, 2)
    assert starts == [5] and (tmp_path / name).read_bytes() == data
    (tmp_path / name).write_bytes(b"broken")
    with pytest.raises(ValueError):
        snapshot.download(tmp_path, 2)
