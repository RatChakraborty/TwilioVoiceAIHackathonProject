"""Publish a finished model on Hugging Face and pin it here: `python publish.py MODEL.gguf OWNER/NAME`.

Needs `pip install huggingface_hub` and an access token that can write, in HF_TOKEN. Commit the changed
`backend/hagglebot/model.json` afterwards. GitHub then downloads that exact file and tests it, and the
Docker image is built with it.
"""

import argparse
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).parent
PIN = HERE.parent / "backend" / "hagglebot" / "model.json"
NAME = "hagglebot-0.6b-q8.gguf"


def card(sha256: str) -> str:
    return (HERE / "CARD.md").read_text().replace("SHA256", sha256)


def publish(api, model: Path, repo: str, private: bool, pin_file: Path = PIN) -> dict:
    """Upload the card, the licence and the model. Returns the pin that names this exact upload."""
    with model.open("rb") as file:
        if file.read(4) != b"GGUF":
            raise SystemExit(f"{model} is not a GGUF file.")
        file.seek(0)
        sha256 = hashlib.file_digest(file, "sha256").hexdigest()
    api.create_repo(repo, repo_type="model", private=private, exist_ok=True)
    api.upload_file(path_or_fileobj=card(sha256).encode(), path_in_repo="README.md", repo_id=repo)
    done = api.upload_file(path_or_fileobj=str(model), path_in_repo=NAME, repo_id=repo)
    pin = {
        "repo": repo,
        "revision": done.oid,
        "file": NAME,
        "sha256": sha256,
        "bytes": model.stat().st_size,
    }
    pin_file.write_text(json.dumps(pin, indent=2) + "\n")
    return pin


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", type=Path)
    parser.add_argument("repo", help="such as your-name/hagglebot-0.6b")
    parser.add_argument("--private", action="store_true", help="only you can download it")
    args = parser.parse_args()
    from huggingface_hub import HfApi

    print(json.dumps(publish(HfApi(), args.model, args.repo, args.private), indent=2))
