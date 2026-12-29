"""Say training sentences over a pretend phone line and write down what gets heard: `python over_the_phone.py FOLDER COUNT`.

Callers are heard through speech recognition, which drops words and mistakes them for others. A model that
only trained on typed sentences does worse on real calls. So a voice reads each sentence, the sound is
squeezed to phone quality with some noise on top, and a small open recogniser writes it down. The meaning stays the
same. An example is dropped if its amount was lost, because then nobody could have understood it.

Needs piper-tts, faster-whisper, scipy and Piper voices in FOLDER/voices. The exam's recordings are made by the same
steps with `--exam`, from sentences that are never trained on.
"""

import argparse
import json
import random
import re
import sys
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "backend"))

VOICES = ["en_US-ryan-medium", "en_US-lessac-medium", "en_GB-alba-medium"]
SAID = re.compile(r"(said|question): .*?<\|im_end\|>")
AMOUNTS = re.compile(r"amounts: .*")


def phone(sound, rate, noise, rng):
    """8 kHz, the eight-bit steps of a phone line, and background noise `noise` decibels down."""
    import numpy as np
    from scipy.signal import resample_poly

    line = resample_poly(sound, 8_000, rate).clip(-1, 1)
    steps = np.round(np.sign(line) * np.log1p(255 * np.abs(line)) / np.log1p(255) * 127) / 127
    line = np.sign(steps) * np.expm1(np.abs(steps) * np.log1p(255)) / 255
    line = line + rng.normal(0, np.sqrt((line**2).mean()) * 10 ** (-noise / 20), len(line))
    return np.pad(resample_poly(line, 2, 1).astype(np.float32), (1_600, 4_800))


def work(job) -> int:
    part, folder, name, ear, items, noise = job
    import numpy as np
    from faster_whisper import WhisperModel
    from piper import PiperVoice

    voices = [PiperVoice.load(folder / "voices" / f"{v}.onnx") for v in VOICES]
    recogniser = WhisperModel(ear, device="cpu", compute_type="int8", cpu_threads=1)
    rng = np.random.default_rng(part)
    with (folder / f"{name}.part{part}").open("w") as file:
        for index, text in items:
            pieces = list(voices[index % len(voices)].synthesize(text))
            sound = np.concatenate([p.audio_int16_array for p in pieces]) / 32_768
            level = rng.uniform(10, 25) if noise is None else noise
            found, _ = recogniser.transcribe(phone(sound, pieces[0].sample_rate, level, rng), beam_size=1, language="en")
            heard = " ".join(s.text.strip() for s in found)
            file.write(json.dumps({"i": index, "heard": heard}) + "\n")
            file.flush()
    return len(items)


def hear(folder: Path, name: str, texts: list[str], ear: str, at_once: int, noise=None) -> dict[int, str]:
    items = list(enumerate(texts))
    jobs = [(k, folder, name, ear, items[k::at_once], noise) for k in range(at_once)]
    with Pool(at_once) as pool:
        pool.map(work, jobs)
    parts = [folder / f"{name}.part{k}" for k in range(at_once)]
    rows = [json.loads(line) for part in parts for line in part.read_text().splitlines()]
    for part in parts:
        part.unlink()
    return {r["i"]: r["heard"] for r in rows}


def rewrite(row: dict, heard: str) -> dict | None:
    """The same example with what was heard in place of what was said."""
    from hagglebot.money import amounts
    from hagglebot.shorthand import money_text

    if not heard:
        return None
    clean = re.sub(r"[<>|\n]", " ", heard).strip()
    asked = SAID.sub(lambda m: f"{m[1]}: {clean}<|im_end|>", row["prompt"], count=1)
    found = [money_text(m) for m in amounts(heard)]
    asked = AMOUNTS.sub(f"amounts: {' '.join(dict.fromkeys(found)) or 'none'}", asked, count=1)
    needed = re.findall(r"(?:limit|counter|worth)=(\S+)", row["answer"])
    return {**row, "prompt": asked, "said": heard} if set(needed) <= set(found) else None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("count", type=int)
    parser.add_argument("--ear", default="base.en")
    parser.add_argument("--at-once", type=int, default=2)
    parser.add_argument("--exam", action="store_true", help="record the exam cases instead")
    args = parser.parse_args()
    if args.exam:
        from hagglebot.edge_cases import CASES
        from hagglebot.edge_cases_talk import ANSWERS, TALK

        texts = [c.text for c in CASES] + [c[0] for c in TALK] + [c[0] for c in ANSWERS]
        heard = hear(args.folder, "exam", texts, args.ear, args.at_once, noise=15)
        spoken = {text: heard[i] for i, text in enumerate(texts)}
        (args.folder / "spoken.json").write_text(json.dumps(spoken, indent=1, ensure_ascii=False) + "\n")
        return
    rng = random.Random(5)
    rows = []
    for name, share in (("hear", 0.5), ("talk", 0.5)):
        lines = (args.folder / f"{name}.jsonl").read_text().splitlines()
        # The same rows that mix.py leaves for training come from these files, in this order.
        rows += [json.loads(line) for line in rng.sample(lines, int(args.count * share))]
    heard = hear(args.folder, "phone", [r["said"] for r in rows], args.ear, args.at_once)
    made = [new for i, row in enumerate(rows) if (new := rewrite(row, heard.get(i, "")))]
    made = [{**r, "from": "phone"} for r in made]
    (args.folder / "phone.jsonl").write_text("".join(json.dumps(r) + "\n" for r in made))
    print(f"{len(made)} of {len(rows)} came through")


if __name__ == "__main__":
    main()
