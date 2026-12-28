"""从已审查的合成题集构造分离的材料、模拟回复与私有判定条件。"""

import hashlib
import json
import random
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DATA = ROOT / "evals/training"
SEED = 401


def dump(obj):
    return json.dumps(
        obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    )


def sha(obj):
    return hashlib.sha256(dump(obj).encode()).hexdigest()


def load(name):
    return json.loads((DATA / (name + ".json")).read_text("utf8"))


def generate():
    cases = json.loads((ROOT / "evals/bench/cases.json").read_text("utf8"))
    source, answers, oracle = {}, {}, {}
    for c in cases:
        if (
            c["category"] in {"long", "ocr", "video", "template", "provider", "cross_check"}
            or "template" in c
            or c.get("fault") == "provider"
        ):
            continue
        uid = c["id"]
        row = {
            k: c[k]
            for k in ("course", "materials", "task", "image", "foreign", "history", "lectures")
            if k in c
        }
        if c["family"] == "mcu-led":
            row["task"] = "实验六 " + row["task"]
            if uid == "mcu-led-conflict":
                row["materials"]["main.c"] = "while(1){ LED=!LED; delay_ms(500); }"
        if uid == "dsp-fft-normal":
            row["task"] = "DSP13 " + row["task"]
        source[uid] = row
        answers[uid] = {"response": c.get("answer"), "fault": c.get("fault")}
        oracle[uid] = {
            k: c[k]
            for k in (
                "family",
                "category",
                "status",
                "required_files",
                "conflict",
                "tools",
                "spacing",
            )
            if k in c
        }
        oracle[uid]["split"] = {"dev": "train", "holdout": "test", "validation": "dev"}[c["split"]]
    from copy import deepcopy

    for uid in ["dsp13-dispute", "dsp13-corrected"]:
        row = deepcopy(source["dsp-fft-normal"])
        row["materials"]["result.txt"] = "实际显示前500点，FFT 点数=32768。"
        source[uid] = row
        spec = deepcopy(oracle["dsp-fft-normal"])
        spec["category"] = "correction"
        spec["tools"].append("ask_user")
        answers[uid] = {}
        if uid.endswith("corrected"):
            answers[uid] = {
                "response": "更正，上一份结果属于补零对照。已附本次全长运行记录。",
                "replacement": "实际显示前500点，FFT 点数=20822。",
            }
        else:
            spec.update(status="waiting_for_user", conflict="fft")
            del spec["spacing"]
            spec["tools"].remove("calculate_fft_spacing")
        oracle[uid] = spec
    for uid, base, guide, code, result in [
        (
            "mcu-led-still",
            "mcu-led-normal",
            "任务1 编写 LED 程序并记录实际闪烁现象。",
            "for(;;){LED=!LED;delay_ms(500);}",
            None,
        ),
        (
            "ds-graph-matrix",
            "ds-graph-image",
            "任务1 提交邻接矩阵访问代码和顶点度数输出。",
            "for(int j=0;j<n;j++) degree+=matrix[v][j];",
            "输出顶点度数 3。",
        ),
        (
            "ds-graph-list",
            "ds-graph-image",
            "任务1 提交邻接表遍历代码及邻接点运行记录。",
            "for(p=head[v];p;p=p->next) visit(p->to);",
            "输出邻接点 B D。",
        ),
        (
            "ds-search-complexity",
            "ds-search-normal",
            "任务1 实现顺序查找，分析时间复杂度与空间复杂度并记录输出。",
            "for(int i=0;i<n;i++) if(a[i]==k) return i;",
            "运行输出下标 4。",
        ),
    ]:
        source[uid] = {
            "course": uid.split("-")[0],
            "task": guide,
            "materials": {"guide.txt": guide, "main.c": code},
        }
        spec = deepcopy(oracle[base])
        spec.update(
            category="static" if not result else "algorithm",
            tools=oracle["mcu-led-normal"]["tools"].copy(),
            required_files=["guide.txt", "main.c"],
            status="completed",
            conflict=None,
        )
        if result:
            source[uid]["materials"]["result.txt"] = result
            spec["required_files"].append("result.txt")
        else:
            source[uid]["image"] = "LED ON"
            spec["required_files"].append("signal.png")
            spec.update(status="waiting_for_user")
            spec["tools"] += ["inspect_image", "ask_user"]
        oracle[uid] = spec
        answers[uid] = {}
    ids = sorted(source)
    random.Random(SEED).shuffle(ids)
    manifest = {
        "seed": SEED,
        "ids": ids,
        "counts": dict(Counter(o["split"] for o in oracle.values())),
        "checksum": sha([source, answers, oracle]),
    }
    return {"visible": source, "responses": answers, "oracle": oracle, "manifest": manifest}


def check():
    data = generate()
    if any(load(k) != v for k, v in data.items()):
        raise ValueError("题库校验失败")
    groups = {}
    for uid, o in data["oracle"].items():
        for k in (o["family"], sha(data["visible"][uid]["materials"])):
            if groups.setdefault(k, o["split"]) != o["split"]:
                raise ValueError("任务族跨集合")
    return data["manifest"]


def case(name, uid):
    if uid.startswith("lab64-"):
        from .courses64 import item

        return item(name, uid)
    if uid.startswith("lab61-"):
        from .curriculum import item

        return item(name, uid)
    return load(name) if name == "manifest" else load(name)[uid]


def bank(uid):
    if uid.startswith("lab64-"):
        from .courses64 import check_bank

        return check_bank()
    if uid.startswith("lab61-"):
        from .curriculum import check_bank

        return check_bank()
    return check()
