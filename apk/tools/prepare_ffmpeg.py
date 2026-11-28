"""Rebuild FFmpeg's arm64 WebP libraries with ELF alignment for 16 KiB Android."""

import argparse
import hashlib
from io import BytesIO
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
from tempfile import NamedTemporaryFile, TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile


APK_DIR = Path(__file__).resolve().parents[1]
NDK_REVISION = "28.2.13676358"
FFMPEG_URL = (
    "https://repo.maven.apache.org/maven2/io/github/junkfood02/youtubedl-android/"
    "ffmpeg/0.18.1/ffmpeg-0.18.1.aar"
)
FFMPEG_SHA256 = "0a87ffa6cf912b0fe76c1a99b9107f543ee2f247935fae2c71f0822eb7bc5f49"
WEBP_URL = "https://codeload.github.com/webmproject/libwebp/tar.gz/refs/tags/v1.6.0"
WEBP_SHA256 = "93a852c2b3efafee3723efd4636de855b46f9fe1efddd607e1f42f60fc8f2136"
ARM64_DIR = "jni/arm64-v8a/"
FFMPEG_ARCHIVE = ARM64_DIR + "libffmpeg.zip.so"
WEBP_LIBRARIES = ("libsharpyuv.so", "libwebp.so", "libwebpdecoder.so", "libwebpdemux.so", "libwebpmux.so")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verified_download(url, sha256, path):
    if path.is_file() and digest(path) == sha256:
        return
    print(f"Downloading {url}", flush=True)
    staging = NamedTemporaryFile(dir=path.parent, prefix=path.name, suffix=".part", delete=False)
    temporary = Path(staging.name)
    try:
        with staging as output, urlopen(url, timeout=60) as response:
            shutil.copyfileobj(response, output)
        if digest(temporary) != sha256:
            raise ValueError(f"SHA-256 mismatch for {url}")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def find_readelf(ndk):
    source_properties = dict(
        pair.strip().split(" = ", 1)
        for pair in (ndk / "source.properties").read_text().splitlines()
        if " = " in pair
    )
    if source_properties.get("Pkg.Revision") != NDK_REVISION:
        raise ValueError(f"Use Android NDK r28c ({NDK_REVISION}).")
    for tool in (ndk / "toolchains/llvm/prebuilt").glob("*/bin/llvm-readelf*"):
        if tool.is_file() and os.access(tool, os.X_OK):
            return tool
    raise ValueError(f"Cannot find llvm-readelf in {ndk}.")


def elf_report(readelf, option, library):
    return subprocess.check_output([readelf, "--wide", option, library], text=True)


def exported_symbols(readelf, library):
    symbols = set()
    for line in elf_report(readelf, "--dyn-syms", library).splitlines():
        fields = line.split()
        if len(fields) >= 8 and fields[4] in {"GLOBAL", "WEAK"} and fields[6] != "UND":
            symbols.add(fields[7])
    return symbols


def verify_alignment(readelf, library):
    load_segments = [
        line.split()
        for line in elf_report(readelf, "--program-headers", library).splitlines()
        if line.lstrip().startswith("LOAD ")
    ]
    if not load_segments:
        raise ValueError(f"No ELF load segments found in {library.name}.")
    for segment in load_segments:
        offset, virtual_address = (int(field, 0) for field in segment[1:3])
        alignment = int(segment[-1], 0)
        if alignment < 16384 or (virtual_address - offset) % 16384:
            raise ValueError(f"{library.name} has an ELF segment incompatible with 16 KiB pages.")


def build_webp(cmake, ndk, source, work, jobs):
    with tarfile.open(source, "r:gz") as archive:
        archive.extractall(work, filter="data")
    build = work / "webp-build"
    install = work / "webp-install"
    tools_to_disable = (
        "ANIM_UTILS", "CWEBP", "DWEBP", "GIF2WEBP", "IMG2WEBP",
        "VWEBP", "WEBPINFO", "WEBPMUX", "EXTRAS",
    )
    subprocess.run(
        [
            cmake, "-S", work / "libwebp-1.6.0", "-B", build,
            f"-DCMAKE_TOOLCHAIN_FILE={ndk / 'build/cmake/android.toolchain.cmake'}",
            "-DANDROID_ABI=arm64-v8a", "-DANDROID_PLATFORM=24", "-DANDROID_STL=none",
            "-DCMAKE_BUILD_TYPE=Release", "-DBUILD_SHARED_LIBS=ON",
            "-DCMAKE_C_FLAGS_RELEASE=-O3 -DNDEBUG -g0",
            "-DWEBP_BUILD_LIBWEBPMUX=ON",
            *(f"-DWEBP_BUILD_{name}=OFF" for name in tools_to_disable),
        ],
        check=True,
    )
    subprocess.run([cmake, "--build", build, "--parallel", str(jobs)], check=True)
    subprocess.run([cmake, "--install", build, "--prefix", install, "--strip"], check=True)
    return install / "lib"


def patch_runtime(archive_bytes, replacement_dir, work, readelf):
    patched = BytesIO()
    with ZipFile(BytesIO(archive_bytes)) as upstream, ZipFile(patched, "w") as output:
        replacements = {f"usr/lib/{name}": replacement_dir / name for name in WEBP_LIBRARIES}
        if replacements.keys() - set(upstream.namelist()):
            raise ValueError("Upstream FFmpeg archive is missing expected WebP libraries.")

        original = work / "original.so"
        for entry in upstream.infolist():
            content = upstream.read(entry)
            if replacement := replacements.get(entry.filename):
                original.write_bytes(content)
                missing = exported_symbols(readelf, original) - exported_symbols(readelf, replacement)
                if missing:
                    raise ValueError(f"{replacement.name} lost exports: {', '.join(sorted(missing))}")
                report = elf_report(readelf, "--dynamic", replacement)
                if not any("SONAME" in line and f"[{replacement.name}]" in line for line in report.splitlines()):
                    raise ValueError(f"{replacement.name} must retain its original ELF SONAME.")
                verify_alignment(readelf, replacement)
                content = replacement.read_bytes()
            elif content.startswith(b"\x7fELF"):
                original.write_bytes(content)
                verify_alignment(readelf, original)
            output.writestr(entry, content)
    return patched.getvalue()


def patch_aar(source, destination, libraries, work, readelf):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=destination.parent, suffix=".aar.part", delete=False) as staging:
        temporary = Path(staging.name)
    try:
        with ZipFile(source) as upstream, ZipFile(temporary, "w") as output:
            if FFMPEG_ARCHIVE not in upstream.namelist():
                raise ValueError("Upstream AAR is missing the arm64 FFmpeg archive.")
            for entry in upstream.infolist():
                content = upstream.read(entry)
                if entry.filename == FFMPEG_ARCHIVE:
                    content = patch_runtime(content, libraries, work, readelf)
                elif entry.filename.startswith(ARM64_DIR) and content.startswith(b"\x7fELF"):
                    original = work / "original.so"
                    original.write_bytes(content)
                    verify_alignment(readelf, original)
                output.writestr(entry, content)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ndk", type=Path, required=True, help=f"installed Android NDK {NDK_REVISION}")
    parser.add_argument("--cmake", default="cmake", help="CMake executable")
    parser.add_argument("--cache-dir", type=Path, default=APK_DIR / "build/native/downloads")
    parser.add_argument("--output", type=Path, default=APK_DIR / "build/native/ffmpeg-0.18.1-16k.aar")
    parser.add_argument("--jobs", type=int, default=min(8, os.cpu_count() or 1))
    options = parser.parse_args()
    ndk = options.ndk.resolve()
    output = options.output.resolve()
    readelf = find_readelf(ndk)
    options.cache_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg = options.cache_dir / "ffmpeg-0.18.1.aar"
    webp = options.cache_dir / "webp-1.6.0-source.tar.gz"
    if output == ffmpeg.resolve():
        parser.error("The output must be separate from the cached upstream artifact.")
    verified_download(FFMPEG_URL, FFMPEG_SHA256, ffmpeg)
    verified_download(WEBP_URL, WEBP_SHA256, webp)
    with TemporaryDirectory(prefix="clippocket-webp-") as directory:
        work = Path(directory)
        libraries = build_webp(options.cmake, ndk, webp, work, options.jobs)
        patch_aar(ffmpeg, output, libraries, work, readelf)
    print(f"{digest(output)}  {output}")


if __name__ == "__main__":
    main()
