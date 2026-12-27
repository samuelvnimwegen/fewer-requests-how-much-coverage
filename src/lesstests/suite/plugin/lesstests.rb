# frozen_string_literal: true

begin
  require "active_support"
rescue LoadError
  # A Rack app such as Sinatra does not need it.
end
require "json"

module LessTests
  PID = Process.pid
  DIR = ENV.fetch("LESSTESTS_RUBY_RUN")
  LIST = File.join(DIR, "pick")
  PICK = File.readlines(LIST, chomp: true, encoding: "UTF-8") if File.exist?(LIST)

  def self.now
    Process.clock_gettime(Process::CLOCK_MONOTONIC, :nanosecond)
  end

  def self.check(condition = true)
    return if condition && Process.pid == PID && Thread.current == Thread.main

    File.write(File.join(DIR, "invalid"), "1")
    raise "LessTests needs serial tests and requests on the main thread"
  end

  def self.complete(expected = 1)
    check(!@current)
    File.write(File.join(DIR, "complete"), expected.to_s)
  end

  def self.write(file, **row)
    File.open(File.join(DIR, "#{file}.jsonl"), "a") { |f| f.puts(JSON.generate(row)) }
  end

  # Since Ruby 3.4 the base64 library is a gem, and many bundles do not have it.
  def self.encode(bytes)
    [bytes].pack("m0")
  end

  def self.start(id)
    check(!@current)
    @current = id
    @start = now
  end

  def self.finish(id, outcome, **more)
    check(@current == id)
    write("marks", test: id, start_ns: @start, end_ns: now, outcome: outcome, **more)
    @current = nil
  end

  # Rails integration tests also go through Rack::Test, but they already have their own row.
  def self.rails
    @rails = true
    yield
  ensure
    @rails = false
  end

  def self.rails?
    @rails
  end

  module RackTest
    private

    def process_request(uri, env, &block)
      return super if LessTests.rails? || env["rack-test.digest_auth_retry"]

      LessTests.check
      # The app can replace the input or change the path, so keep both first.
      input = env["rack.input"]
      LessTests.streaming if input && !input.respond_to?(:string)
      row = {method: env["REQUEST_METHOD"].to_s, target: Rack::Request.new(env).fullpath,
             request_body: LessTests.encode(input ? input.string : "")}
      begin
        result = super
      ensure # As in Rails, a throw ends a request too.
        unless result
          LessTests.write("exchanges", ns: LessTests.now, **row, error: "Rack request ended early", status: nil)
        end
      end
      LessTests.write("exchanges", ns: LessTests.now, **row, status: last_response.status,
                      answer_body: LessTests.encode(last_response.body))
      result
    end
  end

  def self.streaming
    File.write(File.join(DIR, "invalid"), "1")
    raise "LessTests cannot read a streaming request"
  end

  module Integration
    def process(...)
      LessTests.check
      previous = less_tests_last_request
      begin
        status = LessTests.rails { super }
      ensure # A throw also ends a request and no rescue sees it. Timeout.timeout can use one.
        # Rails updates request only after the app returns. Rack already has the current request.
        current = less_tests_last_request unless status
        if current && !current.equal?(previous)
          sent = ActionDispatch::Request.new(current.env)
          LessTests.write("exchanges", **less_tests_fields(sent), error: "Rails request ended early", status: nil)
        end
      end
      LessTests.write("exchanges", **less_tests_fields(request), status: response.status,
                      answer_body: LessTests.encode(response.body))
      status
    end

    private

    def less_tests_last_request
      @_mock_session&.last_request
    rescue Rack::Test::Error
      nil
    end

    def less_tests_fields(request)
      # Rack::Test has already buffered the response. Leave both streams alone.
      input = request.get_header("rack.input")
      body = input.respond_to?(:string) ? input.string : request.get_header("RAW_POST_DATA")
      LessTests.streaming if !body && request.content_length.to_i > 0
      {ns: LessTests.now, method: request.method, target: request.original_fullpath,
       request_body: LessTests.encode(body.to_s)}
    end
  end

  module Cases
    def run
      # Lists of ids lose a space at the end of a line, and a helper can define such a name.
      id = "#{self.class.name}##{name}".rstrip
      LessTests.start(id)
      result = super
      LessTests.finish(id, result.skipped? ? "skipped" : result.passed? ? "passed" : "failed")
      result
    end
  end

  module Selection
    def runnable_methods
      available = super
      PICK.filter_map do |id|
        owner, method = id.split("#", 2)
        available.find { |test| test.rstrip == method } if owner == name
      end
    end
  end

  module Examples
    PLACE = /\A.*?\.rb\[\d+(?::\d+)*\]/

    # The number moves when somebody adds an example, so the title says which example it was.
    def self.id(example)
      place = "rspec##{example.id}"
      return place if defined?(PICK) && PICK.include?(place)

      "#{place} #{example.full_description.gsub(/[[:space:][:cntrl:]]+/, " ")}".strip
    end

    def self.example_started(event)
      LessTests.start(@id = id(event.example))
    end

    def self.example_finished(event)
      outcome = event.example.execution_result.status

      # The rspec-retry gem runs all attempts within one example and keeps the earlier errors here.
      again = event.example.metadata[:retry_exceptions].to_a.any? ? {retried: true} : {}
      LessTests.finish(@id, outcome == :pending ? "skipped" : outcome.to_s, **again)
    end
  end
end

unless defined?(LessTests::PICK)
  if defined?(ActiveSupport)
    ActiveSupport.on_load(:action_dispatch_integration_test) do
      ActionDispatch::Integration::Session.prepend(LessTests::Integration)
    end
  end
  if ENV["LESSTESTS_RUBY_RACK"]
    require "rack/test"
    Rack::Test::Session.prepend(LessTests::RackTest)
  end
end

if ARGV.shift == "rspec"
  require "rspec/core"
  RSpec.configuration.reporter.register_listener(LessTests::Examples, :example_started, :example_finished)
  paths = defined?(LessTests::PICK) ? LessTests::PICK.map { |id| id[LessTests::Examples::PLACE].delete_prefix("rspec#") } : ARGV.dup
  ARGV.clear
  status = RSpec::Core::Runner.run(["--order", "defined", *paths])
  LessTests.complete(RSpec.world.example_count)
  exit(RSpec.world.non_example_failure ? 2 : status)
else
  require "minitest/autorun"
  Minitest.after_run { LessTests.complete }
  Minitest::Test.singleton_class.prepend(LessTests::Selection) if defined?(LessTests::PICK)
  files = ARGV.dup
  ARGV.replace(["--seed", "1"])
  files.each { |file| require File.expand_path(file) }
  # A gem such as minitest-reporters replaces run by alias in these files. An earlier prepend would run twice.
  Minitest::Test.prepend(LessTests::Cases)
end
