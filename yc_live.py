"""
Live streams (TV channels, HLS links, YouTube live).

The client does not know about live streams: it reads a dfpwm file and a 32vid file
in pieces. Here both files keep growing while the broadcast is converted, and a
request for a piece that does not exist yet waits for it.
"""

from asyncio import sleep as async_sleep
from json import loads
from os import getenv, makedirs, remove
from os.path import exists, getsize, join
from shutil import rmtree
from subprocess import DEVNULL, Popen, run
from tempfile import mkdtemp
from threading import Lock, Thread
from time import monotonic, sleep
from urllib.request import Request, urlopen
from uuid import uuid4

from yc_logging import logger
from yc_utils import create_data_folder_if_not_present, get_audio_name, get_video_name
from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError

FFMPEG_PATH = getenv("FFMPEG_PATH", "ffmpeg")
SANJUUNI_PATH = getenv("SANJUUNI_PATH", "sanjuuni")
DISABLE_OPENCL = bool(getenv("DISABLE_OPENCL"))

LIVE_FPS = int(getenv("LIVE_FPS", "10"))
SEGMENT_SECONDS = 4
IDLE_TIMEOUT = 60
MAX_SECONDS = int(getenv("LIVE_MAX_SECONDS", str(3 * 3600)))
MAX_SESSIONS = int(getenv("LIVE_MAX_SESSIONS", "3"))

# Official broadcaster sources only. Friday is limited to viewers in Russia.
CHANNELS = {
    "1tv": "https://stream.1tv.ru/api/playlist/1tvch-v1_as_array.json",
    "friday": "https://rutube.ru/play/embed/9f87a9a0cecbe773be6fddcbd93585ac",
    # No official stream was found for this one: set it in TV_CHANNELS
    "solnce": None,
}
ALIASES = {"первый": "1tv", "пятница": "friday", "солнце": "solnce", "pyatnica": "friday"}

# Media id -> running session
SESSIONS = {}
LOCK = Lock()


class LiveError(Exception):
    """Message is shown to the player"""


def custom_channels() -> dict:
    """TV_CHANNELS="name=url name2=url2" adds or replaces channels"""
    pairs = (item.split("=", 1) for item in getenv("TV_CHANNELS", "").split())
    return {pair[0].lower(): pair[1] for pair in pairs if len(pair) == 2}


def find_channel(query: str):
    """Returns (name, url) if the query is a channel name, else None"""
    name = query.strip().lower()
    name = ALIASES.get(name, name)
    channels = {**CHANNELS, **custom_channels()}
    if name not in channels:
        return None
    return name, channels[name]


def fetch_json(url: str) -> dict:
    """GET a JSON document"""
    with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=15) as response:
        return loads(response.read())


def resolve(url: str):
    """Returns (stream url, http headers) for ffmpeg"""
    if url is None:
        raise LiveError("No source for this channel. Add it to TV_CHANNELS on the server.")

    if url.startswith("https://stream.1tv.ru/api/"):
        # the same two requests the official player makes: the playlist and a session for it
        stream = fetch_json(url)["hls"][0]
        session = fetch_json("https://stream.1tv.ru/get_hls_session")["s"]
        return f"{stream}&s={session}", {}

    if url.split("?")[0].endswith(".m3u8"):
        return url, {}

    try:
        with YoutubeDL({"quiet": True, "format": "worst[height>=144]/worst/best"}) as yt_dl:
            info = yt_dl.extract_info(url, download=False)
    except DownloadError as error:
        # ComputerCraft cannot show Cyrillic, which is what Rutube answers with
        if "вашей стране" in str(error):
            raise LiveError(
                "This channel is only available from Russia, not from this server."
            ) from error
        raise
    return info["url"], info.get("http_headers") or {}


class Session:
    """One running broadcast conversion"""

    def __init__(self, source, headers, width, height, data_folder):
        self.media_id = "live" + uuid4().hex
        self.width, self.height = width, height
        self.audio = join(data_folder, get_audio_name(self.media_id))
        self.video = (
            join(data_folder, get_video_name(self.media_id, width, height))
            if width and height
            else None
        )
        self.temp_dir = mkdtemp(prefix="youcube-live-")
        self.segments = join(self.temp_dir, "segments.txt")
        self.ended = False
        self.frames_ready = 0
        self.last_used = monotonic()

        command = [FFMPEG_PATH, "-nostdin", "-loglevel", "error"]
        if headers:
            command += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in headers.items())]
        # Reconnect instead of ending the broadcast on a short network error
        if source.startswith("http"):
            command += ["-rw_timeout", "15000000"]
        command += ["-i", source]
        command += ["-map", "0:a:0", "-ac", "1", "-ar", "48000", "-f", "dfpwm"]
        command += ["-flush_packets", "1", self.audio]
        if self.video:
            with open(self.video, "w", encoding="utf-8", newline="\n") as file:
                file.write(f"32Vid 1.1\n{LIVE_FPS}\n")
            command += ["-map", "0:v:0", "-vf", f"fps={LIVE_FPS},scale={width}:{height}"]
            command += ["-c:v", "mpeg4", "-q:v", "2"]
            command += ["-force_key_frames", f"expr:gte(t,n_forced*{SEGMENT_SECONDS})"]
            command += ["-f", "segment", "-segment_time", str(SEGMENT_SECONDS)]
            command += ["-segment_list", self.segments, "-segment_list_type", "flat"]
            command += [join(self.temp_dir, "%06d.mkv")]

        # pylint: disable-next=consider-using-with
        self.ffmpeg = Popen(command, stdin=DEVNULL)
        Thread(target=self.work, daemon=True).start()

    def convert(self, segment: str):
        """Appends the frames of one video segment to the 32vid file"""
        source = join(self.temp_dir, segment)
        target = source + ".32vid"
        command = [SANJUUNI_PATH, f"--width={self.width}", f"--height={self.height}"]
        command += ["-i", source, "--raw", "-o", target]
        if DISABLE_OPENCL:
            command.append("--disable-opencl")
        result = run(command, stdout=DEVNULL, stderr=DEVNULL, check=False, timeout=120)
        if result.returncode == 0:
            with open(target, "r", encoding="utf-8") as file:
                frames = [line for line in file if line.startswith("!CP")]
            with open(self.video, "a", encoding="utf-8", newline="\n") as file:
                file.writelines(frames)
            self.frames_ready += len(frames)
            remove(target)
        else:
            logger.warning("Sanjuuni exited with %s", result.returncode)
        remove(source)

    def work(self):
        """Converts new segments until nobody watches or the broadcast ends"""
        done = 0
        started = monotonic()
        try:
            while (
                monotonic() - self.last_used < IDLE_TIMEOUT
                and monotonic() - started < MAX_SECONDS
            ):
                running = self.ffmpeg.poll() is None
                segments = []
                if self.video and exists(self.segments):
                    with open(self.segments, "r", encoding="utf-8") as file:
                        segments = file.read().split("\n")[:-1]
                for segment in segments[done:]:
                    self.convert(segment)
                    done += 1
                if not running:
                    break
                sleep(0.2)
        finally:
            self.ffmpeg.kill()
            self.ffmpeg.wait()
            self.ended = True
            # Let the client read what is left before deleting the files
            while monotonic() - self.last_used < IDLE_TIMEOUT:
                sleep(1)
            self.close()

    def close(self):
        """Removes the session and its files"""
        with LOCK:
            SESSIONS.pop(self.media_id, None)
        for file in (self.audio, self.video):
            if file and exists(file):
                remove(file)
        rmtree(self.temp_dir, ignore_errors=True)

    def size(self) -> int:
        """Bytes of audio converted so far"""
        return getsize(self.audio) if exists(self.audio) else 0

    def ready(self) -> bool:
        """Enough is buffered to start playing without stalls"""
        seconds = 2 * SEGMENT_SECONDS
        if self.video:
            return self.frames_ready >= seconds * LIVE_FPS
        return self.size() >= seconds * 6000


def start(url, width, height, data_folder) -> Session:
    """Starts a broadcast and waits until it can be played"""
    source, headers = resolve(url)
    create_data_folder_if_not_present()
    makedirs(data_folder, exist_ok=True)
    with LOCK:
        if sum(not session.ended for session in SESSIONS.values()) >= MAX_SESSIONS:
            raise LiveError("Too many live streams are running, try again in a minute.")
        session = Session(source, headers, width, height, data_folder)
        SESSIONS[session.media_id] = session

    deadline = monotonic() + 60
    while not session.ready() and not session.ended and monotonic() < deadline:
        session.last_used = monotonic()
        sleep(0.2)

    if not session.ready():
        session.last_used = 0
        raise LiveError("Could not read the live stream.")
    session.last_used = monotonic()
    return session


async def wait_for_audio(media_id: str, end: int):
    """Waits until the live audio file has at least `end` bytes"""
    session = SESSIONS.get(media_id)
    if not session:
        return
    deadline = monotonic() + 30
    while session.size() < end and not session.ended and monotonic() < deadline:
        session.last_used = monotonic()
        await async_sleep(0.1)
    session.last_used = monotonic()


async def wait_for_video(media_id: str, tracker: int):
    """Waits until the live video file has a full line after `tracker`"""
    session = SESSIONS.get(media_id)
    if not session or not session.video:
        return
    deadline = monotonic() + 30
    while not session.ended and monotonic() < deadline:
        session.last_used = monotonic()
        if getsize(session.video) > tracker:
            with open(session.video, "rb") as file:
                file.seek(tracker)
                if b"\n" in file.read(200_000):
                    break
        await async_sleep(0.1)
    session.last_used = monotonic()
