# PHPUnit with Laravel or Symfony and Pest with Laravel

These tests send requests straight to the application. The recorder listens to the kernel and never wraps the HTTP client your application uses for other services. Run from the project root with PHP, Composer's `vendor/bin/phpunit` and the Python environment that has lesstests. Use one process and a stable test order. After you add the listener, [one `auto` command](commands.md#suite-wrappers) can replace the steps below. I checked PHP 8.3 with PHPUnit 9.5 to 12.5 and PHP 8.5 with PHPUnit 13.5.

## Laravel feature tests

In the shared test class, add this once just after `parent::setUp()` and before any calls to the API.

```php
if (class_exists(\LessTests\Recorder::class, false)) {
    \LessTests\Recorder::laravel($this->app);
}
```

A Laravel `Routing` event without a matching `RequestHandled` event by the end of the test counts as unanswered, including exceptions that escape through `withoutExceptionHandling()`.
The listener uses `RequestHandled`. Keep it enabled if you fake other events. If a test replaces the application, register it on the new application too.

### Pest with Laravel

Use the same listener in the test class extended by your Pest files. Run from the project root with `vendor/bin/pest` installed. Use `--pest` for both recording and repair.

```sh
python -m lesstests.suite.php --pest --out run -- tests/Feature/Accessories/Api
lesstests reduce --recording run/suite.jsonl --out pick
lesstests repair --ids junit --order pick/order.txt --kept pick/cover.txt --out checked --repeats 2 \
  --run 'python -m lesstests.suite.php --pest --file {file} --report {report} -- tests/Feature/Accessories/Api'
```

[Run the finished list](commands.md#run-the-finished-list) with this command, also in a CI job.

```sh
python -m lesstests.suite.php --pest --file checked/repaired.txt --report report.xml -- tests/Feature/Accessories/Api
```

The id includes the class Pest makes from the file and the full name in its JUnit report. Two files can both have a test called `requires permission`. Each data set has its own id. Give random data a fixed name so the id stays the same on the next run. A test that skips or fails after calling the API keeps its request.

Run serially. The helper refuses `--parallel` and `-p`. Use the same paths and order each time and leave out other filters. Pest normally filters by description before it adds the data set. For repair the helper replaces PHPUnit's include filter in that process to match complete JUnit names, then checks the exact list and order. This depends on PHPUnit internals. I checked PHP 8.3.6, Pest 3.8.7, PHPUnit 11.5.56 and Laravel 12.76.0. A small suite also ran right with Pest 2.36, 4.7 and 5.5.

## Symfony WebTestCase

Add a listener in the test namespace. Register it in the test container so it also runs when the client reboots the kernel.

```php
<?php
namespace App\Tests;

use Symfony\Component\HttpKernel\Event\RequestEvent;
use Symfony\Component\HttpKernel\Event\TerminateEvent;

final class RequestListener
{
    public function request(RequestEvent $event): void
    {
        if (class_exists(\LessTests\Recorder::class, false)) {
            \LessTests\Recorder::request($event);
        }
    }

    public function terminate(TerminateEvent $event): void
    {
        if (class_exists(\LessTests\Recorder::class, false)) {
            \LessTests\Recorder::terminate($event);
        }
    }
}
```

In `config/services_test.yaml`, under `services`, add

```yaml
    App\Tests\RequestListener:
        tags:
            - { name: kernel.event_listener, event: kernel.request, method: request, priority: !php/const PHP_INT_MAX }
            - { name: kernel.event_listener, event: kernel.terminate, method: terminate }
```

If you already listen to `kernel.terminate`, update the class and register both events.
The highest priority puts the request listener before others that can throw or return a response.
With a lower one, a request that ends in an earlier listener is not recorded.
A main request without a matching termination at the end of the test counts as unanswered.
This includes an exception that reaches the test after `catchExceptions(false)`.

## Record and check a PHPUnit pick

Pass the same PHPUnit paths after `--` both times. Replace `tests/Feature` with your own path.

```sh
python -m lesstests.suite.php --out run -- tests/Feature
lesstests reduce --recording run/suite.jsonl --out pick
lesstests repair --ids junit --order pick/order.txt --kept pick/cover.txt --out checked \
  --run 'python -m lesstests.suite.php --file {file} --report {report} -- tests/Feature'
```

[Run the finished list](commands.md#run-the-finished-list) with this command, also in a CI job.

```sh
python -m lesstests.suite.php --file checked/repaired.txt --report report.xml -- tests/Feature
```

The recorder loads the PHPUnit hooks before the project's normal bootstrap. It writes `marks.jsonl`, `exchanges.jsonl` and `suite.jsonl` and returns PHPUnit's exit code. One id is one JUnit case, for example `Tests.Feature.ApiTest#testGet with data set #0`. Named data sets keep the quoted name. Data sets without a name are told apart by their number, so record again after adding or moving one. Every id must be unique and fit on one line. The runner selects literal ids with a single PHPUnit filter and rejects a different list or order before publishing the XML. Avoid random order, process isolation, extra filters and options that stop the run early. Very large picks can exceed the command or regular expression size limit.

Symfony subrequests are ignored. Raw request bodies are kept when present. Form fields with no raw body are encoded as a query string without uploaded files. Streamed and file responses have an empty recorded body. The recorder never calls their callbacks. Keep the output private. URLs, bodies and data set names may contain sensitive data even though the recorder omits headers.
