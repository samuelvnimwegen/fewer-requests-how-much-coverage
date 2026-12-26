# Changelog

## 1.0.0

First public release of `lesstests`.

* Record a REST API suite through an HTTP proxy. A pytest plugin records when each test runs.
* Match requests to tests and pick a smaller suite from the traffic. Keep every observed coverage item or set a percentage of tests to keep.
* Run the pick with your own test runner. If a test fails on its own, try adding earlier tests back and check the result.
