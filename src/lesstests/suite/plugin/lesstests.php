<?php
declare(strict_types=1);

namespace LessTests;

use Illuminate\Foundation\Http\Events\RequestHandled;
use PHPUnit\Event\Test;
use PHPUnit\Runner\AfterTestHook;
use PHPUnit\Runner\BeforeTestHook;

require_once getcwd().'/vendor/autoload.php';

final class Recorder
{
    private static ?int $start = null;

    public static function begin(): void
    {
        if (self::$start !== null) {
            throw new \RuntimeException('Overlapping PHPUnit tests');
        }
        self::$start = hrtime(true);
    }

    public static function end(string $name): void
    {
        self::write('windows', [
            'method' => $name,
            'start_ns' => self::$start ?? hrtime(true),
            'end_ns' => hrtime(true),
        ]);
        self::$start = null;
    }

    public static function laravel($app): void
    {
        $app['events']->listen(RequestHandled::class, static function ($event) {
            self::exchange($event->request, $event->response);
        });
    }

    public static function terminate($event): void
    {
        if ($event->isMainRequest()) {
            self::exchange($event->getRequest(), $event->getResponse());
        }
    }

    private static function exchange($request, $response): void
    {
        // StreamedResponse returns false. Never invoke its callback to get the body.
        $body = $request->getContent();
        if ($body === '' && $request->request->count()) {
            $body = http_build_query($request->request->all());
        }
        self::write('exchanges', [
            'ns' => hrtime(true),
            'method' => $request->getRealMethod(),
            'target' => $request->getRequestUri(),
            'status' => $response->getStatusCode(),
            'request_body' => base64_encode($body),
            'answer_body' => base64_encode((string) $response->getContent()),
        ]);
    }

    private static function write(string $file, array $row): void
    {
        $path = getenv('LESSTESTS_PHP_RUN').'/'.$file.'.jsonl';
        $line = json_encode($row, JSON_THROW_ON_ERROR)."\n";
        if (file_put_contents($path, $line, FILE_APPEND) !== strlen($line)) {
            throw new \RuntimeException('Cannot write the PHPUnit recording');
        }
    }
}

if (interface_exists(BeforeTestHook::class)) {
    final class Hooks implements BeforeTestHook, AfterTestHook
    {
        public function executeBeforeTest(string $test): void
        {
            Recorder::begin();
        }

        public function executeAfterTest(string $test, float $time): void
        {
            // PHPUnit 9 includes provider arguments here. Keep only the method.
            Recorder::end(explode(' ', $test, 2)[0]);
        }
    }

    array_splice($_SERVER['argv'], 1, 0, ['--extensions', Hooks::class]);
} else {
    \PHPUnit\Event\Facade::instance()->registerTracer(new class implements \PHPUnit\Event\Tracer\Tracer {
        private bool $prepared = false;

        public function trace(\PHPUnit\Event\Event $event): void
        {
            if ($event instanceof Test\PreparationStarted) {
                Recorder::begin();
            } elseif ($event instanceof Test\Prepared) {
                $this->prepared = true;
            } elseif ($event instanceof Test\Finished ||
                (!$this->prepared && ($event instanceof Test\Skipped || $event instanceof Test\MarkedIncomplete ||
                    $event instanceof Test\Failed || $event instanceof Test\Errored))) {
                $test = $event->test();
                $name = function_exists(__NAMESPACE__.'\\pestName')
                    ? pestName($test)
                    : $test->className().'::'.$test->methodName();
                Recorder::end($name);
                $this->prepared = false;
            }
        }
    });
}
