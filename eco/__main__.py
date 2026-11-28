import os

import uvicorn
from dotenv import load_dotenv

from .api import create_app

if __name__ == "__main__":
    load_dotenv(".env")
    uvicorn.run(
        create_app(), host="127.0.0.1", port=int(os.getenv("ECO_PORT", "8000")),
        access_log=False, proxy_headers=False,
    )
