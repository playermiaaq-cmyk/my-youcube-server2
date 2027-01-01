# /// script
# requires-python = "==3.12.*"
# dependencies = [
#     "yt-dlp[default]==2026.12.12",
#     "sanic~=25.3.0",
#     "spotipy~=2.25.1",
#     "patch-ng==1.19.1",
# ]
# ///
"""
Runs the server on Windows without Docker. Started by start-windows.bat.
Downloads FFmpeg, sanjuuni, deno and the server on the first run.
"""

import subprocess
import sys
import tarfile
import zipfile
from os import environ, pathsep
from pathlib import Path
from shutil import copyfileobj, rmtree
from urllib.request import Request, urlopen

import patch_ng

ROOT = Path(environ.get("YOUCUBE_DIR", "C:/youcube"))
REPO = environ.get(
    "YOUCUBE_REPO",
    "https://raw.githubusercontent.com/playermiaaq-cmyk/my-youcube-server2/windows-start",
)
SERVER = "0bfbd3f4dc5398b39b306711f9c40692ede227f5"
FILES = ["video-fps.patch", "yc_live.py", "tv.html"]
CLIENT = ["update.lua", "youcube.lua", "youcubeapi.lua", "LICENSE.txt"]
TOOLS = {
    "ffmpeg.exe": "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/"
    "ffmpeg-master-latest-win64-gpl.zip",
    "sanjuuni.exe": "https://github.com/MCJack123/sanjuuni/releases/download/0.5/"
    "sanjuuni-Win64.zip",
    "deno.exe": "https://github.com/denoland/deno/releases/latest/download/"
    "deno-x86_64-pc-windows-msvc.zip",
}


def download(url: str, target: Path):
    print("Download", url)
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    with urlopen(Request(url, headers={"User-Agent": "youcube"}), timeout=60) as response:
        with open(part, "wb") as file:
            copyfileobj(response, file)
    part.replace(target)


def get_tools() -> Path:
    """Every program with its DLL files in one folder"""
    folder = ROOT / "bin"
    for name, url in TOOLS.items():
        if (folder / name).exists():
            continue
        archive = ROOT / (name + ".zip")
        download(url, archive)
        with zipfile.ZipFile(archive) as zip_file:
            for member in zip_file.infolist():
                file_name = Path(member.filename).name
                # the program itself last: its presence marks a finished unpack
                if file_name.lower().endswith(".dll"):
                    folder.mkdir(parents=True, exist_ok=True)
                    (folder / file_name).write_bytes(zip_file.read(member))
            for member in zip_file.infolist():
                if Path(member.filename).name.lower() == name:
                    folder.mkdir(parents=True, exist_ok=True)
                    (folder / name).write_bytes(zip_file.read(member))
        archive.unlink()
    return folder


def get_server() -> Path:
    """The upstream server with this repository's changes, rebuilt on every start"""
    app, source = ROOT / "server", ROOT / "source"
    archive = ROOT / "server.tar.gz"
    if not archive.exists():
        download(f"https://github.com/CC-YouCube/server/archive/{SERVER}.tar.gz", archive)
    for name in FILES:
        download(f"{REPO}/{name}", ROOT / "repo" / name)
    for name in CLIENT:
        download(f"{REPO}/{name}", app / "client" / name)

    rmtree(source, ignore_errors=True)
    with tarfile.open(archive) as tar:
        tar.extractall(source, filter="data")
    upstream = source / f"server-{SERVER}"

    patch = patch_ng.fromfile(str(ROOT / "repo" / "video-fps.patch"))
    if not patch or not patch.apply(strip=0, root=str(upstream)):
        sys.exit("Could not apply the patch")

    for file in (upstream / "src" / "youcube").glob("*.py"):
        (app / file.name).write_bytes(file.read_bytes())
    for name in ("yc_live.py", "tv.html"):
        (app / name).write_bytes((ROOT / "repo" / name).read_bytes())
    return app


def main():
    tools = get_tools()
    app = get_server()
    temp = ROOT / "tmp"
    temp.mkdir(exist_ok=True)
    port = environ.get("PORT", "5000")
    env = {
        **environ,
        "PATH": str(tools) + pathsep + environ["PATH"],
        "PORT": port,
        "HOST": environ.get("HOST", "127.0.0.1"),
        "NO_FAST": "True",
        "NO_COLOR": "True",
        "DISABLE_OPENCL": "True",
        "PYTHONUTF8": "1",
        # a Windows user name in Cyrillic breaks the converters' paths
        "TEMP": str(temp),
        "TMP": str(temp),
        "TMPDIR": str(temp),
        "XDG_CACHE_HOME": str(ROOT / "cache"),
    }
    print(f"\nServer: http://localhost:{port}  (keep this window open)\n")
    sys.exit(subprocess.call([sys.executable, "youcube.py"], cwd=app, env=env))


if __name__ == "__main__":
    main()
