# pybazaar

A Python 3 port of the Bazaar / Basilica2 agent framework (`BasilicaCore`,
`BaseAgent`, `SocketIOClient`, …). Agents are built from the **same**
`agent.xml` and `properties/*.properties` files as the Java agents, so an
agent's `runtime/` folder works with either implementation.

Status: **Phase 2**: the core framework, the TuTalkSlim dialogue engine and
the tutorial-dialogue behaviours. Two agents run end to end over Socket.IO:

* [`../PyEchoAgent`](../PyEchoAgent), a minimal example;
* [`../JeopardyBigWGUAgent`](../JeopardyBigWGUAgent): choosing a question,
  accepting it and answering it all work. Its plan, prompts and social
  behaviours are Phases 3–4, and are skipped with an error in the log for now.

## Setup and tests

```bash
cd pybazaar
python3 -m venv .venv
.venv/bin/pip install -e ".[test]"
.venv/bin/python -m pytest
```

## Run the echo agent

```bash
pybazaar/.venv/bin/python PyEchoAgent/runtime/agent.py -room echo01 -launch
```

It accepts the same flags `launch_agent_docker.sh` passes to the Java jars
(`-room -condition -launch -out -x -y`). Set the server in
`PyEchoAgent/runtime/properties/WebsocketChatClient.properties`. For a local
server without Docker, run `python pybazaar/tests/mock_lobby.py 8300` and point
`socket_url` at `http://127.0.0.1:8300`.

## Run the Jeopardy agent

```bash
pybazaar/.venv/bin/python JeopardyBigWGUAgent/runtime/agent.py -room jeopardybigwgu01 -launch
```

It uses the jar's own `agent.xml`, `properties/`, `dialogues/` and
`dictionaries/`. The Python behaviours are in `runtime/listeners/jeopardy.py`,
loaded through `operation.python_modules` in `operation.properties` (Java
ignores that key).

## Java → Python map

| Java | Python |
|---|---|
| `core.Component` (thread + polled queue) | `core.component.Component` (asyncio task + queue) |
| `core.Agent`, `factory.AgentFactory` | `core.agent.Agent`, `make_agent_from_xml` |
| `Class.forName(...)` | `core.registry.resolve` / `@register("java.Name")` |
| `java.util.Properties` | `util.properties` (same file format) |
| `System.getProperty` (e.g. conditions) | `util.sysprops` |
| `basilica2.util.Timer` / `TimeoutReceiver` | `util.timer.Timer` (calls `timed_out(id)`) |
| `BasilicaAdapter` (`getPreprocessorEventClasses` …) | `agents.listeners.adapter.BasilicaAdapter` (`preprocessor_event_classes` …) |
| `InputCoordinator`, `OutputCoordinator`, `StateMemory`, `State` | `agents.components.*`, `agents.data.state` |
| `PriorityEvent`, `PrioritySource`, `BlacklistSource` | `agents.priority` |
| `WebsocketChatClient` (socket.io-client-java) | `socketchat.websocket_chat_client` (python-socketio 5.x) |
| `BaseAgentOperation` / `NewAgentRunner` | `agents.operation` (headless only) |
| `MessageAnnotator` (`dictionaries/**/*.txt`) | `agents.listeners.message_annotator` |
| TuTalkSlim `edu.cmu.cs.lti.tutalk.script` / `.slim` | `tutalk.script` / `tutalk.slim` |
| `basilica2.tutor.events`, `TutorialTriggerWatcher` | `tutor.events`, `tutor.listeners.tutorial_trigger_watcher` |
| dialogue config (`dialogues-example.xml`) | `tutor.dialogs.load_dialogs` |

Method names are snake_case versions of the Java ones (`addProposal` →
`add_proposal`). Handlers may be `async def`.

## Writing an agent

1. Copy `PyEchoAgent/runtime`.
2. Put behaviours in `listeners/*.py`, each class decorated with
   `@register("<the class name used in operation.properties>")`.
3. List the modules in `operation.python_modules` and the classes in
   `operation.preprocessors` / `operation.listeners`.

## Differences from Java to know about

* Classes named in config that aren't ported yet are **skipped with an error
  log** rather than crashing (Java does the same for missing listener classes).
  For example, building the Jeopardy `agent.xml` today skips `WhiteboardActor`.
* Each component still handles one event at a time, but all components share one
  thread, so there's no `synchronized`.
* Within one incoming event, derived events (`add_preprocessed_event`) are
  handled in insertion order; Java used a `HashSet` (unordered).
* `Agent.room_name` keeps everything after the first `_`; Java kept only the
  part up to the next `_`.
* Java regexes in dictionaries and scenarios are compiled with Python's `re`
  after translating Java's POSIX classes such as `\p{Punct}`
  (`util.javaregex`).
* TuTalk `<module kind="model">` classifiers aren't supported; they are ignored with a warning.
* The scenario loader keeps Java's quirks: tags are matched anywhere below
  their parent, `<initiation>` text that isn't a concept label is said
  literally (untrimmed), and a `<response>` with no `say` gives an empty
  feedback turn.
* Deliberate fix: in `JeopardyTutorActor`, a student turn that produces no
  tutor reply (e.g. a lone "what?", which matches TuTalk's built-in
  `_dont_know_` concept) keeps the tutor waiting for an answer. Java stopped
  listening there, so the question was stuck.
* Not ported yet: PSI/multimodal output to PSI, bot-message history listeners,
  `ImageEvent` (camera frames are ignored), XML-format logs (plain-text logs go to `runtime/logs/`).
