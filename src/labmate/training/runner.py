"""策略与评分分离。回放重新执行动作，不请求原模型。"""

import json
import random
import statistics
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter

from ..bench import inject, mock_provider
from ..providers.multimodal import MultiProvider
from .data import bank, dump, sha
from .env import PROFILE, Environment


def rollout(
    uid,
    seed=401,
    provider="rules",
    max_steps=24,
    temperature=0,
    settings=None,
    confirmed=False,
    revision=None,
    timeout=60,
    weights=None,
    bailian=None,
):
    live = provider in {"teacher", "student"}
    if provider not in {"teacher", "student", "rules", "mock"}:
        raise ValueError("未知策略")
    if live and not (
        confirmed
        and settings
        and (
            (settings.budget and settings.input_price and settings.output_price)
            or (provider == "teacher" and bailian is not None)
        )
        and revision
    ):
        raise PermissionError("需要合成材料授权、价格、模型版本与正预算")
    if not 0 <= temperature <= 2:
        raise ValueError("温度必须在 0 到 2 之间")
    p = None
    if live:
        bank(uid)
        if settings.api_key.get_secret_value() and any(
            settings.api_key.get_secret_value() in field for field in (settings.model, revision)
        ):
            raise ValueError("非法模型标识")
        cfg = settings.model_copy(update={"temperature": temperature})
        if bailian is not None:
            from .bailian import Quota, Teacher

            if type(bailian) is not Quota or cfg.model != revision:
                raise PermissionError("百炼配置不匹配")
            p = Teacher(cfg, bailian)
        else:
            p = MultiProvider(cfg, confirmed=True)
    rng = random.Random(seed)
    start = perf_counter()
    with Environment(
        max_steps,
        timeout,
        weights,
        settings.api_key.get_secret_value() if live else "",
        profile=PROFILE if bailian else None,
    ) as env:
        obs, _ = env.reset(uid, seed)
        env.record.update(
            provider=provider,
            model=p.model if live else "mock-native" if provider == "mock" else "offline-rules-v2",
            revision=revision if live else "0.4.0",
            temperature=temperature,
        )
        while not env.done:
            rt = env.rt
            if not live and p is not rt.provider:
                if provider == "mock":
                    rt.provider = mock_provider(rt)
                p = rt.provider
                fault = env.sim.get("fault")
                if not env.turn and fault in {"arguments", "citation", "unknown_tool"}:
                    inject(rt, fault)
            try:
                reply = p.respond(obs["messages"], obs["tools"])
                if not reply.calls:
                    raise ValueError("empty_action")
            except Exception as exc:
                env.record["errors"].append(type(exc).__name__)
                env.record.update(
                    reason="provider_error", terminated=False, truncated=True, step_count=env.turn
                )
                from .reward import verify

                env.record["score"] = verify(uid, rt.state, False, weights)
                env.record["score"].update(reward=0, passed=False)
                break
            calls = [c.model_dump() for c in reply.calls]
            if not live:
                if len(calls) > 1:
                    rng.shuffle(calls)
                # 读取截图时使用实际视觉工具，不从文件名推断运行现象。
                for c in calls:
                    if c["name"] == "read_evidence":
                        args = json.loads(c["arguments"])
                        doc = env.lib.docs.get(args.get("document_id"))
                        if (
                            doc
                            and doc.source_type == "screenshot"
                            and not any(t.name == "inspect_image" for t in rt.state.tool_history)
                        ):
                            calls = [
                                dict(
                                    name="inspect_image", arguments={"document_id": doc.document_id}
                                )
                            ]
                            break
            obs, *_ = env.step(calls)
        req = getattr(p, "requests", [])
        env.record.update(
            cost=sum(q["cost"] for q in req)
            if live and req and all(q.get("cost") is not None for q in req)
            else None,
            usage=[q.get("usage") for q in req],
            retries=getattr(p, "retries", 0),
        )
        env.started = start
        return env.snapshot()


def group(uid, k=4, seed=401, workers=2, **opts):
    if not 1 <= k <= 32 or not 1 <= workers <= 8:
        raise ValueError("采样规模越界")
    if opts.get("provider") in {"teacher", "student"}:
        cfg = opts["settings"]
        opts["settings"] = cfg.model_copy(update={"budget": cfg.budget / k})
    with ThreadPoolExecutor(max_workers=workers) as pool:
        records = list(pool.map(lambda i: rollout(uid, seed + i, **opts), range(k)))
    scores = [r["score"]["reward"] for r in records]
    std = statistics.pstdev(scores)
    return records, [(x - statistics.mean(scores)) / std if std else 0.0 for x in scores]


def replay(r):
    from .schema import Episode

    Episode.model_validate(r)
    if (
        r["schema"] != "labmate.episode.v1"
        or sha({k: v for k, v in r.items() if k != "hash"}) != r["hash"]
        or r["dataset"] != bank(r["task_id"])["checksum"]
    ):
        raise ValueError("轨迹校验失败")
    if r.get("reason") in {"completed", "waiting_for_user"} and not r["steps"]:
        raise ValueError("空轨迹")
    if len(r["steps"]) != r["step_count"]:
        raise ValueError("轮数不符")
    if r["reason"] in {"provider_error", "timeout"} and (
        not r["truncated"] or r["score"]["passed"] or r["score"]["reward"] != 0
    ):
        raise ValueError("失败轨迹标识矛盾")
    with Environment(
        r["max_steps"], r["timeout"], r["score"]["weights"], profile=r.get("profile")
    ) as env:
        env.restore(r)
        if not env.done and r["reason"] not in {"provider_error", "timeout"}:
            raise ValueError("轨迹未结束")
        for key in ("source_group", "scenario", "split", "tools", "input", "contracts"):
            if env.record[key] != r[key]:
                raise ValueError("元数据不一致 " + key)
        for expected, actual in zip(r["steps"], env.record["steps"], strict=True):
            if any(expected[k] != actual[k] for k in actual if k != "elapsed"):
                raise ValueError(f"第 {actual['turn']} 轮不一致")
        if r["reason"] not in {"provider_error", "timeout"}:
            for k in ("score", "reason", "terminated", "truncated", "errors"):
                if r[k] != env.record[k]:
                    raise ValueError("评分或终止不一致")
        return True


def write(path, records):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf8") as f:
        for r in records:
            f.write(dump(r) + "\n")


def export(records, folder):
    buckets = {"teacher": [], "offline": [], "hard": [], "excluded": []}
    seen = set()
    for r in records:
        replay(r)
        if r["split"] != "train" or r["provider"] not in {"rules", "mock", "teacher"}:
            buckets["excluded"].append(r["episode_id"])
            continue
        if not r["score"]["passed"] or r["score"]["reward"] < 0.9 or r["errors"] or r["truncated"]:
            buckets["hard"].append(r)
            continue
        msgs = r["input"].copy()
        for step in r["steps"]:
            msgs += step["messages"]
            if step["response"]:
                msgs.append({"role": "user", "content": step["response"]})
        key = sha(
            [
                r["provider"],
                r["task_id"],
                [[[c["name"], c["arguments"]] for c in step["action"]] for step in r["steps"]],
            ]
        )
        if key in seen:
            continue
        seen.add(key)
        bucket = {"teacher": "teacher", "student": "excluded"}.get(r["provider"], "offline")
        buckets[bucket].append(
            dict(
                source=r["provider"],
                id=r["episode_id"],
                messages=msgs,
                tools=r["tools"],
                loss_mask=[int(m["role"] == "assistant") for m in msgs],
            )
        )
    for key, items in buckets.items():
        write(Path(folder) / (key + ".jsonl"), items)
    return {k: len(v) for k, v in buckets.items()}


def summary(records):
    def avg(vals):
        return round(statistics.mean(vals), 6) if vals else None

    return {
        "count": len(records),
        "passed": sum(r["score"]["passed"] for r in records),
        **{
            k: avg([float(r["score"][k]) for r in records])
            for k in (
                "passed",
                "reward",
                "coverage",
                "tool_selection",
                "argument_accuracy",
                "evidence_valid",
            )
            if k != "passed"
        },
        "success": avg([r["score"]["passed"] for r in records]),
        "violation": avg([bool(r["score"]["violations"]) for r in records]),
        "clarification_recall": avg(
            [r["score"]["clarification"] for r in records if r["score"]["expected_wait"]]
        ),
        "recovery": avg(
            [r["score"]["recovered"] for r in records if any(t["response"] for t in r["steps"])]
        ),
        "steps": avg([r["step_count"] for r in records]),
        "latency": avg([r["latency"] for r in records]),
        "cost": avg([r["cost"] for r in records])
        if all(r.get("cost") is not None for r in records)
        else None,
    }
