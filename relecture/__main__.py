import os
import sys


def main() -> None:
    if "--server" in sys.argv:
        # Server only, for development in a normal browser. Login needs the app window.
        import uvicorn

        port = int(os.environ.get("RELECTURE_PORT", "8321"))
        uvicorn.run("relecture.app:app", host="127.0.0.1", port=port)
        return
    from .desktop import run

    run()


if __name__ == "__main__":
    main()
