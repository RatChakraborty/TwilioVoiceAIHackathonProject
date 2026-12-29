"""The model file goes up to Hugging Face and comes back down unchanged, or not at all."""

import hashlib
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from hagglebot import get_model
from hagglebot.exam import shortfall

MODEL = Path(__file__).parents[2] / "model"
BODY = b"GGUF" + bytes(range(256)) * 50
SHA = hashlib.sha256(BODY).hexdigest()
PINNED = {"repo": "me/m", "revision": "abc", "file": "m.gguf", "sha256": SHA, "bytes": len(BODY)}


def server(*bodies):
    asked, bodies = [], list(bodies)

    def answer(request):
        asked.append(str(request.url))
        body = bodies.pop(0)
        return httpx.Response(body) if isinstance(body, int) else httpx.Response(200, content=body)

    return httpx.MockTransport(answer), asked


def test_the_pinned_file_is_downloaded_once(tmp_path):
    target = tmp_path / "deep" / "model.gguf"
    transport, asked = server(BODY)
    assert get_model.get(PINNED, target, transport) and get_model.get(PINNED, target, transport)
    assert target.read_bytes() == BODY
    assert asked == ["https://huggingface.co/me/m/resolve/abc/m.gguf"]


def test_a_failed_download_is_tried_again(tmp_path):
    transport, asked = server(503, b"cut short", BODY)
    assert get_model.get(PINNED, tmp_path / "model.gguf", transport) and len(asked) == 3


@pytest.mark.parametrize("answers", [(404, 404, 404), (b"GGUF swapped",) * 3])
def test_a_wrong_file_is_never_kept(tmp_path, answers):
    with pytest.raises(get_model.ModelProblem):
        get_model.get(PINNED, tmp_path / "model.gguf", server(*answers)[0])
    assert not list(tmp_path.iterdir())


def test_a_new_pin_replaces_the_old_file_only_when_the_new_one_is_good(tmp_path):
    target = tmp_path / "model.gguf"
    target.write_bytes(b"GGUF old")
    with pytest.raises(get_model.ModelProblem):
        get_model.get(PINNED, target, server(500, 500, 500)[0])
    assert target.read_bytes() == b"GGUF old"
    assert get_model.get(PINNED, target, server(BODY)[0]) and target.read_bytes() == BODY


def test_the_command_says_what_to_put_in_the_settings(tmp_path, monkeypatch, capsys):
    pin = tmp_path / "model.json"
    monkeypatch.setattr(get_model, "PIN", pin)
    target = tmp_path / "model.gguf"
    target.write_bytes(BODY)
    pin.write_text(json.dumps(PINNED))
    assert get_model.main([str(target)]) == 0
    assert capsys.readouterr().out.strip() == f"LOCAL_MODEL_PATH={target}"
    pin.write_text(json.dumps({**PINNED, "revision": ""}))
    assert get_model.main([str(target)]) == 0 and "published" in capsys.readouterr().err

    def broken(*_):
        raise get_model.ModelProblem("the download failed")

    monkeypatch.setattr(get_model, "get", broken)
    assert get_model.main([str(target)]) == 1


def test_the_pin_in_the_code_is_complete_or_empty():
    pin = json.loads(get_model.PIN.read_text())
    assert set(pin) == set(PINNED)
    assert all(pin.values()) or not any(pin.values())
    if pin["sha256"]:
        assert len(pin["sha256"]) == 64 and len(pin["revision"]) == 40


def publisher():
    spec = importlib.util.spec_from_file_location("publish", MODEL / "publish.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeHub:
    def __init__(self):
        self.files, self.private = {}, None

    def create_repo(self, repo, repo_type, private, exist_ok):
        self.private = private

    def upload_file(self, path_or_fileobj, path_in_repo, repo_id):
        body = path_or_fileobj
        self.files[path_in_repo] = body if isinstance(body, bytes) else Path(body).read_bytes()
        return SimpleNamespace(oid=f"commit{len(self.files)}")


def test_what_is_published_can_be_downloaded(tmp_path):
    hub, publish = FakeHub(), publisher()
    model, pin_file = tmp_path / "new.gguf", tmp_path / "model.json"
    model.write_bytes(BODY)
    pin = publish.publish(hub, model, "me/m", False, pin_file)
    assert json.loads(pin_file.read_text()) == pin
    assert pin["revision"] == "commit2", "the commit that holds the model"
    page = hub.files["README.md"].decode()
    assert SHA in page and "license: apache-2.0" in page and hub.private is False
    transport, asked = server(hub.files[pin["file"]])
    assert get_model.get(pin, tmp_path / "back.gguf", transport)
    assert asked[0].endswith("/me/m/resolve/commit2/hagglebot-0.6b-q8.gguf")


def test_only_a_model_can_be_published(tmp_path):
    hub, publish = FakeHub(), publisher()
    (tmp_path / "x.gguf").write_bytes(b"not a model")
    with pytest.raises(SystemExit):
        publish.publish(hub, tmp_path / "x.gguf", "me/m", False, tmp_path / "model.json")
    assert not hub.files and not (tmp_path / "model.json").exists()


def test_a_model_that_got_worse_is_held_back():
    good = {"local model": {"right": 0.89, "wrong_without_asking": 0.05}}
    assert shortfall(good, 0.86, 0.07) == ""
    assert "right" in shortfall(good, 0.95, 0.07)
    assert "without asking" in shortfall(good, 0.86, 0.01)
    assert "did not load" in shortfall({"rules": {}}, 0.1, 1)
