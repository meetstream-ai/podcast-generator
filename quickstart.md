# Make your first episode

Start by reading a sample debate about quiet hours at work. This first run uses included dialogue and needs no account, API key or microphone.

## 1. Get the project

Use a Mac or Linux computer. Download the project from the repository’s **Code → Download ZIP** menu and unzip it. Open Terminal, type `cd` followed by a space, drag the unzipped folder into Terminal, and press Enter. You can also open a terminal directly in the folder using your file manager.

Paste these two commands, pressing Enter after each.

```sh
npm --version
python3 --version
```

Both should print a version number. If npm is missing, install the LTS version of Node.js, which includes npm. For Python, use version 3.9 or newer. Reopen Terminal after installing and return to the unzipped folder. [Node.js downloads](https://nodejs.org/en/download) · [Python downloads](https://www.python.org/downloads/)

## 2. Read a sample

```sh
npm start -- --debate --demo --transcript-only
```

Keep Terminal open. The first run downloads the program’s dependencies. When you see **Show notes saved to**, open the project folder in Finder or your file manager. Inside `runs`, open the folder named in Terminal. Double-click `show-notes.md` to see the **Pros**, **Cons** and **Verdict**. Any text editor can open it. Open `transcript.md` for the whole exchange.

## 3. Listen to a podcast

```sh
npm start -- --demo
```

This creates a separate five-speaker sample. Open `episode.mp3` in the new run folder and play it in your usual music player. macOS uses its installed voices. On Linux, install the `espeak-ng` package using your software manager for local audio. You can always add `--transcript-only` to generate text.

## 4. Ask your own question

You need access to a dialogue model. For example, if you already have an Anthropic API key, create your private settings file with this command.

```sh
(umask 077 && cp -n .env.example .env)
nano .env
```

In the editor, find `ANTHROPIC_API_KEY=` and paste your key after the equals sign. Press **Ctrl+O**, then **Enter** to save, and **Ctrl+X** to close. Keep that file private. Try this question, or replace the words inside the quotation marks with yours.

```sh
npm start -- --providers anthropic --topic "Should our team try a four-day week?"
```

For the same topic as a debate, use the singular provider option.

```sh
npm start -- --debate --provider anthropic --topic "Should our team try a four-day week?"
```

To use different models for different speakers, enter each provider’s key in `.env` and pass a comma-separated list such as `--providers openai,anthropic`. By default a configured OpenAI key can also enable paid OpenAI narration in podcast mode. To keep narration on your computer, add `--voice-engine macos` or `--voice-engine espeak` on Linux.

## Speak your topic

After configuring a dialogue provider, run `npm run voice`. Wait for **Listening…**, say the topic in English, then pause. The program reads it back. Say **yes** to begin, **no** to try again, or **cancel** to exit. Allow Terminal to use your microphone if macOS prompts you. Linux requires PortAudio and espeak-ng. Recognition runs locally and the confirmed text goes to the dialogue provider.

## Host a live panel

To bring the panel into a meeting, set `MEETSTREAM_API_KEY`, `PANEL_LINK` and `PANEL_TOPIC` in the same settings file. Use a meeting you host on Google Meet, Zoom or Teams. Let guests know the call’s audio will be captured. Run `npm run live -- --dry-run` to check the roster, then `npm run live` to dispatch it. Admit the panelists and recorder first, then the moderator. Platform settings and lobby permissions affect admission. Use `npm stop` from a second terminal in the same folder to end the panel and collect its report.

## If something goes wrong

| What you see | What to do |
| --- | --- |
| npm cannot find package.json | Return to the unzipped folder containing `package.json`, then repeat the command. |
| Python cannot create the virtual environment | On Debian or Ubuntu install `python3-venv`, then retry. |
| The provider rejects your key | Check the provider name, API key, model access and available credit in that provider’s account. |
| No MP3 appears | Look for an audio error in Terminal. A text-only run produces two readable Markdown files and a JSON transcript. |
| The microphone hears the wrong topic | Say **no** at the readback or pass a typed question using `--topic`. |
