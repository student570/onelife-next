"""Audio transcoder converting sounds/*.aiff -> WAV/OGG and preserving *.ogg music/sfx."""

from __future__ import annotations

import aifc  # pyright: ignore[reportDeprecated]
import shutil
import subprocess
import wave
from pathlib import Path

from onelife_schema.assets import SoundAsset


def _aiff_to_wav(src: Path, dst: Path) -> None:
    """Losslessly transcode uncompressed AIFF PCM to big-endian->little-endian WAV."""
    with aifc.open(str(src), "rb") as ain:  # type: ignore[attr-defined]
        nchannels: int = ain.getnchannels()
        sampwidth: int = ain.getsampwidth()
        framerate: int = ain.getframerate()
        nframes: int = ain.getnframes()
        raw_frames: bytes = ain.readframes(nframes)

    if sampwidth == 2:
        # AIFF is big-endian 16-bit PCM; WAV is little-endian 16-bit PCM
        buf = bytearray(raw_frames)
        buf[0::2], buf[1::2] = buf[1::2], buf[0::2]
        pcm = bytes(buf)
    elif sampwidth == 1:
        # AIFF 8-bit signed -> WAV 8-bit unsigned
        pcm = bytes((b + 128) & 0xFF for b in raw_frames)
    else:
        pcm = raw_frames

    with wave.open(str(dst), "wb") as wout:
        wout.setnchannels(nchannels)
        wout.setsampwidth(sampwidth)
        wout.setframerate(framerate)
        wout.writeframes(pcm)


def transcode_audio_assets(
    data_dir: Path,
    out_dir: Path,
    *,
    skip_transcode: bool = False,
) -> tuple[dict[int, SoundAsset], set[int]]:
    """Inventory and transcode sounds/* and copy music/*.ogg for Godot 4 runtime loading."""
    sounds_src = data_dir / "sounds"
    sounds_dst = out_dir / "audio" / "sounds"
    sounds_dst.mkdir(parents=True, exist_ok=True)

    ffmpeg_bin = shutil.which("ffmpeg")
    oggenc_bin = shutil.which("oggenc")

    sound_assets: dict[int, SoundAsset] = {}
    sound_ids_present: set[int] = set()

    for src in sorted(sounds_src.iterdir()):
        if src.suffix not in {".aiff", ".ogg"} or not src.stem.isdigit():
            continue
        sid = int(src.stem)
        sound_ids_present.add(sid)

        if src.suffix == ".ogg":
            rel = f"audio/sounds/{sid}.ogg"
            if not skip_transcode:
                shutil.copy2(src, out_dir / rel)
            sound_assets[sid] = SoundAsset(
                sound_id=sid, rel_path=rel, format="ogg", source_ext=".ogg"
            )
            continue

        if oggenc_bin is not None or ffmpeg_bin is not None:
            rel = f"audio/sounds/{sid}.ogg"
            if not skip_transcode:
                dst_ogg = out_dir / rel
                if oggenc_bin is not None:
                    subprocess.run(  # noqa: S603
                        [oggenc_bin, "-Q", "-q", "5", "-o", str(dst_ogg), str(src)],
                        check=True,
                    )
                elif ffmpeg_bin is not None:
                    subprocess.run(  # noqa: S603
                        [
                            ffmpeg_bin,
                            "-y",
                            "-v",
                            "error",
                            "-i",
                            str(src),
                            "-c:a",
                            "libvorbis",
                            "-q:a",
                            "5",
                            str(dst_ogg),
                        ],
                        check=True,
                    )
            sound_assets[sid] = SoundAsset(
                sound_id=sid, rel_path=rel, format="ogg", source_ext=".aiff"
            )
        else:
            rel = f"audio/sounds/{sid}.wav"
            if not skip_transcode:
                _aiff_to_wav(src, out_dir / rel)
            sound_assets[sid] = SoundAsset(
                sound_id=sid, rel_path=rel, format="wav", source_ext=".aiff"
            )

    music_src = data_dir / "music"
    music_dst = out_dir / "audio" / "music"
    if music_src.is_dir() and not skip_transcode:
        music_dst.mkdir(parents=True, exist_ok=True)
        for p in sorted(music_src.glob("*.ogg")):
            shutil.copy2(p, music_dst / p.name)

    return sound_assets, sound_ids_present
