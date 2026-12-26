<?php
declare(strict_types=1);

namespace LessTests;

use PHPUnit\Event\Code\TestMethod;
use PHPUnit\Framework\TestSuite;

// Pest sets this before Composer loads the test printer.
$_SERVER['COLLISION_PRINTER'] = 'DefaultPrinter';
require_once getcwd().'/vendor/autoload.php';

function pestName(TestMethod $test): string
{
    // Pest's JUnit logger uses the file class without P\ and the full TestDox name.
    $class = $test->className();
    return (str_starts_with($class, 'P\\') ? substr($class, 2) : $class).'::'.$test->testDox()->prettifiedMethodName();
}

if (getenv('LESSTESTS_PHP_RUN') !== false) {
    require __DIR__.'/lesstests.php';
} else {
    // Pest filters on the description before it adds the data set. Match the JUnit name instead.
    final class PestFilter extends \RecursiveFilterIterator
    {
        public function __construct(\RecursiveIterator $iterator, private string $pattern)
        {
            parent::__construct($iterator);
        }

        public function accept(): bool
        {
            $test = $this->getInnerIterator()->current();
            return $test instanceof TestSuite || preg_match($this->pattern, pestName($test->valueObjectForEvents())) === 1;
        }
    }

    class_alias(PestFilter::class, \PHPUnit\Runner\Filter\IncludeNameFilterIterator::class);
}
