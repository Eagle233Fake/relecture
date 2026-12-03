import os

import uvicorn


def main() -> None:
    port = int(os.environ.get("RELECTURE_PORT", "8321"))
    # Bind to localhost only: the app holds a logged-in school session.
    uvicorn.run("relecture.app:app", host="127.0.0.1", port=port)


if __name__ == "__main__":
    main()
