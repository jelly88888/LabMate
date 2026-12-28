"""共享 GPU 的协作式限流。默认 CPU，显式指定 UUID 才允许初始化 CUDA。"""

import json
import os
import re
import subprocess
import sys
import time
from contextlib import contextmanager

MIB = 1024**2
CAP = 3072
RESERVE = 20480


class Busy(RuntimeError):
    """停止提交本项目新工作，正常退出以释放本项目资源。"""


def check_idle(free, utilization, cap=CAP):
    if free < RESERVE + cap + 1024 or utilization != 0:
        raise Busy("共享卡忙或余量不足，暂不使用")


def check_memory(free, reserved, initial):
    if free < RESERVE or free + reserved < initial - 768:
        raise Busy("外部显存需求上升，保留最近完整检查点")


def query(uuid, field, kind="gpu"):
    return subprocess.check_output(
        [
            "nvidia-smi",
            "-i",
            uuid,
            "--query-" + kind + "=" + field,
            "--format=csv,noheader,nounits",
        ],
        text=True,
        timeout=5,
    ).strip()


def clients(uuid):
    return set(query(uuid, "pid", "compute-apps").splitlines())


def sample(uuid):
    values = query(uuid, "index,uuid,memory.free,utilization.gpu").split(", ")
    if len(values) != 4 or values[0] != "1" or values[1] != uuid:
        raise Busy("目标必须与物理 GPU 1 一致")
    return int(values[2]), int(values[3])


def selected():
    uuid = os.getenv("LABMATE_SHARED_GPU_UUID")
    if uuid is not None and (
        not re.fullmatch(r"GPU-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", uuid)
        or os.getenv("CUDA_VISIBLE_DEVICES") != uuid
    ):
        raise Busy("必须使用唯一的授权设备 UUID")
    return uuid


class Budget:
    def __init__(self, *, full_card=False):
        # 27B NF4 只在没有其他计算进程的授权卡上使用，保留原来的空闲下限。
        self.cap = 23 * 1024 if full_card else CAP
        self.uuid = selected()
        self.device = "cpu"
        if not self.uuid:
            return
        import torch

        if torch.cuda.is_initialized():
            raise Busy("必须在 CUDA 初始化前核验资源")
        original = clients(self.uuid)
        if full_card and original:
            raise Busy("整卡模式发现其他计算进程")
        for _ in range(3):
            check_idle(*sample(self.uuid), self.cap)
            time.sleep(1)
        if clients(self.uuid) != original or torch.cuda.device_count() != 1:
            raise Busy("GPU 进程或可见设备变化")
        self.device = "cuda:0"
        props = torch.cuda.get_device_properties(0)
        torch.cuda.set_per_process_memory_fraction(self.cap * MIB / props.total_memory, 0)
        torch.empty(1, device=self.device)
        torch.cuda.synchronize()
        self.known = clients(self.uuid)
        if len(self.known - original) != 1 or not original <= self.known:
            raise Busy("出现其他新进程")
        self.initial = torch.cuda.mem_get_info()[0] // MIB
        self.minimum = self.initial
        self.last = time.monotonic()
        self.count = 0
        self.check()

    def check(self):
        if not self.uuid:
            return
        import torch

        free = torch.cuda.mem_get_info()[0] // MIB
        self.minimum = min(free, self.minimum)
        check_memory(free, torch.cuda.memory_reserved() // MIB, self.initial)
        if time.monotonic() - self.last >= 10:
            torch.cuda.synchronize()
            # 留出完整空窗，避免将本任务的瞬时计算当作他人的负载。
            time.sleep(1.4)
            _, busy = sample(self.uuid)
            if clients(self.uuid) - self.known or busy:
                raise Busy("检测到其他计算活动，结束本次训练")
            self.last = time.monotonic()

    @contextmanager
    def work(self):
        if not self.uuid:
            yield
            return
        import torch

        self.check()
        start = time.monotonic()
        yield
        torch.cuda.synchronize()
        self.count += 1
        # 每段工作之后主动让出至少四倍时长。按墙钟限速，不提供硬件级独占保证。
        time.sleep(max(0.025, 4 * (time.monotonic() - start)))
        self.check()

    def report(self):
        if not self.uuid:
            return
        import torch

        print(
            json.dumps(
                dict(
                    gpu=1,
                    model=torch.cuda.get_device_name(0),
                    blocks=self.count,
                    peak_allocated_mib=round(torch.cuda.max_memory_allocated() / MIB, 2),
                    peak_reserved_mib=round(torch.cuda.max_memory_reserved() / MIB, 2),
                    minimum_free_mib=self.minimum,
                    cap_mib=self.cap,
                )
            ),
            file=sys.stderr,
            flush=True,
        )
