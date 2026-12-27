# Rails integration tests and request specs

Run in the project root with Bundler, the project's test dependencies, a prepared test database and the Python environment that has lesstests. The Ruby script runs through `bundle exec ruby`. The app needs no changes. It sees requests made through `ActionDispatch::Integration::Session`, including each redirect that the test follows. Calls the app sends to other services through HTTP clients stay out. [One `auto` command](commands.md#suite-wrappers) can replace the steps below.

## Minitest

Pass the same integration test files in the same order each time. Use shell globs or list the files explicitly.

```sh
python -m lesstests.suite.ruby --out run test/integration/*_test.rb
lesstests reduce --recording run/suite.jsonl --out pick
lesstests repair --ids junit --order pick/order.txt --kept pick/cover.txt --out checked \
  --run 'python -m lesstests.suite.ruby --file {file} --report {report} test/integration/*_test.rb'
```

[Run the finished list](commands.md#run-the-finished-list) with this command, also in a CI job.

```sh
python -m lesstests.suite.ruby --file checked/repaired.txt --report report.xml test/integration/*_test.rb
```

Each test id is the actual class and method, such as `Api::PetsTest#test_get_pet`. The runner fixes the Minitest seed at 1 for class order and selects the requested methods of each class in list order.

## RSpec

Use `--rspec` for Rails request specs. The runner uses defined order and the example id, such as `rspec#./spec/requests/pets_spec.rb[1:2] Pets shows one pet`. The number keeps two examples with the same description separate. Adding or removing examples can renumber them. The pick stops when another description has the number. Two examples with the same description can still change places unseen, so record again after changing the suite. Older lists without descriptions keep working by number.

```sh
python -m lesstests.suite.ruby --rspec --out run spec/requests/*_spec.rb
lesstests reduce --recording run/suite.jsonl --out pick
lesstests repair --ids junit --order pick/order.txt --kept pick/cover.txt --out checked \
  --run 'python -m lesstests.suite.ruby --rspec --file {file} --report {report} spec/requests/*_spec.rb'
```

[Run the finished list](commands.md#run-the-finished-list) in the same way.

```sh
python -m lesstests.suite.ruby --rspec --file checked/repaired.txt --report report.xml spec/requests/*_spec.rb
```

## Sinatra, Grape and other Rack apps

Tests that use `Rack::Test::Methods` call the app without Rails. Add `--rack` to the recording
and to the command in `--run`. It works with Minitest and with `--rspec`.

```sh
python -m lesstests.suite.ruby --rack --rspec --out run spec/api/*_spec.rb
lesstests reduce --recording run/suite.jsonl --out pick
lesstests repair --ids junit --order pick/order.txt --kept pick/cover.txt --out checked \
  --run 'python -m lesstests.suite.ruby --rack --rspec --file {file} --report {report} spec/api/*_spec.rb'
```

For the finished list add `--rack` to the command of your runner above. Or do the recording and the check with one command. Leave out `--rspec` for Minitest.

```sh
lesstests auto --runner rails --out run --repair -- --rack --rspec spec/api/*_spec.rb
```

The recorder sees the calls of `get`, `post`, `request` and the other methods of Rack::Test.
In a Rails project it records these next to the integration requests, and each request only once.
A test that calls `app.call(env)` or `Rack::MockRequest` itself is not recorded.

## Limits

The launcher sets `RAILS_ENV=test` and `PARALLEL_WORKERS=1` for recording and repair. Keep the tests and requests on the main thread. The recorder refuses work it sees in another process or thread and rejects overlapping tests. Use one runner per suite. Turn off `minitest-retry`, since a second run of a test stops the recording. With `rspec-retry` a test owns the requests of all its attempts. Repair counts it as [red](commands.md#how-repair-works) if the full run did not need the retry. The repair command checks the actual list and order before writing XML. A skip or pending example counts as red in a pick.

The recorder writes `marks.jsonl`, `exchanges.jsonl` and `suite.jsonl` and returns the framework exit code. If the Rack app raises, the recorder saves the method, target and buffered request body and raises the same error again. A test that catches the error still owns that request. Its status in `suite.jsonl` is `null`, so a pick can cover the missing answer separately from a normal response. Requests between tests are counted as unowned. The recorder uses the buffered request and response. Use ordinary Rack test input. It cannot safely read a custom stream. It omits headers, but URLs, bodies and test names can contain private data. Keep the recording private.

I checked Rails 7.2, Minitest 5 and rspec-rails 7.1. A small suite also gave the right pick with RSpec 3.10 and Minitest 5.15 on Action Pack 6.1, and RSpec 3.13 and Minitest 6.1 on Action Pack 8.1. Controller tests, browser tests and `app.call` use other paths.
