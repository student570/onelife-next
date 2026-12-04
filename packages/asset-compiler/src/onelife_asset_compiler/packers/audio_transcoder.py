"""Audio transcoder converting sounds/*.aiff -> WAV/OGG and preserving *.ogg music/sfx."""

from __future__ import annotations

import math
import shutil
import struct
import subprocess
import sys
import wave
from pathlib import Path

from onelife_schema.assets import SoundAsset

from onelife_asset_compiler._overlay_helpers import collect_music_sources

_VALID_ENCODERS: frozenset[str] = frozenset({"auto", "oggenc", "ffmpeg", "wav"})
_TRANSCODE_TIMEOUT_SEC = 60


def _decode_ieee_extended_80(raw: bytes) -> float:
    """Decode 80-bit big-endian IEEE 754 extended float (AIFF sample rate)."""
    if len(raw) != 10:
        raise ValueError(f"Expected 10-byte IEEE extended float, got {len(raw)} bytes")
    expon, hi_mant, lo_mant = struct.unpack(">HII", raw)
    sign = -1.0 if (expon & 0x8000) else 1.0
    expon &= 0x7FFF
    if expon == 0 and hi_mant == 0 and lo_mant == 0:
        return 0.0
    if expon == 0x7FFF:
        raise ValueError("Non-finite sample rate in AIFF COMM chunk")
    expon -= 16383
    val = math.ldexp(float(hi_mant), expon - 31) + math.ldexp(float(lo_mant), expon - 63)
    return sign * val


def _parse_aiff_pcm(src: Path) -> tuple[int, int, int, bytes, bytes]:
    """Parse AIFF/AIFC using pure stdlib struct (Python 3.13+ compatible).

    Returns (nchannels, sampwidth, framerate, raw_frames, compression_type).
    """
    data = src.read_bytes()
    if len(data) < 12 or data[:4] != b"FORM":
        raise ValueError(f"Invalid AIFF header in {src.name}")
    form_type = data[8:12]
    if form_type not in (b"AIFF", b"AIFC"):
        raise ValueError(f"Unsupported IFF form {form_type!r} in {src.name}")

    nchannels = 0
    nframes = 0
    sampwidth = 0
    framerate = 0
    comp_type = b"NONE"
    raw_frames: bytes | None = None
    found_comm = False

    pos = 12
    end = len(data)
    while pos + 8 <= end:
        chunk_id = data[pos : pos + 4]
        (chunk_size,) = struct.unpack_from(">I", data, pos + 4)
        chunk_start = pos + 8
        chunk_end = chunk_start + chunk_size
        if chunk_end > end:
            raise ValueError(f"Truncated AIFF chunk {chunk_id!r} in {src.name}")

        if chunk_id == b"COMM":
            if chunk_size < 18:
                raise ValueError(f"Truncated COMM chunk ({chunk_size}B) in {src.name}")
            nchannels, nframes, sample_bits = struct.unpack_from(">hIh", data, chunk_start)
            rate_f = _decode_ieee_extended_80(data[chunk_start + 8 : chunk_start + 18])
            framerate = round(rate_f)
            sampwidth = (sample_bits + 7) // 8
            if form_type == b"AIFC" and chunk_size >= 22:
                comp_type = data[chunk_start + 18 : chunk_start + 22]
            found_comm = True
        elif chunk_id == b"SSND":
            if chunk_size < 8:
                raise ValueError(f"Truncated SSND chunk ({chunk_size}B) in {src.name}")
            offset, _block_size = struct.unpack_from(">II", data, chunk_start)
            pcm_start = chunk_start + 8 + offset
            if pcm_start > chunk_end:
                raise ValueError(f"Invalid SSND offset {offset} in {src.name}")
            raw_frames = data[pcm_start:chunk_end]

        pos = chunk_end + (chunk_size & 1)

    if not found_comm or raw_frames is None:
        raise ValueError(f"AIFF file {src.name} missing required COMM or SSND chunk")
    if comp_type not in (b"NONE", b"sowt"):
        raise ValueError(f"Unsupported AIFC compression {comp_type!r} in {src.name}")
    if nchannels <= 0 or framerate <= 0 or sampwidth not in (1, 2, 3, 4):
        raise ValueError(
            f"Unsupported AIFF PCM parameters in {src.name}: "
            f"channels={nchannels}, sampwidth={sampwidth}, rate={framerate}"
        )

    expected_bytes = nframes * nchannels * sampwidth
    if expected_bytes > 0 and len(raw_frames) > expected_bytes:
        raw_frames = raw_frames[:expected_bytes]

    return nchannels, sampwidth, framerate, raw_frames, comp_type


def _convert_pcm_endianness(raw_frames: bytes, sampwidth: int, comp_type: bytes) -> bytes:
    """Convert AIFF PCM (1/2/3/4 byte big-endian or sowt) into WAV PCM."""
    if sampwidth == 1:
        # AIFF 8-bit signed -> WAV 8-bit unsigned
        return bytes((b + 128) & 0xFF for b in raw_frames)
    if comp_type == b"sowt":
        return raw_frames
    if len(raw_frames) % sampwidth != 0:
        raise ValueError(
            f"PCM payload length {len(raw_frames)} is not a multiple of sampwidth={sampwidth}"
        )
    buf = bytearray(raw_frames)
    if sampwidth == 2:
        buf[0::2], buf[1::2] = buf[1::2], buf[0::2]
    elif sampwidth == 3:
        buf[0::3], buf[2::3] = buf[2::3], buf[0::3]
    elif sampwidth == 4:
        buf[0::4], buf[1::4], buf[2::4], buf[3::4] = (
            buf[3::4],
            buf[2::4],
            buf[1::4],
            buf[0::4],
        )
    else:
        raise ValueError(f"Unsupported sample width: {sampwidth}")
    return bytes(buf)


def _aiff_to_wav(src: Path, dst: Path) -> None:
    """Losslessly transcode uncompressed AIFF/AIFC PCM to little-endian WAV."""
    nchannels, sampwidth, framerate, raw_frames, comp_type = _parse_aiff_pcm(src)
    pcm = _convert_pcm_endianness(raw_frames, sampwidth, comp_type)

    with wave.open(str(dst), "wb") as wout:
        wout.setnchannels(nchannels)
        wout.setsampwidth(sampwidth)
        wout.setframerate(framerate)
        wout.writeframes(pcm)


def _scan_sound_sources(data_dir: Path) -> dict[int, Path]:
    sounds_src = data_dir / "sounds"
    if not sounds_src.is_dir():
        raise FileNotFoundError(f"Sounds directory not found: {sounds_src}")

    sources: dict[int, Path] = {}
    for src in sorted(sounds_src.iterdir()):
        if not src.is_file():
            continue
        if src.suffix not in {".aiff", ".ogg"} or not src.stem.isdigit():
            continue
        sid = int(src.stem)
        if sid in sources:
            raise ValueError(
                f"Conflicting sound files for id {sid}: {sources[sid].name} and {src.name}"
            )
        sources[sid] = src
    return sources


def inventory_sound_ids(data_dir: Path) -> set[int]:
    """Read-only inventory of numeric sound IDs under `data_dir/sounds`."""
    return set(_scan_sound_sources(data_dir))


def _resolve_encoder(audio_encoder: str) -> tuple[str, str | None]:
    if audio_encoder not in _VALID_ENCODERS:
        raise ValueError(
            f"Unsupported audio_encoder {audio_encoder!r}; "
            f"expected one of {sorted(_VALID_ENCODERS)}"
        )
    if audio_encoder == "wav":
        return "wav", None
    if audio_encoder == "oggenc":
        oggenc_bin = shutil.which("oggenc")
        if oggenc_bin is None:
            raise FileNotFoundError("Requested audio encoder 'oggenc' not found in PATH")
        return "oggenc", oggenc_bin
    if audio_encoder == "ffmpeg":
        ffmpeg_bin = shutil.which("ffmpeg")
        if ffmpeg_bin is None:
            raise FileNotFoundError("Requested audio encoder 'ffmpeg' not found in PATH")
        return "ffmpeg", ffmpeg_bin

    oggenc_bin = shutil.which("oggenc")
    if oggenc_bin is not None:
        return "oggenc", oggenc_bin
    ffmpeg_bin = shutil.which("ffmpeg")
    if ffmpeg_bin is not None:
        return "ffmpeg", ffmpeg_bin
    return "wav", None


def transcode_audio_assets(
    data_dir: Path,
    out_dir: Path,
    *,
    skip_transcode: bool = False,
    audio_encoder: str = "auto",
    art_overlay_dir: Path | None = None,
) -> tuple[dict[int, SoundAsset], set[int], dict[str, str]]:
    """Inventory and transcode sounds/* and copy music/*.ogg for Godot 4 runtime loading."""
    sources = _scan_sound_sources(data_dir)
    encoder_kind, encoder_bin = _resolve_encoder(audio_encoder)

    if not skip_transcode:
        sounds_dst = out_dir / "audio" / "sounds"
        sounds_dst.mkdir(parents=True, exist_ok=True)

    sound_assets: dict[int, SoundAsset] = {}
    sound_ids_present: set[int] = set(sources)

    for sid in sorted(sources):
        src = sources[sid]
        if src.suffix == ".ogg":
            rel = f"audio/sounds/{sid}.ogg"
            if not skip_transcode:
                shutil.copyfile(src, out_dir / rel)
            sound_assets[sid] = SoundAsset(
                sound_id=sid, rel_path=rel, format="ogg", source_ext=".ogg"
            )
            continue

        if encoder_kind in {"oggenc", "ffmpeg"} and encoder_bin is not None:
            rel = f"audio/sounds/{sid}.ogg"
            if not skip_transcode:
                dst_ogg = out_dir / rel
                if encoder_kind == "oggenc":
                    cmd = [
                        encoder_bin,
                        "-Q",
                        "-q",
                        "5",
                        "--serial",
                        str(sid),
                        "-o",
                        str(dst_ogg),
                        "--",
                        str(src),
                    ]
                else:
                    cmd = [
                        encoder_bin,
                        "-y",
                        "-v",
                        "error",
                        "-i",
                        str(src),
                        "-map_metadata",
                        "-1",
                        "-bitexact",
                        "-c:a",
                        "libvorbis",
                        "-q:a",
                        "5",
                        str(dst_ogg),
                    ]
                proc = subprocess.run(  # noqa: S603
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=_TRANSCODE_TIMEOUT_SEC,
                )
                if proc.returncode != 0:
                    raise RuntimeError(
                        f"{encoder_kind} failed on {src.name} (rc={proc.returncode}): "
                        f"{proc.stderr.strip()}"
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

    music_assets: dict[str, str] = {}
    music_sources, has_music_dir = collect_music_sources(data_dir, art_overlay_dir=art_overlay_dir)
    music_dst = out_dir / "audio" / "music"
    if music_sources and not skip_transcode:
        music_dst.mkdir(parents=True, exist_ok=True)
    for stem, src_path in music_sources.items():
        rel = f"audio/music/{src_path.name}"
        if not skip_transcode:
            shutil.copyfile(src_path, music_dst / src_path.name)
        music_assets[stem] = rel

    if not has_music_dir:
        print(
            f"[WARN] Music directory not found ({data_dir / 'music'}); "
            "compiled bundle will have 0 music tracks.",
            file=sys.stderr,
        )
    elif not music_assets:
        print(
            f"[WARN] No *.ogg music tracks found in {data_dir / 'music'}; "
            "compiled bundle will have 0 music tracks.",
            file=sys.stderr,
        )

    return sound_assets, sound_ids_present, music_assets
