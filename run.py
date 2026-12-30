"""Start MockFlow on loopback only: python run.py [port]"""
import sys

import uvicorn

if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
    print(f"MockFlow: http://127.0.0.1:{port}")
    uvicorn.run("backend.app.main:from_env", factory=True, host="127.0.0.1", port=port)
