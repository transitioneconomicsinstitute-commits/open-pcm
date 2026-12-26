# Changelog

All notable changes to this project are listed here. The format follows Keep a Changelog.

## [Unreleased]

Changes merged since 0.9.1.

### Added

- `open-pcm demo` runs the bundled example in one command.
- Python API: `open_pcm.demo` and `run_case` return a result object.
- `compare` (Python, CLI and GUI) shows two runs side by side.
- Nodal price map in the run report and GUI, with bus price and line loading.
- GUI: Load example button.
- GUI: New case form creates and checks a case in `~/open_pcm_cases`.
- GUI: runs happen in the background with progress and elapsed time, one at a time.
- Export saved results to one Excel workbook (CLI, function and GUI download).
- Sensitivity sweep (Python and CLI) that writes `sweep.csv`.
- GUI: Sensitivity card runs a sweep and charts mean price, with a CSV download.
- Optional `--year`, which defaults to the base year.
- Library smoke tests: every packaged model loads, opens in the GUI and passes `check_case`.
- Manual install smoke workflow (`pip install .` then `open-pcm demo`).

### Changed

- `open-pcm check` gives fix hints, grouped by file, with a count.
- Check messages name the spreadsheet row and column, and the GUI shows them in a table.
- The bundled synthetic example has enough capacity, so the demo has no unserved energy.
- README leads with install, demo and GUI, with a five-minute path to a first result.
- Tests fail if they change the packaged example data.

### Fixed

- GUI responses write NaN and infinity as null, so the JSON is valid.
- Sweep casts columns to float before scaling, so integer `peak_MW` no longer fails.
