"""Deterministic intake of local files. Never modify a source in place."""

import io
import math
import re
import subprocess
import unicodedata
from pathlib import Path

import mutagen
from mutagen import id3
from mutagen.flac import FLAC
from mutagen.mp3 import MP3, BitrateMode
from mutagen.wave import WAVE
from PIL import Image, ImageOps, UnidentifiedImageError

from libsync.exchange import digest

FORMATS = {
    ".wav",
    ".wave",
    ".flac",
    ".mp3",
    ".aiff",
    ".aif",
    ".m4a",
    ".aac",
    ".ogg",
    ".opus",
    ".alac",
}
IMAGE_TYPES = {".jpeg", ".jpg", ".png", ".webp"}
FRAMES = {
    "artist": "TPE1",
    "title": "TIT2",
    "album": "TALB",
    "albumArtist": "TPE2",
    "genre": "TCON",
    "label": "TPUB",
    "year": "TDRC",
    "trackNumber": "TRCK",
    "disc": "TPOS",
    "isrc": "TSRC",
    "remixer": "TPE4",
    "composer": "TCOM",
    "mix": "TIT3",
}
ALIASES = {
    "artist": ("artist", "©ART"),
    "title": ("title", "©nam"),
    "album": ("album", "©alb"),
    "albumArtist": ("albumartist", "album artist", "aART"),
    "genre": ("genre", "©gen"),
    "label": ("label", "publisher", "organization"),
    "year": ("date", "year", "©day"),
    "trackNumber": ("tracknumber", "trkn"),
    "disc": ("discnumber", "disk"),
    "isrc": ("isrc",),
    "remixer": ("remixer",),
    "composer": ("composer", "©wrt"),
    "mix": ("version", "subtitle"),
}
MAX_IMAGE = 12 * 1024**2
MAX_SECONDS = 60 * 60 * 3
MAX_AUDIO = 1024**3


def clean(text):
    return " ".join(
        "".join(c if ord(c) >= 32 else " " for c in unicodedata.normalize("NFC", str(text))).split()
    )[:512]


def text_fields(audio):
    tags = getattr(audio, "tags", None) or {}
    result = {}
    for key, frame in FRAMES.items():
        for field in (frame, *ALIASES[key]):
            try:
                value = tags.get(field)
            except (KeyError, ValueError):
                continue
            if value:
                if isinstance(value, list):
                    value = value[0]
                if isinstance(value, tuple):
                    value = "/".join(str(n) for n in value if n)
                result[key] = clean(value)
                break
    return result


def proposed(name, fields):
    edits = fields.copy()
    stem = clean(Path(name).stem)
    stem = re.sub(r"^\s*\d{1,3}\s*[-_. ]\s*(?=\D)", "", stem)
    stem = re.sub(r"_+", " ", stem)
    parts = (
        re.split(r"\s+[-–—]\s+|(?<=[a-z])-(?=[a-z])", stem, maxsplit=1)
        if not fields.get("artist")
        else [stem]
    )
    if len(parts) == 2:
        # A common album download name is Artist - Album - 03 Title.
        release = re.fullmatch(r"(.+?) +[-–—] +(\d{1,3})[. -]+(.+)", parts[1])
        if release:
            edits.setdefault("album", clean(release[1]))
            edits.setdefault("trackNumber", release[2])
            parts[1] = release[3]
        edits.setdefault("artist", clean(parts[0]))
        if edits.get("title") == stem:
            edits.pop("title")
    edits.setdefault("title", clean(parts[-1]))
    if re.fullmatch(r"\d{4}[-/]\d\d([-/]\d\d)?", edits.get("year", "")):
        edits["year"] = edits["year"][:4]
    return edits


def artwork(data):
    if not data or len(data) > MAX_IMAGE:
        raise ValueError("Choose an image up to 12 MB")
    try:
        with Image.open(io.BytesIO(data), formats=["JPEG", "PNG", "WEBP"]) as im:
            if im.width * im.height > 25000000 or min(im.size) < 32:
                raise ValueError("Cover dimensions outside range")
            image = ImageOps.exif_transpose(im)
            image.thumbnail((1000, 1000), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            image.convert("RGB").save(out, "JPEG", quality=90, progressive=False)
            return out.getvalue()
    except (OSError, Image.DecompressionBombError, UnidentifiedImageError) as exc:
        raise ValueError("Unreadable cover image") from exc


def cover(audio):
    pics = getattr(audio, "pictures", None)
    tags = getattr(audio, "tags", None) or {}
    if not pics and hasattr(tags, "getall"):
        pics = tags.getall("APIC")
    if pics:
        return next((p for p in pics if p.type == 3), pics[0]).data
    if tags.get("covr"):
        return bytes(tags["covr"][0])
    return None


def _info(path):
    try:
        return mutagen.File(path)
    except (mutagen.MutagenError, OSError, ValueError, OverflowError) as exc:
        raise ValueError("Invalid audio header") from exc


def probe(path):
    audio = _info(path)
    if audio is None or not getattr(audio, "info", None):
        raise ValueError("Unsupported or damaged audio")
    info = audio.info
    length = info.length
    if not math.isfinite(length) or not 0 < length <= MAX_SECONDS:
        raise ValueError("Invalid duration or longer than three hours")
    rate = int(getattr(info, "bitrate", 0) or 0)
    passthrough = (
        isinstance(audio, MP3)
        and info.sample_rate in (44100, 48000)
        and info.channels == 2
        and 319000 <= rate <= 321000
        and info.bitrate_mode in (BitrateMode.CBR, BitrateMode.UNKNOWN)
    )
    return audio, dict(
        length=round(length, 3),
        bitrate=round(rate / 1000),
        sampleRate=info.sample_rate,
        channels=info.channels,
        copy=passthrough,
    )


def ffmpeg(path, *out):
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-xerror",
        "-n",
        "-protocol_whitelist",
        "file",
        "-format_whitelist",
        "wav,aiff,mp3,flac,ogg,aac,mov,mp4,m4a,3gp,3g2,mj2",
        "-threads",
        "1",
        "-i",
        str(path),
        "-map",
        "0:a:0",
        "-vn",
        "-sn",
        "-dn",
        *out,
    ]
    try:
        return subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            check=True,
            timeout=240,
        ).stdout
    except FileNotFoundError as exc:
        raise ValueError("FFmpeg is required for intake") from exc
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
        raise ValueError("Full audio decode or conversion failed") from exc


def _payload(path):
    value = ffmpeg(path, "-c:a", "copy", "-f", "hash", "-hash", "sha256", "-").strip()
    if not re.fullmatch(rb"SHA256=[a-f0-9]{64}", value):
        raise ValueError("Audio checksum failed")
    return value.decode()[7:]


def prepare(source, out, name, *, sibling=None):
    """Produce a verified preview copy. Originals stay outside the permanent blob store."""
    audio, info = probe(source)
    fields = text_fields(audio)
    warnings = []
    if not info["copy"] and (
        isinstance(audio, MP3) or Path(name).suffix.lower() in {".aac", ".opus", ".ogg", ".m4a"}
    ):
        warnings.append(
            "Re-encoding may reduce quality. A 320 kbps copy cannot restore missing audio."
        )
    if info["copy"]:
        import shutil

        with source.open("rb") as f, out.open("xb") as target:
            shutil.copyfileobj(f, target)
    else:
        ffmpeg(
            source,
            "-map_metadata",
            "-1",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "320k",
            "-ar",
            "44100",
            "-ac",
            "2",
            "-id3v2_version",
            "3",
            "-f",
            "mp3",
            str(out),
        )
    reused = False
    if sibling is not None and not info["copy"] and sibling.is_file() and not sibling.is_symlink():
        # A matching stem or duration alone cannot establish version identity.
        try:
            if probe(sibling)[1]["copy"] and _payload(sibling) == _payload(out):
                import shutil

                shutil.copyfile(sibling, out)
                reused = True
            else:
                warnings.append("Sibling MP3 differs. Using a fresh conversion.")
        except ValueError:
            warnings.append("Could not verify sibling MP3. Using a fresh conversion.")
    original_art = cover(audio)
    picture = None
    if original_art:
        try:
            picture = artwork(original_art)
        except ValueError:
            warnings.append("The original artwork could not be read.")
    _, target = probe(out)
    if not target["copy"] or abs(target["length"] - info["length"]) > max(
        0.2, info["length"] * 0.001
    ):
        raise ValueError("MP3 duration or quality verification failed")
    ffmpeg(out, "-f", "null", "-")
    return dict(
        source=info,
        losslessSource=isinstance(audio, WAVE | FLAC),
        reused=reused,
        original=fields,
        suggested=proposed(name, fields),
        warnings=warnings,
        target=target,
        audio=_payload(out),
        preview=digest(out),
    ), picture


def render(src, out, meta, fields, image, *, remove_art=False):
    import shutil

    if digest(src) != meta["preview"]:
        raise ValueError("Preview audio changed. Reinspect the source.")
    with src.open("rb") as f, out.open("xb") as target:
        shutil.copyfileobj(f, target)
    audio = MP3(out)
    if audio.tags is None:
        audio.add_tags()
    tags = audio.tags
    old = text_fields(audio)
    for key, frame in FRAMES.items():
        value = fields.get(key, "")
        if value == old.get(key, ""):
            continue
        tags.delall(frame)
        if value:
            tags.add(getattr(id3, frame)(encoding=3, text=[value]))
    if image:
        for pic in list(tags.getall("APIC")):
            if pic.type == 3 or pic.desc == "libsync front":
                del tags[pic.HashKey]
        tags.add(id3.APIC(encoding=3, mime="image/jpeg", type=3, desc="libsync front", data=image))
    elif remove_art:
        tags.delall("APIC")
    tags.save(out, v2_version=4 if meta["source"]["copy"] and tags.version[1] == 4 else 3)
    checked, info = probe(out)
    if not info["copy"] or _payload(out) != meta["audio"]:
        raise ValueError("The audio changed during tagging")
    saved = text_fields(checked)
    if any(saved.get(k, "") != fields.get(k, "") for k in FRAMES):
        raise ValueError("One or more ID3 values could not be verified")
    if image and cover(checked) != image:
        raise ValueError("Cover verification failed")
    if remove_art and cover(checked):
        raise ValueError("Cover removal failed")
    return digest(out)
