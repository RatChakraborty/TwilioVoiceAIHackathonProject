# Training Hagglebot's own model

One small open model does the language work of a call. It is
[Qwen3-0.6B](https://huggingface.co/Qwen/Qwen3-0.6B) (Apache 2.0) with further training by us. It runs
on an ordinary processor inside the server and has four jobs.

| Job | It is shown | It answers with |
| --- | --- | --- |
| Brief | One answer from the person | A short code, such as `limit=230` |
| Whisper | One private remark | A short code, such as `want=tonight` |
| Tactic | Public offers and one word for how much room is left | A name from a menu that code has priced |
| Line | The move, the item and the last line spoken | The sentence to say, with `PRICE` for the amount |

Every answer is checked. If one fails, the written rules, the engine's own plan or a written line take
over.

## Run it

```bash
./pipeline.sh /path/to/work
```

It takes about five hours on four processor cores with 15 GB of memory, without a graphics card.

1. **Listening** (`make_data.py`, `more_words.py`) builds 34,000 briefs and whispers with the right answer
   for each. One in five of the phrases in `more_words.py` is kept out, to test on unseen wording.
2. **Self-play** (`tactics.py`) plays thousands of haggles, tries every open tactic at random points
   and keeps the one that ended best.
3. **Debate** (`lines.py`) has agents argue over how to say each move. A larger open model, Qwen3-4B
   (Apache 2.0), plays two writers. Two drafts from our own phrase bank compete with theirs. Drafts that
   break a rule are thrown out, then three critics with different priorities vote.
4. **Public conversations** (`outside.py`) prepares two public datasets for a comparison run.
5. **Training** (`mix.py`, `train.py`) teaches listening first and then all four jobs together.
   It saves its progress as it goes. If it stops, run the same command again and it carries on. Allow
   about 11 GB of memory.
6. **Scoring** uses `python -m hagglebot.exam` for listening and `check.py` for lines and tactics.

## Public data

| Data | Used for | Licence |
| --- | --- | --- |
| [CaSiNo](https://github.com/kushalchawla/CaSiNo), people negotiating over camping supplies (Chawla et al., NAACL 2021) | Comparison run | CC BY 4.0 |
| [DEBATE](https://huggingface.co/datasets/Multi-Agent-LLMs/DEBATE), language models debating and voting | Comparison run | Apache 2.0, with text written by Llama 3.3, whose licence has its own terms for models trained on it |

We left out bargaining transcripts whose licence was unclear, or in which agents lie about what an item
is worth.

## What to keep in mind

- We wrote both the training examples and the exams, so the scores show how the model compares with our
  rules. They don't predict accuracy with real callers.
- The 207-case exam guided our choices along the way. The 77 cases behind `--final` do not, and are
  scored once, on the finished model.
- The phrase bank and the debate share a style, and the model picks that style up. `check.py --trained`
  shows how many openings are its own.
- We also had the larger model reword the instructions. It misjudged too many of its own sentences, so
  that step was dropped.
- Self-play improved results by only a small amount over the engine's own plan. Its value is variety.
