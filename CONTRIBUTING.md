# Contributing

Use Python 3.11+, create an isolated virtual environment and install `requirements-dev.txt`. Run `python -m pytest -q` before submitting changes.

Use Node 24+ and run `node scripts/check_frontend.mjs` for all frontend unit tests and module syntax checks. The runner discovers new test files automatically. Run `python -m pip check` and `python scripts/check_source_hygiene.py` before publishing; the latter reports file locations and categories without echoing suspected secrets.

Follow SDD/TDD: write acceptance behavior in `docs/specs/` against the product design, add a failing behavior test, implement it, then run relevant and compatibility tests. Document actual hardware/provider/browser checks separately from mocks. See `docs/VALIDATION-0.4.zh-CN.md` for the first recording-preparation increment.

Please open an issue describing the user workflow and expected behavior before adding another model adapter. Keep data processing, model adapters and execution separate.

Never attach real SSH credentials, private recordings or model weights to issues, commits or tests. Use generated tones and synthetic logs for reproducible tests. Reports should describe software versions and steps, with private details removed.

Report tested behavior precisely: mocked SSH tests do not prove a real AutoDL session; parsing a log does not prove training completed; ASR does not prove a voice sounds like a person.

UI and API contributions should clearly distinguish implemented capabilities from roadmap features. Keep training-loss selection and human listening selection independent.
