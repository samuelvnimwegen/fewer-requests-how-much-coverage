# Fewer Requests, How Much Coverage?

This repository holds `lesstests`, the tool of my master's thesis, together with the data behind the results and every version of the scope description. I'm doing the thesis at the University of Antwerp in the LORE research group. My promotor is Prof. Serge Demeyer and my daily supervisor is Tolgahan Bardakci.

## The tool

`lesstests` runs a REST API test suite through a small proxy and notes which test sent which request. Then it picks the smallest set of tests that still shows everything the full suite showed: every route, status, parameter, answer and JSON field. Last, it runs that pick alone and adds back the tests it turns out to need.

It works with pytest, TestNG, JUnit, Jest, Vitest and Mocha, and with any other runner that can send two HTTP calls per test. It needs Python 3.12 or newer on Linux or macOS.

```bash
python -m venv .venv && . .venv/bin/activate
pip install git+https://github.com/samuelvnimwegen/fewer-requests-how-much-coverage@development
lesstests auto --upstream 127.0.0.1:8000 --reset "./reset-api.sh" --out run -- python -m pytest -q
```

The tests have to send their requests to the URL in `LESSTESTS_PROXY`. The finished list is in `run/repaired.txt`. Keep the `run` folder private, because it holds the bodies of all requests.

A pick keeps what the traffic shows, and that is not the same as every bug the full suite can find. Two tests can get the same answer and check different things. `lesstests faults` measures how much a pick misses, and a full run every night is still a good idea.

* [Try the example and read about every command](docs/commands.md)
* [Set up your test runner](docs/runners.md)
* [See how the code is laid out](docs/architecture.md)

## Data and replication

The [replication folder](replication/README.md) checks the saved results of the thesis. It brings its own scripts and loads the exact tool versions of the study from the history of this repository, so changes to the tool don't touch those results. Clone with `git clone -c core.autocrlf=false`, or the checksums fail on a machine that rewrites line endings.

```bash
python replication/scripts/audit.py scope
```

The study used an older and much bigger tool, with a runner per test and its own setup per API. That one is in [release 1.0.0](https://github.com/samuelvnimwegen/fewer-requests-how-much-coverage/tree/lesstests-v1.0.0) with its own docs. On the nine suites of the thesis, the current tool makes picks with the same number of tests and requests.

## Scope versions

Newest first.

| Version | Date | Status | PDF |
|---|---|---|---|
| 1.3 | 22 November 2026 | Approved by Prof. Demeyer on 1 December 2026 | [Scope v1.3](versions/v1.3/Scope_Samuel_van_Nimwegen_v1.3.pdf) |
| 1.2 | 12 November 2026 | Reviewed, replaced by 1.3 | [Scope v1.2](versions/v1.2/Scope_Samuel_van_Nimwegen_v1.2.pdf) |
| 1.1 | 20 October 2026 | Reviewed, replaced by 1.2 | [Scope v1.1](versions/v1.1/Scope_Samuel_van_Nimwegen_v1.1.pdf) |
| 1.0 | 29 September 2026 | Reviewed, replaced by 1.1 | [Scope v1.0](versions/v1.0/Scope_Samuel_van_Nimwegen_v1.0.pdf) |

## What changed in 1.3

I worked in the suggestions on scope 1.2. Prof. Demeyer approved this version on 1 December 2026 without changes.

* The text says "test suite reduction" instead of "test selection". The subtitle is now "Shared Setup and Test Suite Reduction for REST APIs", and the step of the tool is called Reduce.
* There are three research questions instead of five. One is about sharing setup, one about test suite reduction and one about boundary values.
* The break even runs moved to the question about sharing setup, next to requests, resets and run time.
* The Experiments have one paragraph per research question. Random, Greedy and FAST-R are the baselines for the reduced suites, and random valid values are the control for boundary values.
* "Assertions kept" is no longer a metric of its own. A test that loses an assertion in a shared run is counted under "Tests run alone".

## What changed in 1.2

I went through every comment in the second review.

* The title and subtitle are the ones from the review.
* Every research question asks one thing, and the text never makes a research question do something. There are five now, and boundary values got their own RQ4.
* The data grew. The study uses all five APIs of Besjes et al., and EvoMaster generates a suite for the three APIs that run locally. That makes 13 suites.
* Select can also build a regression suite and a smoke suite.
* Greedy and FAST-R join Random as test suite reduction baselines.
* Replay compares the answers a test gets with the answers it got when it ran alone. That's how the scope handles tests that depend on each other in a shared run.
* Table 1 has proper column titles and corrected test counts, and the metrics follow the five new research questions.

## What changed in 1.1

I rewrote the scope after the first review and went through every comment in the annotated PDF.

* I took out everything that read like a status report. The document now only defines the study.
* Every section now matches its title. The problem statement covers the problem, why it matters, the gap and the value of solving it. Method walks through the five steps of the tool in order, and Evaluation starts with the data before any measuring.
* The data changed. The study now uses the test suites of Besjes et al. for Spotify, Google Drive and PetStore, from the reproduction package of the LORE group.
* I measure less. Black box coverage is the only measure, and every metric says what it counts and which research question it answers.
* The text says "we" instead of "I", "assertion" instead of "check", and uses concrete words instead of vague ones.
* The title has a more concrete subtitle, and a footnote lists four alternative titles for discussion.
