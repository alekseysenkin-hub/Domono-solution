"""Compare frame-sampling settings: frames kept and decode speed.

    uv run python scripts/frame_sampling_experiment.py [--work DIR] [--long-minutes 20] [video ...]

Generates synthetic clips with ffmpeg lavfi (static scene with sensor noise and one brief
event, constant motion, hard cuts, a long 1080p30 clip for speed), runs every configuration
over them in 10-minute parts and prints a table. Frames are left in DIR for inspection.
"""

import argparse
import os
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

from app.media import FrameSampling, probe, sample_frames

PART_S = 600


def ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


def make_clips(work: Path, long_minutes: int) -> dict[str, Path]:
    clips = work / "clips"
    clips.mkdir(parents=True, exist_ok=True)
    enc = ["-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-g", "30"]
    out = {}

    p = out["static+event"] = clips / "static_event.mp4"
    if not p.exists():  # 3 min of a still, noisy scene; something moves for 4 s at 1:30
        ffmpeg(
            "-f", "lavfi", "-i", "color=c=0x606870:s=1280x720:r=30:d=180",
            "-f", "lavfi", "-i", "testsrc2=s=320x240:r=30:d=180",
            "-filter_complex",
            "[0][1]overlay=x=200:y=200:enable='between(t,90,94)',noise=alls=10:allf=t",
            *enc, str(p),
        )  # fmt: skip

    p = out["motion"] = clips / "motion.mp4"
    if not p.exists():  # 3 min, the whole picture keeps moving (like a walking camera)
        ffmpeg(
            "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=30:d=180",
            "-vf", "noise=alls=6:allf=t", *enc, str(p),
        )  # fmt: skip

    p = out["pan"] = clips / "pan.mp4"
    if not p.exists():  # 2 min of a slow sweeping, shaking camera over a textured scene
        ffmpeg(
            "-f", "lavfi", "-i", "testsrc2=s=2560x1440:r=30:d=120",
            "-vf", "crop=1280:720:x='640+600*sin(t/7)':y='360+40*sin(t*3)',noise=alls=6:allf=t",
            *enc, str(p),
        )  # fmt: skip

    p = out["cuts"] = clips / "cuts.mp4"
    if not p.exists():  # still shots that change every 7 s
        srcs = ["smptehdbars", "rgbtestsrc", "testsrc", "color", "pal75bars", "yuvtestsrc"]
        inputs = []
        for s in srcs:
            extra = ":c=navy" if s == "color" else ""
            inputs += ["-f", "lavfi", "-i", f"{s}=s=1280x720:r=30:d=7{extra}"]
        chain = "".join(f"[{i}]" for i in range(len(srcs)))
        ffmpeg(*inputs, "-filter_complex", f"{chain}concat=n={len(srcs)}", *enc, str(p))

    p = out[f"long {long_minutes}m 1080p"] = clips / f"long_{long_minutes}m.mp4"
    if not p.exists():
        ffmpeg(
            "-f", "lavfi", "-i", f"testsrc2=s=1920x1080:r=30:d={long_minutes * 60}",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-g", "30",
            str(p),
        )  # fmt: skip
    return out


def run(video: Path, out_dir: Path, sampling: FrameSampling, workers: int):
    duration = probe(video).duration_s
    starts = [float(s) for s in range(0, int(duration + 0.999), PART_S)]
    shutil.rmtree(out_dir, ignore_errors=True)
    t0 = time.perf_counter()
    with ThreadPoolExecutor(workers) as pool:
        parts = pool.map(
            lambda i_s: sample_frames(
                video, out_dir, f"p{i_s[0]:02d}", i_s[1], min(PART_S, duration - i_s[1]),
                sampling, lambda _f: True,
            ),
            enumerate(starts),
        )  # fmt: skip
        frames = [f for part in parts for f in part or []]
    return duration, frames, time.perf_counter() - t0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", type=Path, default=Path("build/frame-experiment"))
    ap.add_argument("--long-minutes", type=int, default=20)
    ap.add_argument("videos", nargs="*", type=Path)
    args = ap.parse_args()

    clips = make_clips(args.work, args.long_minutes)
    clips.update({v.name: v for v in args.videos})
    base = FrameSampling()
    workers = min(4, max(1, (os.cpu_count() or 2) // 2))
    configs = {
        "default": (base, workers),
        "strict (hi x2)": (replace(base, still_hi=base.still_hi * 2), workers),
        "loose (hi /2)": (replace(base, still_hi=base.still_hi // 2), workers),
        "fps=1": (replace(base, fps=1), workers),
        "keyframes only": (replace(base, keyframes_only=True), workers),
        "sequential": (base, 1),
    }
    print(f"{'clip':<20} {'config':<16} {'frames':>6} {'every':>7} {'speed':>8} {'4h est':>8}")
    for clip, path in clips.items():
        for name, (sampling, n) in configs.items():
            if name == "sequential" and not clip.startswith("long"):
                continue
            slug = name.replace("=", "").replace(" ", "_").replace("/", "")
            out = args.work / "frames" / f"{path.stem}__{slug}"
            duration, frames, secs = run(path, out, sampling, n)
            every = duration / max(len(frames), 1)
            speed = duration / secs
            print(
                f"{clip:<20} {name:<16} {len(frames):>6} {every:>6.1f}s {speed:>7.0f}x "
                f"{4 * 3600 / speed / 60:>6.1f}m"
            )
            times = ", ".join(f"{f.time_s:.1f}" for f in frames[:12])
            print(f"{'':<20} times: {times}{' ...' if len(frames) > 12 else ''}")


if __name__ == "__main__":
    main()
