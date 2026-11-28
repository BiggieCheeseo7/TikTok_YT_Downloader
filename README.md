# ClipPocket

ClipPocket saves public YouTube Shorts and TikTok clips as MP4 video or MP3 audio. Paste a link, choose a format, then tap **Download**. On a Galaxy S25, find saved files in **My Files → Downloads**. Only download clips you own or have permission to save.

## Install the APK on a Galaxy S25

Download `ClipPocket.apk` directly on your phone from the [latest GitHub release](https://github.com/BiggieCheeseo7/TikTok_YT_Downloader/releases/latest).

Open `ClipPocket.apk` from **My Files → Downloads** and follow Android's installation prompt. If prompted, allow **Install unknown apps** for the app opening the APK. Open ClipPocket from the launcher, or choose **Share → ClipPocket** from a video app. The installed app includes its download and conversion engine. It runs on the phone and uses the internet to fetch clips.

Turn on **Auto-download shared links** in ClipPocket to save clips automatically when you choose **Share → ClipPocket** in TikTok or YouTube. ClipPocket remembers your MP4 or MP3 choice. Opening TikTok by itself leaves ClipPocket idle.

The APK targets Android 15 and runs on ARM64 phones with Android 11 or later. The private install build uses a development signature. Build sources are in `apk/`. Runtime origins, license texts, and upstream source links are in `apk/src/main/assets/licenses/`.

### Rebuild the APK

Use JDK 17 or later, Python 3.12 or later, Android SDK Platform and Build Tools 35, and NDK r28c. Set `ANDROID_HOME` to your SDK directory. The preparation step rebuilds the bundled WebP libraries for 16 KiB page alignment using CMake.

```sh
python3 apk/tools/prepare_ffmpeg.py --ndk "$ANDROID_HOME/ndk/28.2.13676358" --cmake cmake
(cd apk && ./gradlew assembleDebug)
```

The APK is generated at `apk/build/outputs/apk/debug/ClipPocket-debug.apk`.

## Run entirely on your Galaxy S25

ClipPocket can run on the phone through Termux. The browser connects to the downloader on the same phone. You need an internet connection to install dependencies and fetch clips.

1. Install [Termux from F-Droid](https://f-droid.org/packages/com.termux/) and put `ClipPocket-Android.zip` in your phone's **Downloads** folder.
2. Open Termux, run `termux-setup-storage`, and grant access when prompted. This lets Termux read the ZIP in Downloads.
3. Paste this command in Termux to extract and install the app.

   ```sh
   pkg install -y unzip && mkdir -p "$HOME/clippocket" && \
     unzip -o "$HOME/storage/downloads/ClipPocket-Android.zip" -d "$HOME/clippocket" && \
     bash "$HOME/clippocket/android/install.sh"
   ```

The installer starts ClipPocket and opens the browser. You can also open [http://127.0.0.1:8765](http://127.0.0.1:8765) in Chrome on the same phone and add a home-screen shortcut from Chrome's menu if offered. To start ClipPocket again, run this in Termux.

```sh
bash "$HOME/clippocket/android/start.sh"
```

Keep Termux running while downloading. If Android stops Termux or you restart the phone, run the start command again. Chrome saves the files to **My Files → Downloads**.

## Run on your computer

Install Python 3.10 or newer, Node.js 22 or newer, and FFmpeg with FFprobe. Make sure `node`, `ffmpeg`, and `ffprobe` are on your `PATH`. Run these commands from the repository root on Linux or macOS.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python app.py
```

Open `http://127.0.0.1:8000` on the computer. On Windows PowerShell, create the environment with `py -3 -m venv .venv`, then run `.\.venv\Scripts\python.exe -m pip install -r requirements.txt` and `.\.venv\Scripts\python.exe app.py`.

## Access a computer-hosted copy on your Galaxy S25

**On trusted Wi-Fi.** Connect the phone and computer to the same Wi-Fi. Restart ClipPocket with `HOST=0.0.0.0 python app.py` on Linux or macOS. On Windows PowerShell, run `$env:HOST = '0.0.0.0'` before starting the app. Allow TCP port `8000` through your computer's firewall for the private network if needed. Open `http://<computer-LAN-IP>:8000` on the phone. Use the computer's Wi-Fi IP address, such as `192.168.1.25`.

**Install on the home screen.** Open your HTTPS ClipPocket address in Chrome and tap **Install**, or use Chrome's **⋮ → Add to Home screen → Install** if offered. In Samsung Internet, look under **☰ → Add page to → Home screen**. HTTPS enables app installation. Local HTTP on Wi-Fi supports ordinary browser downloads.

**Share a clip from another app.** With ClipPocket installed through a browser that supports Android share targets, open a clip and tap **Share → ClipPocket**. Choose MP4 or MP3 and tap **Download**. If ClipPocket is absent from the share sheet, use **Copy link** and paste it into ClipPocket.

## Host with Docker

Build and run the container from the repository root. The example binds the service to loopback so an HTTPS reverse proxy on the same host can serve it privately.

```sh
docker build -t clippocket .
docker run --rm --name clippocket -p 127.0.0.1:8000:8000 clippocket
```

Point the HTTPS proxy at `http://127.0.0.1:8000`. Keep the site behind authentication or on a private network and allow up to three minutes for download requests to complete. For trusted Wi-Fi use without a proxy, publish `-p 8000:8000` instead and open the host's LAN address as above.

If your build network uses a TLS-inspecting proxy, pass its trusted CA bundle to BuildKit with `docker build --secret id=pip_ca,src=/path/to/trusted-ca-bundle.pem -t clippocket .`. The build uses that bundle to verify the PyPI connection.

`GET /api/health` checks the service prerequisites. The host needs outbound access to the supported platforms and their media delivery hosts. Private, region-restricted, age-gated, or otherwise unavailable clips may be rejected by the platforms. Each download is limited to five minutes of source media and 64 MiB of output.

To run the local backend tests, use `python -m unittest discover -s tests` from the activated environment. The tests do not need YouTube or TikTok access.
