"""PyAV 在内存内解码。按显示时间采样，区分视觉变化、曝光变化与实际事件。"""

import io
from itertools import islice

from PIL import ImageChops, ImageStat

VIDEO_FORMATS = {".mp4": "mov", ".mov": "mov", ".avi": "avi", ".mkv": "matroska"}


def sample_video(raw, ext, interval=0.5, mode="hybrid", limit=12):
    """每半秒采样或检测到场景变化时取帧。相邻近似帧合并，保留重复持续时间。"""
    import av

    if (
        ext not in VIDEO_FORMATS
        or mode not in {"hybrid", "interval", "scene"}
        or not 0.05 <= interval <= 60
        or not 1 <= limit <= 12
    ):
        raise ValueError("无效视频采样参数")
    options = {"protocol_whitelist": "pipe"}
    if VIDEO_FORMATS[ext] == "mov":
        options.update(enable_drefs="0", use_absolute_path="0")
    frames = []
    images = []
    with av.open(io.BytesIO(raw), format=VIDEO_FORMATS[ext], options=options) as movie:
        stream = movie.streams.video[0]
        if not 0 < stream.width * stream.height <= 10_000_000:
            raise ValueError("视频尺寸超限")
        stream.thread_count = 2
        report = {
            "fps": float(stream.average_rate) if stream.average_rate else None,
            "duration_s": float(stream.duration * stream.time_base)
            if stream.duration is not None
            else None,
            "codec": stream.codec_context.name,
            "width": stream.width,
            "height": stream.height,
            "interval_s": interval,
            "mode": mode,
            "truncated": False,
            "timestamps_valid": True,
            "frames": frames,
            "period_s": None,
            "decoded": 0,
            "events": [],
        }
        anchor = None
        previous = None
        next_sample = None
        # 时间戳缺失或倒序时只按原解码顺序保留场景，不插值推测周期。
        for frame in islice(movie.decode(stream), 1201):
            if report["decoded"] >= 1200 or len(frames) >= limit:
                report["truncated"] = True
                break
            report["decoded"] += 1
            if frame.width * frame.height > 10_000_000:
                raise ValueError("视频帧超限")
            t = round(float(frame.time), 6) if frame.time is not None else None
            if t is None or (previous is not None and t <= previous):
                report["timestamps_valid"] = False
            previous = t
            if t is not None:
                report["last_time_s"] = t
            due = t is not None and (next_sample is None or t >= next_sample)
            if due:
                next_sample = t + interval
            if mode == "interval" and frames and not due:
                continue
            small = frame.reformat(width=96, height=64, format="rgb24").to_image()
            diff = None
            if anchor is not None:
                delta = ImageChops.difference(small, anchor)
                diff = round(sum(ImageStat.Stat(delta).mean) / (3 * 255), 4)
            scene = diff is not None and diff >= 0.10
            if frames and not (mode != "interval" and scene or mode != "scene" and due):
                continue
            if diff is not None and diff < 0.01:
                frames[-1]["similar_until_s"] = t
                continue
            desc = {
                "index": len(frames),
                "time_s": t,
                "difference": diff,
                "scene_change": scene,
                "brightness": round(ImageStat.Stat(small.convert("L")).mean[0], 1),
            }
            if scene:
                report["events"].append(
                    {
                        "time_s": t,
                        "change": "画面变亮"
                        if desc["brightness"] > frames[-1]["brightness"] + 5
                        else "画面变暗"
                        if desc["brightness"] < frames[-1]["brightness"] - 5
                        else "色彩或构图改变",
                    }
                )
            anchor = small
            frames.append(desc)
            full = frame.to_image()
            full.thumbnail((1280, 1280))
            with io.BytesIO() as buf:
                full.save(buf, format="JPEG", quality=90)
                images.append(buf.getvalue())
    report["summary"] = (
        f"检查 {report['decoded']} 帧，保留 {len(frames)} 帧，检测到 {len(report['events'])} 次较大画面变化。"
    )
    report["warning"] = (
        "仅描述采样画面。曝光、运动、采样遗漏均可造成误差，无法据此确认 LED 闪烁周期。"
    )
    if report["truncated"]:
        report["warning"] += "已达到采样上限，未完整检查后续视频。"
    if not report["timestamps_valid"]:
        report["warning"] += "源时间戳缺失或异常，请核对原片。"
    return report, images


def video_assets(raw, ext):
    summary, images = sample_video(raw, ext)
    for frame, data in zip(summary["frames"], images, strict=True):
        stamp = frame["time_s"]
        name = f"采样帧{frame['index'] + 1} · " + ("时间未知" if stamp is None else f"{stamp:.3f}s")
        meta = {
            **frame,
            **{
                k: summary[k]
                for k in (
                    "fps",
                    "duration_s",
                    "width",
                    "height",
                    "codec",
                    "truncated",
                    "timestamps_valid",
                )
            },
        }
        yield name, meta, data
