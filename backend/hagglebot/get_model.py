"""Download the trained model that this version of the code was tested with: `python -m hagglebot.get_model`.

`model.json` names one exact file on Hugging Face and its fingerprint, so a changed or damaged file is
refused. `model/publish.py` updates it. The Dockerfile runs this file on its own, so it imports nothing
from the package.
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path

import httpx

PIN = Path(__file__).with_name("model.json")
DEFAULT = Path.home() / ".cache" / "hagglebot" / "model.gguf"
TRIES = 3


class ModelProblem(Exception):
    pass


def fingerprint(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def address(pin: dict) -> str:
    return f"https://huggingface.co/{pin['repo']}/resolve/{pin['revision']}/{pin['file']}"


def get(pin: dict, target: Path, transport: httpx.BaseTransport | None = None) -> bool:
    """Put the model at `target`. False if no model has been published yet."""
    if not (pin["repo"] and pin["revision"]):
        return False
    if target.exists() and fingerprint(target) == pin["sha256"]:
        return True
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".partial")
    problem = ""
    with httpx.Client(follow_redirects=True, timeout=60, transport=transport) as client:
        for _ in range(TRIES):
            try:
                with client.stream("GET", address(pin)) as reply, partial.open("wb") as file:
                    reply.raise_for_status()
                    for piece in reply.iter_bytes(1 << 20):
                        file.write(piece)
            except httpx.HTTPError as error:
                problem = f"the download failed ({type(error).__name__})"
                continue
            if fingerprint(partial) == pin["sha256"]:
                # Only a complete, checked file ever gets the real name.
                partial.replace(target)
                return True
            problem = "the file does not match its fingerprint"
    partial.unlink(missing_ok=True)
    raise ModelProblem(problem)


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path, nargs="?", default=DEFAULT)
    target = parser.parse_args(arguments).target
    try:
        found = get(json.loads(PIN.read_text()), target)
    except ModelProblem as problem:
        print(f"No model: {problem}.", file=sys.stderr)
        return 1
    if found:
        print(f"LOCAL_MODEL_PATH={target}")
    else:
        print("No model has been published yet. The written rules will be used.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
