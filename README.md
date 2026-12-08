# Podcast Generator

Give the studio a question and it creates an audio episode, a transcript and show notes. You can type the question or say it aloud. Start with the included sample to hear how the conversation works. [Follow the quickstart](quickstart.md)

| Choose | What you get |
| --- | --- |
| Podcast | Five AI speakers take turns over 11 replies. Each speaker receives the earlier conversation, so a guest can answer a point another guest just made. One or more model providers can fill the seats. |
| Debate | One model plays a moderator, an advocate and a critic. The six-turn conversation ends with a verdict. The notes collect the pros and cons. |
| Live meeting | An optional MeetStream launcher sends a moderator and four panelists into a meeting you host. Each panelist listens for a spoken invitation and hands back to the moderator. |

## Everyday commands

Run these in the project folder after setup.

| To | Run |
| --- | --- |
| Read the included podcast sample | `npm start -- --demo --transcript-only` |
| Generate a podcast on your configured topic | `npm start` |
| Generate a debate | `npm start -- --debate` |
| Speak the topic and confirm it | `npm run voice` |
| Stop generation | `npm stop` in another terminal opened in the project folder |

Each studio run prints the location of a new folder inside `runs/`. Open `episode.mp3` to listen, `transcript.md` to read by speaker, or `show-notes.md` for the highlights. Text-only runs save the transcript and notes.

## Providers and privacy

For a new topic, the studio calls your chosen provider directly. The endpoint receives the topic and previous turns. Hosted generation uses your provider account and may incur charges. Set credentials in your local `.env` file. Choose local narration or OpenAI speech. The bundled model profiles and their credential names are in [providers.json](providers.json).

## Working on the project

Change studio speakers, prompts and turn order in [studio_formats.py](src/studio_formats.py), provider requests in [providers.py](src/providers.py), and transcript formatting in [studio_output.py](src/studio_output.py). Live-meeting personas are in [personas](personas). After running the sample, run the tests from the project folder.

```sh
.venv/bin/python -m unittest discover -s tests -v
```

Part of [MeetStream](https://meetstream.ai). [MIT license](LICENSE)
