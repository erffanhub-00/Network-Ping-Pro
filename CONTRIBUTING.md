# Contributing

Keep changes focused and update both `README.md` and `README_fa.md` when behavior or CLI options change.

Before opening a pull request, run:

```bash
pip install -e ".[dev]"
python -m pytest -q -m "not network"
```
