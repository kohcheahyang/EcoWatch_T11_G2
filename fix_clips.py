"""
fix_clips.py - make old recordings playable in the dashboard.

Recordings made WITHOUT imageio-ffmpeg installed use a format that web browsers cannot play
("No video with supported format and MIME type found"). This converts them to H.264.

Steps:
  1. pip install -r requirements.txt        (installs imageio-ffmpeg)
  2. python fix_clips.py
"""
import subprocess
import sys

import store

try:
    import imageio_ffmpeg
except ImportError:
    sys.exit("imageio-ffmpeg is not installed. Run:  pip install -r requirements.txt   then run this again.")

ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
clips = sorted(store.CLIP_DIR.glob("*.mp4")) if store.CLIP_DIR.exists() else []
if not clips:
    sys.exit("No recordings found in alerts/clips.")

fixed = ok = failed = 0
for clip in clips:
    info = subprocess.run([ffmpeg, "-i", str(clip)], capture_output=True, text=True).stderr
    if "Video: h264" in info:
        ok += 1
        continue
    tmp = clip.with_name(clip.stem + "_fixed.mp4")
    r = subprocess.run([ffmpeg, "-y", "-i", str(clip), "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "-an", str(tmp)],
                       capture_output=True, text=True)
    if r.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
        tmp.replace(clip)
        fixed += 1
        print("converted", clip.name)
    else:
        failed += 1
        print("FAILED", clip.name)
        tmp.unlink(missing_ok=True)

print(f"Done. Converted: {fixed} | already fine: {ok} | failed: {failed}")
