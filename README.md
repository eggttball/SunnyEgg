# SunnyEgg

## Firebase deployment

The gallery can run on Firebase Hosting, with selected photos stored in the private SunnyEggMedia GitHub repository and copied to public Hosting during deployment, plus Google sign-in for administrator controls. No Blaze, Firebase Storage or Cloud Functions are required. Facebook fetching and recognition run on a local worker. See [Firebase deployment and worker setup](docs/firebase.md) for project setup, existing-photo migration and GitHub push deployment.

SunnyEgg is a local photo gallery and media-processing tool for content from a Facebook Page. It can discover posts with a dedicated browser profile, download photo attachments through the Graph API, compare media with locally stored reference photos, and show selected photos in a local web page. Video clips can also be exported locally and optionally uploaded to a YouTube playlist.

## Run locally

Run all commands from the SunnyEgg project directory. On WSL, use the Ubuntu terminal, not Windows PowerShell. Keep the project in the Linux filesystem (for example, `~/sides/SunnyEgg`).

Requirements: Node.js 22 or later. The Python scripts require Python 3.9 or later; use Python 3.11 or 3.12 for the optional recognition dependencies with their current version constraints.

### Ubuntu / WSL setup

On Ubuntu 26.04, the Ubuntu packages provide Node.js 22:

```bash
sudo apt-get update
sudo apt-get install -y nodejs npm python3-venv curl
node --version
npm --version
python3 --version
```

On other Ubuntu releases, check that `node --version` is at least 20; older distribution packages may need to be replaced with a supported Node.js LTS installation.

When moving from macOS, rebuild dependencies on Linux. `npm ci` replaces the copied `node_modules`. Do not reuse the copied `.venv`: its Python executable and installed native packages belong to macOS. Before creating the new environment, move the old one aside (choose an unused backup path):

```bash
mv .venv /tmp/SunnyEgg-venv-macos-backup
```

### Start the gallery

```bash
npm ci
npm start
```

Open <http://localhost:4173/> in your Windows browser when using WSL 2 with its default localhost forwarding, or <http://127.0.0.1:4173/> on the host. Keep the Ubuntu terminal running; press Ctrl+C to stop the server. The server binds to `127.0.0.1`.

Viewing existing photos only needs the Node.js server and local `data/manifest.json` / `data/media/` files. Chromium, Facebook credentials, Python packages, and face models are needed for fetching or processing photos. Preserve the existing `data/` directory when migrating; a checkout without `data/manifest.json` cannot load the gallery data.

The <http://localhost:4173/?ctrl=1> view shows the local controls for date-range or direct-post fetches and photo feedback. If port 4173 is already in use, start with `PORT=4174 npm start` and open the corresponding URL.

The manual Facebook photo control adds a parent-selected photo without recognition and follows `autoLike` in `config/job.json`. It reports saving and liking separately. If the photo is saved but liking fails, retry the same URL; the saved photo is not duplicated.

### Enable photo fetching and recognition

Install Chromium inside WSL rather than reusing a macOS browser download. On Ubuntu, also install its system dependencies:

```bash
npx playwright install --with-deps chromium
```

On macOS, use `npx playwright install chromium` instead.

Create a fresh Python environment. If your `python3` is version 3.9–3.12:

```bash
python3 -m venv .venv
```

Ubuntu 26.04 ships Python 3.14. The current `numpy<2.1` constraint does not provide Python 3.14 wheels, so use a separate Python 3.12 environment for recognition. One option is uv, which installs a managed Python without replacing the system Python:

```bash
curl -LsSf https://astral.sh/uv/install.sh -o /tmp/SunnyEgg-uv-install.sh
sh /tmp/SunnyEgg-uv-install.sh
"$HOME/.local/bin/uv" python install 3.12
"$HOME/.local/bin/uv" venv --python 3.12 --seed .venv
```

Run only one of the environment-creation options above, then install the optional packages:

```bash
.venv/bin/python -m pip install -r requirements-optional.txt
```

Download the YuNet and SFace ONNX model files described in [data/models/README.md](data/models/README.md) into `data/models/`. Put reference photos in `data/reference-child/`. Existing models and reference photos can be retained when migrating; those files stay local and are ignored by Git.

### Upload clips to YouTube

The optional `scripts/upload_youtube.py` script uploads local MP4 clips to a
YouTube playlist as **unlisted** videos. Unlisted videos are not searchable, but
anyone with a video link can watch or share them. Review clips before uploading.
The uploader does not make videos public.

1. In Google Cloud Console, create/select a project, enable **YouTube Data API
   v3**, configure the OAuth consent screen, and create an OAuth client ID of
   type **Desktop app**. Download its JSON file to
   `data/youtube-client-secret.json`. If the consent screen is in testing mode,
   add the Google account you will use as a test user. Do not commit or share
   the client file.
2. Find the playlist ID in its YouTube URL (the value after `list=`). Sign in
   during authorization with the Google account/channel that owns or can edit
   that playlist.
3. Install uploader dependencies once:

   ```bash
   .venv/bin/python -m pip install -r requirements-youtube.txt
   ```

4. Preview which clips will be uploaded, then run the upload command:

   ```bash
   .venv/bin/python scripts/upload_youtube.py --playlist-id 'PLAYLIST_ID' --dry-run data/clips/BATCH_ID
   .venv/bin/python scripts/upload_youtube.py --playlist-id 'PLAYLIST_ID' data/clips/BATCH_ID
   ```

   A single MP4 path can be supplied instead of a batch directory. The first
   upload opens Google OAuth authorization; the refresh token is saved locally
   to `data/youtube-oauth-token.json` with owner-only permissions. Both files
   are covered by the existing `data/` Git ignore rules. You can also pass
   several MP4 paths in one command. Clips under `data/clips/` get a title from
   their source post's `publishedAt` date in `YYYY/MM/DD` format. If the
   manifest has no date for a clip, pass `--published-date YYYY-MM-DD`; clips
   outside `data/clips/` keep their filename as the default title. `--title`
   remains available to explicitly override the title for one video. The script
   uploads sequentially and prints each resulting YouTube link. A playlist
   insertion failure is reported separately because the video may already have
   uploaded. Running the command again uploads new copies; check the printed
   links before retrying a partial batch.

### End-to-end Facebook Reel pipeline

Run the full workflow (download via `yt-dlp`, import, face recognition with a 386×684 best-match cover, clip, upload the longest clip to YouTube, and update `public/index.html`) in one command:

```bash
.venv/bin/python scripts/reel_pipeline.py "https://www.facebook.com/reel/REEL_ID"
```

Optional flags: `--published-date YYYY/MM/DD` (used only if the date cannot be extracted from Facebook metadata or an existing card, otherwise prompts interactively), `--playlist-id` (defaults to `PLMPYgKsLDG7w`), and `--dry-run`. Run `npm run build` afterward when deploying to Firebase Hosting.

If `.env` is missing, copy `.env.example` to `.env` and set the Facebook API values required for the Page and Meta app you use. Keep an existing `.env` when migrating. Keep tokens and app secrets private.

The browser collector needs its own local sign-in. On WSL, the login command opens a Linux Chromium window through WSLg; use a WSL 2 installation with GUI support. If GUI support is missing, run `wsl --update` from Windows PowerShell and restart WSL before attempting login.

For a profile copied from macOS, close all SunnyEgg browser windows and move it aside before signing in again on Linux (choose an unused backup path):

```bash
mv data/browser-profile data/browser-profile-macos-backup
```

Create or sign in to the Linux profile:

```bash
node scripts/browser-collector.mjs login --profile data/browser-profile
```

After signing in, close all windows of the dedicated browser and wait for the login command to finish. Start or restart the gallery with:

```bash
npm start
```

## Daily processing

The schedule and processing options are in `config/job.json`. Daily 20:00 Asia/Taipei now creates an **awaiting approval** cloud job. Sign in at `?ctrl=1` and click consent before the local worker fetches Facebook. Run `npm run firebase:worker` for cloud jobs; the old always-on Python scheduler no longer fetches automatically. See [free Firebase deployment](docs/firebase.md) for credentials and GitHub Actions setup.

## Local data and privacy

Media, reference photos, recognition feedback, browser sign-in data, downloaded models, run reports, and `.env` are excluded from version control. They are stored under `data/` or in `.env` on the machine running SunnyEgg. Review `.gitignore` before adding any local data to a repository.

## Development

```bash
npm test
```

Automated verification uses fixture media and mocked Facebook requests. Live Facebook API calls, media downloads and likes require explicit user authorization for that test. See [AGENTS.md](AGENTS.md).
