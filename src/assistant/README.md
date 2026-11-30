# NYC Taxi Driver Assistant

Use [the Week 2 implementation guide](../../docs/assistant_implementation.md)
to reproduce the historical-demand demo, configure a model forecast export, and
run the offline and mocked Responses API tests.

Run from the repository root after preparing the January Parquet.

```bash
python -m src.assistant.agent --demo
```

The real-data Python query API is in [queries.py](queries.py). The original
Week 1 synthetic examples are available in [tools.py](tools.py).
