"""不初始化 CUDA 就能验证共享卡入口的拒绝路径。"""

import sys
from types import SimpleNamespace

import pytest

from posttrain import shared

UUID = "GPU-12345678-abcd-abcd-abcd-000000000000"


def test_cpu_default(monkeypatch):
    monkeypatch.delenv("LABMATE_SHARED_GPU_UUID", raising=False)
    budget = shared.Budget()
    assert budget.device == "cpu"
    with budget.work():
        budget.check()


@pytest.mark.parametrize("visible", ["", "0", "1", UUID + ",0"])
def test_reject_fallback(monkeypatch, visible):
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", visible)
    monkeypatch.setenv("LABMATE_SHARED_GPU_UUID", UUID)
    with pytest.raises(shared.Busy):
        shared.selected()


def test_check_target(monkeypatch):
    monkeypatch.setattr(shared, "query", lambda *_: f"2, {UUID}, 30000, 0")
    with pytest.raises(shared.Busy):
        shared.sample(UUID)
    monkeypatch.setattr(shared, "query", lambda *_: f"1, {UUID}, 26000, 0")
    assert shared.sample(UUID) == (26000, 0)


def test_thresholds():
    shared.check_idle(24576, 0)
    for free, util in [(24575, 0), (30000, 1)]:
        with pytest.raises(shared.Busy):
            shared.check_idle(free, util)
    shared.check_memory(23000, 2000, 25000)
    for sample in [(20479, 2000, 22000), (23000, 500, 25000)]:
        with pytest.raises(shared.Busy):
            shared.check_memory(*sample)


@pytest.fixture
def simulated_gpu(monkeypatch):
    """模拟设备和时钟，确保 CPU 上的 CI 也会执行限流与退让逻辑。"""
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", UUID)
    monkeypatch.setenv("LABMATE_SHARED_GPU_UUID", UUID)
    state = SimpleNamespace(clock=0, pids={"old"}, free=25000, utilization=0)

    def sleep(seconds):
        state.clock += seconds

    def limit(fraction, device):
        state.limit = (fraction, device)

    monkeypatch.setattr(shared, "time", SimpleNamespace(sleep=sleep, monotonic=lambda: state.clock))
    monkeypatch.setattr(shared, "sample", lambda _: (state.free, state.utilization))
    monkeypatch.setattr(shared, "clients", lambda _: state.pids.copy())
    cuda = SimpleNamespace(
        is_initialized=lambda: False,
        device_count=lambda: 1,
        get_device_properties=lambda _: SimpleNamespace(total_memory=46080 * shared.MIB),
        set_per_process_memory_fraction=limit,
        synchronize=lambda: None,
        mem_get_info=lambda: (state.free * shared.MIB, 46080 * shared.MIB),
        memory_reserved=lambda: 0,
    )
    fake = SimpleNamespace(cuda=cuda, empty=lambda *a, **kw: state.pids.add("self"))
    monkeypatch.setitem(sys.modules, "torch", fake)
    return state


def test_cooperative_yield(simulated_gpu):
    budget = shared.Budget()
    assert simulated_gpu.limit == (3072 / 46080, 0)
    assert simulated_gpu.clock == 3
    with budget.work():
        simulated_gpu.clock += 1
    assert simulated_gpu.clock == 8
    assert budget.count == 1


@pytest.mark.parametrize("signal", ["client", "compute", "memory"])
def test_stop_before_new_work(simulated_gpu, signal):
    budget = shared.Budget()
    if signal == "client":
        simulated_gpu.pids.add("new")
    elif signal == "compute":
        simulated_gpu.utilization = 1
    else:
        simulated_gpu.free -= 800
    simulated_gpu.clock += 11
    with pytest.raises(shared.Busy), budget.work():
        pytest.fail("检测到其他负载后不能提交新计算")
    assert budget.count == 0
