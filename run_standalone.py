#!/usr/bin/env python3
"""Launch ClaimLens instantly using the built-in standalone server (no uvicorn required)."""
import os
from backend.standalone_server import create_server

if __name__ == "__main__":
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8000"))
    server = create_server(host=host, port=port, auto_seed=True)
    print(f"ClaimLens running at http://{host}:{port}  (Press Ctrl+C to stop)")
    print("Demo Policyholder: ananya.sharma@example.com / Password123!")
    print("Demo Reviewer:     priya.reviewer@claimlens.io / Reviewer123!")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down ClaimLens...")
        server.shutdown()
