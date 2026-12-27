defmodule LessTests do
  @compile {:no_warn_undefined, [Phoenix, Phoenix.ConnTest]}

  def install(mod) do
    code =
      quote do
        import ExUnit.Callbacks
        setup context, do: LessTests.owner(context)
      end

    Code.eval_quoted(code, [], %{__ENV__ | module: mod, function: nil})
  end

  # Every ConnTest request ends in ConnTest.dispatch/5, also one from a helper module or with another @endpoint.
  # This changes the loaded copy of ConnTest and leaves the compiled file alone.
  def listen do
    mod = Phoenix.ConnTest

    with {^mod, beam, file} <- :code.get_object_code(mod),
         {:ok, {_, [abstract_code: {:raw_abstract_v1, forms}]}} <- :beam_lib.chunks(beam, [:abstract_code]) do
      args = for i <- 1..5, do: {:var, 1, :"Arg#{i}"}
      call = {:call, 1, {:remote, 1, {:atom, 1, __MODULE__}, {:atom, 1, :dispatch}}, args}
      ours = {:function, 1, :dispatch, 5, [{:clause, 1, args, [], [call]}]}

      forms =
        Enum.flat_map(forms, fn
          {:function, line, :dispatch, 5, clauses} -> [{:function, line, :original_dispatch, 5, clauses}, ours]
          {:attribute, line, :export, names} -> [{:attribute, line, :export, [{:original_dispatch, 5} | names]}]
          form -> [form]
        end)

      {:ok, ^mod, beam} = :compile.forms(forms, [])
      {:module, ^mod} = :code.load_binary(mod, file, beam)
    else
      _ -> raise "Cannot read Phoenix.ConnTest. Compile Phoenix with debug_info"
    end
  end

  # An atom names a controller action. Such a test has no route.
  def dispatch(conn, endpoint, method, path, body) when is_nil(endpoint) or is_atom(path) do
    Phoenix.ConnTest.original_dispatch(conn, endpoint, method, path, body)
  end

  def dispatch(conn, endpoint, method, path, body) do
    Process.put({__MODULE__, :endpoint}, endpoint)
    Phoenix.ConnTest.original_dispatch(conn, __MODULE__, method, path, body)
  end

  def id(tags) do
    "#{Path.relative_to_cwd(tags.file)}:#{tags.line}##{inspect(tags.module)}.#{tags.test}"
  end

  def owner(context) do
    name = id(context)
    list = System.get_env("LESSTESTS_EXPECT")

    # Mix selects by line, and a loop can put several tests on one line.
    if list && name not in String.split(File.read!(list), "\n") do
      write(["other", name])
      raise "This test shares a line with a picked test and is not on the list. This failure does not count"
    end

    Process.put(__MODULE__, name)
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

      name ->
        endpoint = Process.get({__MODULE__, :endpoint})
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

  # ExUnit starts its formatters before the first test.
  def init(_) do
    LessTests.listen()
    {:ok, nil}
  end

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
