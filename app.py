from contextlib import ExitStack
from importlib.util import find_spec
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore
from time import monotonic
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from flask import Flask, jsonify, redirect, request, send_file, send_from_directory
from waitress import serve


ROOT = Path(__file__).resolve().parent
MAX_FILE_SIZE = 64 * 1024 * 1024
MAX_JOB_SIZE = 3 * MAX_FILE_SIZE
MAX_DURATION = 300
TIMEOUT = 150
MAX_REQUEST_SIZE = 8 * 1024
DOWNLOAD_SLOTS = BoundedSemaphore(2)
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
TIKTOK_VIDEO = re.compile(r"/(?:@[A-Za-z0-9_.-]{1,64}|share)/video/[0-9]{8,24}")
TIKTOK_CODE = re.compile(r"[A-Za-z0-9_]{3,32}")
YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com"}
TIKTOK_HOSTS = {"tiktok.com", "www.tiktok.com", "m.tiktok.com"}
TIKTOK_SHORT_HOSTS = {"vm.tiktok.com", "vt.tiktok.com"}
REDIRECT_CODES = {301, 302, 303, 307, 308}
MEDIA_TYPES = {"mp4": "video/mp4", "mp3": "audio/mpeg"}
LINK_ERROR = "Paste a public YouTube video or TikTok video link."
TIKTOK_SHARE_ERROR = "This TikTok share link could not be opened. Try copying the direct video link."
SIZE_ERROR = "This file is larger than the 64 MB download limit."
TIMEOUT_ERROR = "This download took too long. Try a shorter video or try again later."

app = Flask(__name__, static_folder=str(ROOT / "static"))
app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_SIZE


class DownloadError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def validate_url(url):
    if not isinstance(url, str) or len(url) > 2048:
        raise DownloadError(LINK_ERROR)

    url = url.strip()
    if any(ord(char) <= 32 or ord(char) == 127 for char in url):
        raise DownloadError(LINK_ERROR)

    try:
        parsed = urlsplit(url)
    except ValueError as error:
        raise DownloadError(LINK_ERROR) from error
    if parsed.scheme not in {"https", "http"} or parsed.netloc.lower() != parsed.hostname:
        raise DownloadError(LINK_ERROR)

    host = parsed.hostname
    path = parsed.path.removesuffix("/")
    if host in YOUTUBE_HOSTS or host == "youtu.be":
        video_id = ""
        if host == "youtu.be":
            video_id = path.removeprefix("/")
        elif path.startswith("/shorts/"):
            video_id = path.removeprefix("/shorts/")
        elif path == "/watch":
            values = parse_qs(parsed.query, keep_blank_values=True).get("v", [])
            if len(values) == 1:
                video_id = values[0]
        if VIDEO_ID.fullmatch(video_id):
            return f"https://www.youtube.com/watch?v={video_id}"

    if host in TIKTOK_HOSTS:
        if TIKTOK_VIDEO.fullmatch(path):
            return f"https://www.tiktok.com{path}"
        if path.startswith("/t/") and TIKTOK_CODE.fullmatch(path.removeprefix("/t/")):
            return f"https://www.tiktok.com{path}/"
    if host in TIKTOK_SHORT_HOSTS and TIKTOK_CODE.fullmatch(path.removeprefix("/")):
        return f"https://{host}{path}/"

    raise DownloadError(LINK_ERROR)


def resolve_tiktok_link(url, deadline):
    opener = build_opener(NoRedirect())
    for _ in range(3):
        parsed = urlsplit(url)
        if parsed.hostname in TIKTOK_HOSTS and TIKTOK_VIDEO.fullmatch(parsed.path):
            return url
        timeout = min(10, deadline - monotonic())
        if timeout <= 0:
            raise DownloadError(TIMEOUT_ERROR, 504)
        req = Request(url, method="HEAD", headers={"User-Agent": "ClipPocket/1.0"})
        try:
            with opener.open(req, timeout=timeout):
                raise DownloadError(TIKTOK_SHARE_ERROR, 422)
        except HTTPError as error:
            location = error.headers.get("Location") if error.code in REDIRECT_CODES else None
            error.close()
            if not location:
                raise DownloadError(TIKTOK_SHARE_ERROR, 422) from error
        except (URLError, TimeoutError, OSError) as error:
            raise DownloadError("TikTok could not be reached from this server.", 502) from error
        try:
            url = validate_url(urljoin(url, location))
        except (DownloadError, ValueError) as error:
            raise DownloadError(TIKTOK_SHARE_ERROR, 422) from error
        if urlsplit(url).hostname not in TIKTOK_HOSTS | TIKTOK_SHORT_HOSTS:
            raise DownloadError(TIKTOK_SHARE_ERROR, 422)
        if TIKTOK_VIDEO.fullmatch(urlsplit(url).path):
            return url
    raise DownloadError(TIKTOK_SHARE_ERROR, 422)


def job_size(directory):
    total = 0
    for path in directory.iterdir():
        try:
            total += path.stat().st_size
        except FileNotFoundError:
            continue
    return total


def stop_process(process):
    if os.name == "posix":
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    elif os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
    if process.poll() is None:
        process.kill()


def run_process(command, directory, deadline):
    limit = shutil.which("prlimit")
    if limit:
        command = [limit, f"--fsize={MAX_FILE_SIZE + 1024 * 1024}", "--", *command]
    process_log = directory / "download.log"
    separate_group = os.name == "posix"
    with process_log.open("w+b") as output:
        with subprocess.Popen(
            command,
            cwd=directory,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            start_new_session=separate_group,
        ) as process:
            try:
                while True:
                    if job_size(directory) > MAX_JOB_SIZE:
                        raise DownloadError(SIZE_ERROR, 413)
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        raise DownloadError(TIMEOUT_ERROR, 504)
                    try:
                        status = process.wait(timeout=min(remaining, 0.25))
                        break
                    except subprocess.TimeoutExpired:
                        continue
            finally:
                if process.poll() is None:
                    stop_process(process)
        output.seek(-min(output.seek(0, os.SEEK_END), 16384), os.SEEK_END)
        return status, output.read().decode("utf-8", errors="replace").lower()


def download_failure(log):
    if any(message in log for message in (
        "does not pass filter", "does not pass the filter", "does not pass match filter",
    )):
        return DownloadError("Choose a recorded video up to 5 minutes long.", 422)
    if any(message in log for message in (
        "larger than max-filesize", "file size limit", "file too large",
    )):
        return DownloadError(SIZE_ERROR, 413)
    if any(message in log for message in (
        "proxyerror", "tunnel connection failed", "tunnel failed", "proxy server", "network is unreachable",
        "could not resolve", "name resolution", "timed out", "unable to connect",
    )):
        return DownloadError("The video platform could not be reached from this server.", 502)
    if any(message in log for message in ("sign in", "private video", "login required", "age-restricted")):
        return DownloadError("This video requires sign-in or is restricted. Try a public video.", 422)
    if "requested format is not available" in log:
        return DownloadError("That format is unavailable for this video. Try the other format.", 422)
    return DownloadError("The platform did not provide a downloadable video for this link.", 422)


def missing_tools():
    missing = [tool for tool in ("ffmpeg", "ffprobe", "node") if not shutil.which(tool)]
    if not find_spec("yt_dlp"):
        missing.append("yt-dlp")
    return missing


def mobile_mp4(media, directory, deadline):
    status, output = run_process(
        [
            "ffprobe", "-v", "error", "-protocol_whitelist", "file", "-f", "mov",
            "-show_entries", "stream=codec_type,codec_name,pix_fmt",
            "-of", "json", str(media),
        ],
        directory,
        deadline,
    )
    if status:
        raise DownloadError("The platform returned a video the server could not read.", 502)
    try:
        streams = json.loads(output)["streams"]
    except (ValueError, KeyError) as error:
        raise DownloadError("The platform returned a video the server could not read.", 502) from error
    video = next((stream for stream in streams if stream["codec_type"] == "video"), None)
    audio = next((stream for stream in streams if stream["codec_type"] == "audio"), None)
    if not video:
        raise DownloadError("The platform returned a file without a video track.", 502)

    compatible_video = video["codec_name"] == "h264" and video.get("pix_fmt") in {"yuv420p", "yuvj420p"}
    compatible_audio = not audio or audio["codec_name"] == "aac"
    if compatible_video and compatible_audio:
        return media

    output_path = directory / "mobile.mp4"
    command = [
        "ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file", "-f", "mov", "-i", str(media),
        "-map", "0:v:0", "-map", "0:a:0?",
    ]
    if compatible_video:
        command += ["-c:v", "copy"]
    else:
        command += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", "-threads", "2"]
    command += ["-c:a", "copy"] if compatible_audio else ["-c:a", "aac", "-b:a", "160k"]
    command += ["-movflags", "+faststart", str(output_path)]
    status, log = run_process(command, directory, deadline)
    if status or not output_path.is_file():
        if "file size limit" in log or "file too large" in log:
            raise DownloadError(SIZE_ERROR, 413)
        raise DownloadError("This video could not be converted to MP4. Try MP3 audio.", 422)
    return output_path


def run_download(url, output_format, directory):
    deadline = monotonic() + TIMEOUT
    extractor = "youtube" if urlsplit(url).hostname == "www.youtube.com" else "TikTok"
    if extractor == "TikTok" and not TIKTOK_VIDEO.fullmatch(urlsplit(url).path):
        url = resolve_tiktok_link(url, deadline)

    command = [
        sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-plugin-dirs",
        "--no-remote-components", "--no-cache-dir", "--no-playlist", "--no-progress",
        "--no-cookies", "--no-simulate", "--use-extractors", extractor,
        "--js-runtimes", "node", "--socket-timeout", "12", "--retries", "1",
        "--extractor-retries", "1", "--fragment-retries", "1",
        "--abort-on-unavailable-fragments", "--max-filesize", "64M",
        "--match-filters", f"!is_live & duration <= {MAX_DURATION}",
        "--output", "media.%(ext)s", "--print-to-file", "after_move:%(title)j", "title.json",
    ]
    if output_format == "mp3":
        command += ["--format", "bestaudio/best", "--extract-audio", "--audio-format", "mp3"]
    else:
        command += [
            "--format",
            "bv[ext=mp4][vcodec^=avc1]+ba[ext=m4a]/b[ext=mp4][vcodec^=avc1]/bv+ba/b",
            "--format-sort", "res:1080,codec:h264:aac",
            "--merge-output-format", "mp4", "--recode-video", "mp4",
        ]
    status, log = run_process([*command, "--", url], directory, deadline)
    media = directory / f"media.{output_format}"
    if status or not media.is_file():
        raise download_failure(log)
    if output_format == "mp4":
        media = mobile_mp4(media, directory, deadline)
    file_size = media.stat().st_size
    if file_size == 0:
        raise DownloadError("The platform returned an empty file.", 502)
    if file_size > MAX_FILE_SIZE:
        raise DownloadError(SIZE_ERROR, 413)
    return media


def download_name(directory, output_format):
    try:
        title = json.loads((directory / "title.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        title = ""
    if not isinstance(title, str):
        title = ""

    title = "".join(char for char in title if not unicodedata.category(char).startswith("C"))
    title = re.sub(r'[/\\:*?"<>|]', "-", title)
    title = title.encode("utf-8")[:175].decode("utf-8", errors="ignore").strip(" .")
    return f"{title or 'clip'}.{output_format}"


@app.after_request
def set_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    if request.path.startswith("/api/") or request.path == "/share":
        response.headers["Cache-Control"] = "no-store"
    return response


@app.errorhandler(413)
def body_too_large(error):
    return jsonify(error="The request is too large. Paste a single video link."), 413


@app.get("/")
def index():
    return send_from_directory(ROOT, "index.html")


@app.get("/sw.js")
def service_worker():
    response = send_from_directory(app.static_folder, "sw.js", max_age=0)
    response.headers["Cache-Control"] = "no-cache"
    return response


@app.post("/share")
def share():
    value = request.form.get("url", "").strip() or request.form.get("text", "").strip()
    return redirect(f"/#share={quote(value[:4096], safe='')}", code=303)


@app.get("/api/health")
def health():
    missing = missing_tools()
    if missing:
        return jsonify(status="unavailable", missing=missing), 503
    return jsonify(status="ok")


@app.post("/api/download")
def download():
    if not request.is_json:
        return jsonify(error="Send a video link and format as JSON."), 415
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Send a valid video link and format."), 400

    try:
        url = validate_url(data.get("url"))
        output_format = data.get("format")
        if not isinstance(output_format, str) or output_format not in MEDIA_TYPES:
            raise DownloadError("Choose MP4 video or MP3 audio.")
        if missing_tools():
            raise DownloadError("The download service is temporarily unavailable.", 503)
        if not DOWNLOAD_SLOTS.acquire(blocking=False):
            raise DownloadError("The downloader is busy. Try again shortly.", 429)

        with ExitStack() as cleanup:
            cleanup.callback(DOWNLOAD_SLOTS.release)
            directory = Path(cleanup.enter_context(TemporaryDirectory(prefix="clip-downloader-")))
            media = run_download(url, output_format, directory)
            response = send_file(
                media,
                mimetype=MEDIA_TYPES[output_format],
                as_attachment=True,
                download_name=download_name(directory, output_format),
                conditional=False,
                etag=False,
            )
            response.direct_passthrough = False
            response.call_on_close(cleanup.pop_all().close)
            return response
    except DownloadError as error:
        return jsonify(error=str(error)), error.status
    except OSError:
        app.logger.exception("A download job failed on this server.")
        return jsonify(error="The server could not prepare the download. Try again later."), 500


if __name__ == "__main__":
    serve(
        app,
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "8000")),
        threads=4,
        max_request_body_size=MAX_REQUEST_SIZE,
        channel_timeout=TIMEOUT + 30,
    )
