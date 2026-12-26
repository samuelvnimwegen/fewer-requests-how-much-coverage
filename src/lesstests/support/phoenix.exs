defmodule LessTests do
  @compile {:no_warn_undefined, Phoenix}

  def install(mod) do
    endpoint = Module.get_attribute(mod, :endpoint) || raise "Put the LessTests line after @endpoint"

    Module.eval_quoted(mod, quote do
      import ExUnit.Callbacks
      @endpoint unquote(recorder(mod, endpoint))
      setup context do
        LessTests.owner(context, unquote(endpoint))
      end
    end)
  end

  # Phoenix also asks @endpoint for paths, URLs and settings, as `~p` does. Only init and call are ours.
  defp recorder(mod, endpoint) do
    recorder = Module.concat(mod, LessTestsEndpoint)

    passed_on =
      for {name, arity} <- endpoint.__info__(:functions), {name, arity} not in [init: 1, call: 2] do
        args = Macro.generate_arguments(arity, __MODULE__)
        quote do: defdelegate(unquote(name)(unquote_splicing(args)), to: unquote(endpoint))
      end

    ours =
      quote do
        defdelegate init(opts), to: LessTests
        defdelegate call(conn, opts), to: LessTests
      end

    Module.create(recorder, [ours | passed_on], Macro.Env.location(__ENV__))
    recorder
  end

  def id(tags) do
    "#{Path.relative_to_cwd(tags.file)}:#{tags.line}##{inspect(tags.module)}.#{tags.test}"
  end

  def owner(context, endpoint) do
    name = id(context)
    if System.get_env("LESSTESTS_EXPECT", name) != name, do: raise("Unexpected Phoenix test")
    Process.put(__MODULE__, {name, endpoint})
    write(["owner", name])
    :ok
  end

  def write(event) do
    File.write!(System.fetch_env!("LESSTESTS_EVENTS"), [Phoenix.json_library().encode!(event), "\n"], [:append])
  end

  def init(opts), do: opts

  def call(conn, opts) do
    case Process.get(__MODULE__) do
      nil ->
        write("unknown")
        raise "ConnTest dispatch outside the test process"

      {name, endpoint} ->
        write("request")
        {_, %{req_body: raw}} = conn.adapter
        body = if is_struct(conn.body_params), do: raw, else: Phoenix.json_library().encode!(conn.body_params)
        url = conn.request_path <> if(conn.query_string == "", do: "", else: "?" <> conn.query_string)
        row = %{test: name, method: conn.method, target: url, status: nil,
                request_body: Base.encode64(body), answer_body: ""}

        reply =
          try do
            endpoint.call(conn, endpoint.init(opts))
          catch
            # The test may expect this exception, as assert_error_sent does.
            kind, reason ->
              write(row)
              :erlang.raise(kind, reason, __STACKTRACE__)
          end

        write(%{row | status: reply.status, answer_body: Base.encode64(reply.resp_body)})
        reply
    end
  end
end

defmodule LessTests.Formatter do
  use GenServer

  def init(_), do: {:ok, nil}

  def handle_cast({:test_finished, test}, state) do
    case test.state do
      {:excluded, _} -> :ok
      {:skipped, _} -> LessTests.write(["skipped", LessTests.id(test.tags)])
      nil -> LessTests.write(["passed", LessTests.id(test.tags)])
      _ -> LessTests.write(["failed", LessTests.id(test.tags)])
    end
    {:noreply, state}
  end

  def handle_cast({:suite_finished, _}, state) do
    LessTests.write("done")
    {:noreply, state}
  end

  def handle_cast(_, state), do: {:noreply, state}
end
