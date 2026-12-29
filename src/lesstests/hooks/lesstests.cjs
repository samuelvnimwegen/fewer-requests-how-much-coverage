const { LESSTESTS_CONTROL: control, LESSTESTS_ONLY: only } = process.env;

class TestRun {
    wanted = only && new Set(require("node:fs").readFileSync(only, "utf8").split(/\r?\n/));

    name(file, titles) {
        const path = require("node:path").relative(process.cwd(), file);
        return [path, ...titles].join(" > ").replace(/[\r\n\u2028\u2029]+/g, " ");
    }

    selected(name) {
        return !this.wanted || this.wanted.has(name);
    }

    tell(event, name) {
        if (!control) return Promise.resolve();
        return new Promise((resolve, reject) => {
            const request = require("node:http").request(control + "/" + event, { method: "POST" }, response => {
                let reason = "";
                response.setEncoding("utf8").on("data", part => reason += part);
                response.on("end", () => response.statusCode === 204 ? resolve() : reject(new Error(reason)));
            });
            request.on("error", reject).end(name);
        });
    }

    async skipped(name) {
        await this.tell("start", name);
        await this.tell("skipped", name);
    }

    jest(handlers) {
        const file = expect.getState().testPath;

        // Circus awaits these events outside the test timeout. It checks the mode just after test_start.
        handlers.push(({ name: event, test }, state) => {
            if (event === "run_start") state.maxConcurrency = 1;
            if (!test) return;
            if (event === "test_start") {
                const titles = [];
                for (let item = test; item.parent; item = item.parent) titles.unshift(item.name);
                test.lessTestsName = this.name(file, titles);
                if (!this.selected(test.lessTestsName)) test.mode = "skip";
            }
            const name = test.lessTestsName;
            if (!this.selected(name)) return;
            if (event === "test_started") return this.tell("start", name);
            if (event === "test_done") return this.tell(test.errors.length ? "failed" : "passed", name);
            if (event === "test_skip" || event === "test_todo") return this.skipped(name);
        });
    }

    async collect(suite, titles = []) {
        for (const task of suite.tasks) {
            task.concurrent = false;
            const path = [...titles, task.name];
            if (task.type === "suite") await this.collect(task, path);
            else {
                const name = this.name(task.file.filepath, path);
                task.lessTestsName = name;
                if (!this.selected(name)) task.mode = "skip";
                else if (task.mode === "skip" || task.mode === "todo") await this.skipped(name);
            }
        }
    }

    vitest({ beforeAll, beforeEach }) {
        const run = this;
        const outcomes = { pass: "passed", fail: "failed", skip: "skipped" };

        // Vitest 5 puts fixtures before the suite. Only our hooks wait for a reset without a timeout.
        beforeAll(function () { return run.collect(arguments[1] ?? arguments[0]); }, 0);
        beforeEach(async ({ task, onTestFinished }) => {
            const name = task.lessTestsName;
            await this.tell("start", name);
            onTestFinished(() => this.tell(outcomes[task.result.state], name));
        }, 0);
    }

    mocha() {
        const run = this;
        const name = test => run.name(test.file, test.titlePath());
        return {
            async beforeAll() {
                this.timeout(0);
                this.test.parent.afterEach(function () {
                    const test = this.currentTest;
                    return run.tell(test.isPending() ? "skipped" : test.state || "failed", name(test));
                });
                const skipped = [];
                this.test.parent.eachTest(test => {
                    if (!run.selected(name(test))) test.pending = true;
                    else if (test.isPending()) skipped.push(name(test));
                });
                for (const title of skipped) await run.skipped(title);
            },
            beforeEach() {
                this.timeout(0);
                return run.tell("start", name(this.currentTest));
            },
        };
    }
}

if (control || only) {
    const run = new TestRun();
    const handlers = globalThis[Symbol.for("EVENT_HANDLERS")];
    if (handlers) run.jest(handlers);
    else if (globalThis.__vitest_index__) run.vitest(globalThis.__vitest_index__);
    else exports.mochaHooks = run.mocha();
}
