import sys

studio = len(sys.argv) > 1 and sys.argv[1] == "--podcast"
try:
    if studio:
        from src.podcast import main
    else:
        from src.launch import main
except ModuleNotFoundError as exc:
    if exc.name not in {"dotenv", "httpx", "imageio_ffmpeg", "meetstream"}:
        raise
    raise SystemExit(
        "Install the dependencies with the launcher setup in README.md."
    ) from None

raise SystemExit(main(sys.argv[2:]) if studio else main())
