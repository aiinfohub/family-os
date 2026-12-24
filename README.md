# Family OS

**A home assistant that remembers where things were last seen. It runs on your own computer.**

Every family has a hundred things going on. Family OS helps with the small ones: keys, socks, the swim bag, "do we have milk?"

You take a photo of a room with your phone. An AI model on your PC lists what it sees and where. Later you ask "Where are my keys?" and it tells you where they were last seen, and when. Add your plans, and in the evening it tells you what tomorrow needs and where those things are.

[![Watch the one-minute video](docs/video-cover.jpg)](docs/family-os.mp4)

*Click the picture for the one-minute video. It is an animation of the idea, not a recording of the app.*

## What it looks like

| Ask | Plans | Photos |
|---|---|---|
| ![Asking where the keys are](docs/screenshots/ask.png) | ![What tomorrow needs](docs/screenshots/plans.png) | ![Checking what is in a photo](docs/screenshots/photos.png) |

The family and the rooms in these screenshots are made up.

## This is an early project

It is a working prototype, built and tested on one Windows PC. Expect rough edges.

**Works today**
- Ask where something is, by typing or by voice
- Photos turned into a list of things and places, which you check before saving
- Plans, weekly plans, and an evening summary of what tomorrow needs
- Notes in plain words, such as "The charger is in the car"
- Use from a phone on your home Wi-Fi, behind a passcode

**Not built yet**
- Use away from home, such as checking the fridge on the drive back
- Reminders that pop up on your phone
- Learning your weekly routine
- Questions such as "What's in the fridge?" (you can ask about one thing at a time)

**Good to know**
- It is not live tracking. It only knows what was in the last photo, so it always says "last seen".
- It makes mistakes. On 162 generated pictures of a made-up house, it found about 300 of 343 tracked things, and put 281 of them in the right place. Small things and dark rooms are the weak spots. A real home may be harder.

## Try it without a graphics card

You need [Python](https://www.python.org/downloads/) 3.11 or newer.

```
git clone https://github.com/aiinfohub/family-os.git
cd family-os
python -m pip install -r requirements.txt
python -m scripts.demo
```

Then start it without an AI model. In PowerShell on Windows:

```powershell
$env:FAMILY_OS_PROVIDER = 'rules'
python -m family_os.server --db data/demo.db
```

On Mac or Linux (not tested):

```bash
FAMILY_OS_PROVIDER=rules python -m family_os.server --db data/demo.db
```

Open http://127.0.0.1:8765 and ask "Where are my keys?" The demo uses a made-up family. Without a model you can still add plans, simple notes and photos, but you type in the items yourself.

Family OS uses your computer's time zone. To use another, set `FAMILY_OS_TZ`, for example to `Europe/Paris`.

## Use it with the AI model

The model reads your photos and understands freer notes. You need:

- An **Nvidia graphics card with about 24 GB of memory**. The model used about 20 GB in testing. Family OS checks the card with `nvidia-smi` before each use, so other brands do not work yet.
- [Ollama](https://ollama.com), which runs the model on your computer.

```
ollama pull qwen3.8:27b
python -m family_os.server
```

To try a different Ollama model that can read pictures, set `FAMILY_OS_MODEL` to its name. Only `qwen3.8:27b` has been tested with this version.

## Use it from your phone

These steps are for Windows. Your phone must be on the same Wi-Fi.

1. Create a folder called `data` if it isn't there, and in it a file called `passcode.txt` holding a passcode of at least 8 characters.
2. Run `.\scripts\make_home_cert.ps1`. It makes a certificate so your phone allows the microphone. It needs [Git for Windows](https://git-scm.com).
3. Run:
   ```powershell
   .\scripts\start_family_os.ps1 -HostAddress 0.0.0.0 -PasscodeFile data\passcode.txt -CertFile data\home-cert.pem -KeyFile data\home-key.pem
   ```
4. On your phone, open `https://` followed by your PC's address and `:8765`. Your phone warns you once, because you made the certificate yourself.

**Do not open this to the internet.** It is made for a home network only.

## Voice (optional)

Talking uses a second small model, LFM3-Audio-2B, run by [llama.cpp](https://github.com/ggml-org/llama.cpp), and takes about 3 GB more graphics memory. Neither is included. Put `llama-server.exe` in `tools\llama.cpp\`, put `LFM3-Audio-2B-Q8_0.gguf` and `mmproj-LFM3-Audio-2B-Q8_0.gguf` in `tools\models\`, and run `.\scripts\start_voice.ps1`. Also run `python -m pip install numpy`, which helps it understand phone-quality sound.

## Cameras (optional)

A phone photo is enough. If you have a camera with an RTSP stream (a standard video address), or a folder that receives pictures, Family OS can look at it every few minutes:

```
python -m family_os.server --camera "entryway=rtsp://..."
```

RTSP needs [ffmpeg](https://ffmpeg.org). What a camera sees is saved **without** you checking it first. Tell the people you live with before you turn one on.

## Privacy

- Your photos, notes and plans are saved in the `data` folder on your computer.
- Photos are only ever read by the model on your computer.
- By default nothing goes to a cloud service. If you switch **Notes and advice** to Claude in Settings, text such as your notes, plans and where things were seen is sent to Claude through the `claude` command line. Photos are not.
- Nothing in `data` is encrypted, so protect the computer it is on. It is left out of Git by default. Keep it that way if you copy this project.

## Back up

```
python -m scripts.backup --db data/family_os.db --dest D:/family-os-backups
```

## Run the tests

The tests expect New York time. In PowerShell:

```powershell
$env:FAMILY_OS_TZ = 'America/New_York'
python -m unittest discover -s tests
```

## Feedback

What would you ask it first? And what would stop you from using something like this at home? Please [open an issue](https://github.com/aiinfohub/family-os/issues).

AI tools helped write the code, and the voice in the video is AI too.

## License

[MIT](LICENSE). The AI models are separate downloads with their own licenses.
