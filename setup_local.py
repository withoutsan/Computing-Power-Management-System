"""Initialize local-only credentials, database and demonstration records."""
from pathlib import Path
import os
import secrets
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
if not Path(".env").exists():
    values = {"COMPUTE_DB_PASSWORD": secrets.token_urlsafe(18)}
    with open(".env", "x", encoding="utf-8") as out:
        out.writelines(f"{key}={value}\n" for key, value in values.items())

def main():
    docker = shutil.which("docker") or str(Path(os.environ["LOCALAPPDATA"]) / "Programs/DockerDesktop/resources/bin/docker.exe")
    if "--db-ready" not in sys.argv:
        subprocess.run([docker, "compose", "up", "-d", "--wait", "db"], check=True)
    from db import connect, initialize
    with connect() as conn:
        initialize(conn)
    print("Database ready. Demo accounts are listed in README.md.")

if __name__ == "__main__":
    main()
