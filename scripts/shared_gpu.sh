#!/usr/bin/env bash
# 共享服务器的小模型入口。只在单个进程树中设置设备，不改变驱动或全局设置。
set -euo pipefail
umask 077
root=${LABMATE_ROOT:?请指定独立工程根目录}
cd "$root/current"
export PYTHONPATH="$PWD/src:$PWD" PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1
export TMPDIR="$root/tmp" XDG_CACHE_HOME="$root/cache" HF_HOME="$root/cache/hf"
export CUDA_CACHE_PATH="$root/cache/cuda" TORCH_HOME="$root/cache/torch" TRITON_CACHE_DIR="$root/cache/triton"
export HF_HUB_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1 TOKENIZERS_PARALLELISM=false
export OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=2
export CUBLAS_WORKSPACE_CONFIG=:4096:8
unset LABMATE_SHARED_GPU_UUID
export CUDA_VISIBLE_DEVICES=""
mode=${1:?请指定操作模式}
shift
case "$mode" in
    audit27) exec nice -n 18 "$root/env/gpu/bin/python" -m posttrain.qwen74 audit ;;
    probe27) py=gpu; mod=posttrain.qwen74; set -- probe ;;
    baseline27) py=agent; mod=labmate.training.baseline74 ;;
    prepare) exec nice -n 15 "$root/env/agent/bin/python" -m labmate.training.grounded "$@" ;;
    sft) py=gpu; mod=posttrain.branch ;;
    grpo) py=agent; mod=labmate.training.grpo ;;
    verify) py=agent; mod=labmate.training.verify72 ;;
    *) echo "不支持的运行方式" >&2; exit 2 ;;
esac
uuid=$(nvidia-smi -i 1 --query-gpu=uuid --format=csv,noheader)
[[ "$uuid" == GPU-* && "$uuid" == "${LABMATE_GPU1_UUID:?缺少已核验的 GPU 1 UUID}" ]] || exit 3
export LABMATE_SHARED_GPU_UUID="$uuid" CUDA_VISIBLE_DEVICES="$uuid"
exec flock -n "$root/tmp/gpu1.lock" nice -n 15 "$root/env/$py/bin/python" -m "$mod" "$@"
