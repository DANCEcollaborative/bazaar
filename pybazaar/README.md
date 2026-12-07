# pybazaar

A Python 3 port of the Bazaar / Basilica2 agent framework (`BasilicaCore`,
`BaseAgent`, `SocketIOClient`, …). Agents are built from the **same**
`agent.xml` and `properties/*.properties` files as the Java agents, so an
agent's `runtime/` folder works with either implementation.

Status: **Phase 5**: the core framework, the TuTalkSlim dialogue engine, the
tutorial-dialogue behaviours, macro-scripts (plans), the social behaviours, the
accountable-talk actors, and launching from the Docker lobby. Two agents run
end to end over Socket.IO:

* [`../PyEchoAgent`](../PyEchoAgent), a minimal example;
* [`../JeopardyBigWGUAgent`](../JeopardyBigWGUAgent): the whole plan (images,
  prompts, introductions, the game stage, the wrap-up and logout) and the
  questions, and its social moves (a friendly reply to a smiley, nudging a
  quiet student or group).

## Setup and tests

```bash
cd pybazaar
python3 -m venv .venv
.venv/bin/pip install -e ".[test]"
.venv/bin/python -m pytest
```

This runs pybazaar's own tests (`pybazaar/tests/`) and each agent's
(`PyEchoAgent/tests/`, `JeopardyBigWGUAgent/tests/`, listed in `testpaths` in
`pyproject.toml`). One agent's tests alone: `.venv/bin/python -m pytest ../JeopardyBigWGUAgent/tests`.

## Run an agent locally

There are three ways, depending on where the lobby runs. All of them use the
same agent folder and the same `socket_url=http://127.0.0.1:443`
(see [One `socket_url` for every machine](#one-socket_url-for-every-machine)).
Commands are run from the bazaar repo folder unless noted.

### 1. Inside the local Docker stack (closest to the server)

Start the stack:

```bash
cd bazaar_server
docker compose -f docker-compose-dev-apple-m1.yml up -d
```

* Agents start as they always have: the lobby runs `launch_agent_docker.sh`
  when a room opens. The script runs the Python version for agent folders whose
  `operation.properties` has `operation.implementation=python`, and the jar
  otherwise (see [How the Docker lobby starts agents](#how-the-docker-lobby-starts-agents)).
* Agents run from their `<Agent>/runtime/` folders, the same ones you run
  from on your Mac: the whole bazaar repo is mounted into the container at
  `/usr/bazaar`, so edits to properties, plans, `listeners/*.py` or pybazaar
  take effect at the agent's next launch.
  The lobby (`bazaar_server/`) comes from the same mount, so changes to its
  `.js` files need only a restart (`docker compose -f ... restart bazaar`).
  Changes to `Dockerfile.local`, `lobby/package.json` or `ha-proxy/haproxy.cfg`
  need a rebuild (`up -d --build bazaar front`).

To start an agent by hand without going through the lobby:

```bash
docker exec -d -w /usr/bazaar/bazaar_server/bazaar bazaar bash ./launch_agent_docker.sh jeopardybigwgu 01 ""
```

The arguments are the room name (the agent's folder name without `Agent`, in
any case), the room number and the conditions; this starts
`JeopardyBigWGUAgent/runtime/` in room `jeopardybigwgu01`. Its log goes to
`JeopardyBigWGUAgent/runtime/logs/`.

### 2. On your Mac, connected to the local Docker lobby

Handy for debugging: the agent runs in your terminal or IDE. With the Docker
stack running (and pybazaar set up as in [Setup and tests](#setup-and-tests)):

```bash
pybazaar/.venv/bin/python -m pybazaar --runtime JeopardyBigWGUAgent/runtime -room jeopardybigwgu01 -launch
```

* `http://127.0.0.1:443` works here too, because haproxy also accepts plain
  http on host port 443.
* From inside an agent's runtime folder, `--runtime` can be left out. With the
  venv active, `pybazaar` is the same as `python -m pybazaar`.
* It accepts the same flags `launch_agent_docker.sh` passes to the Java jars
  (`-room -condition -launch -out -x -y`).
* If a plan status file is left from an earlier run, it shows the "Keep going
  from last time?" dialog; `--plan-status resume` or `--plan-status restart`
  answers it in advance.
* Logs go to the agent's `runtime/logs/`.

### 3. Without Docker (mock lobby)

Start the stand-in chat server in one terminal:

```bash
pybazaar/.venv/bin/python pybazaar/tests/mock_lobby.py 8300
```

Then point the agent at it with the environment variable, so its properties
file needn't change:

```bash
BAZAAR_SOCKET_URL=http://127.0.0.1:8300 pybazaar/.venv/bin/python -m pybazaar --runtime PyEchoAgent/runtime -room echo01 -launch
```

The mock lobby only supports the basics (joining, chat, images), so it's for
quick checks rather than full sessions. `BAZAAR_SOCKET_URL` only affects
Python agents; Java agents read only their properties file.

### What a runnable agent folder needs

| File | Purpose |
|---|---|
| `agent.xml` | the agent's name and components |
| `properties/operation.properties` | which preprocessors and listeners to use; `operation.implementation=python` for Docker |
| `properties/<ClassName>.properties` | settings for each listener or actor |
| `properties/WebsocketChatClient.properties` | the two-line `socket_url` / `socket_suburl` file |
| `plans/`, `dialogues/`, `dictionaries/` | as the agent needs them |
| `listeners/<ClassName>.py` | only for classes of the agent's own, e.g. `JeopardyTutorActor.py` |

See [Writing an agent](#writing-an-agent) for details.

## The example agents

* `PyEchoAgent` is a minimal agent: it greets students and repeats what they
  say. Its two classes are in `runtime/listeners/PresenceGreeter.py` and
  `runtime/listeners/EchoActor.py`. Its tests are in `PyEchoAgent/tests/`.
* `JeopardyBigWGUAgent` runs the full Jeopardy activity with the jar's own
  `agent.xml`, `properties/`, `plans/`, `dialogues/` and `dictionaries/`. Its
  only Python code is its versions of two shared classes, kept in its own
  folder just as its Java versions are in its `src/`:
  * `runtime/listeners/JeopardyTutorActor.py`: the shared `TutorActor` with
    Jeopardy's defaults (settings in `runtime/properties/JeopardyTutorActor.properties`);
  * `runtime/listeners/JeopardyTutorTurnWatcher.py`: the shared
    `TutorTurnWatcher` with a 30 s response timeout (settings, if any, in
    `runtime/properties/JeopardyTutorTurnWatcher.properties`).

  Its tests are in `JeopardyBigWGUAgent/tests/`.

## How the Docker lobby starts agents

The lobby starts agents with `bazaar_server/bazaar/launch_agent_docker.sh ROOM NUM CONDITIONS`.
The script finds the agent's folder in the bazaar repo, mounted at
`/usr/bazaar` (`BAZAAR_AGENTS_ROOT`): the top-level folder whose name, ignoring
case, is `ROOM` + `agent`, with a `runtime/` folder. Room `jeopardybigwgu`
runs `JeopardyBigWGUAgent/runtime/`. A Java agent's jar goes in that
`runtime/` folder as `<room>agent.jar` (e.g. `jeopardybigwguagent.jar`; jars
are git-ignored). If the agent's `properties/operation.properties` has
`operation.implementation=python`, the script runs `python -m pybazaar` there
instead of the jar, with the same flags. Jeopardy has it. Java ignores the key,
so the same folder still works with the jar. (A folder with an `agent.py` script,
the older way, also runs in Python, through that script.)

* `BAZAAR_AGENT_IMPL=java` (in the `bazaar` container's environment) runs the
  jars even for Python agents; `=python` runs every agent in Python.
* The images (`Dockerfile`, `Dockerfile.local`) have a virtualenv at
  `/opt/pybazaar-venv` with pybazaar's dependency (python-socketio). The
  docker-compose files mount `pybazaar/` read-only at `/usr/bazaar/pybazaar`,
  so changes to pybazaar don't need an image rebuild; changes to its
  dependencies (`pyproject.toml`) need the same change in the Dockerfiles.
* Rebuild the images once to get the virtualenv and the lobby on port 443
  (`docker compose -f docker-compose-dev-apple-m1.yml up -d --build bazaar front`).
* The agent writes its log to `<Agent>/runtime/logs/`, as the jar does.
* Relative paths in properties files resolve the same way on your Mac and in
  the container: `../../processes/chat_log.sh` and `../../LightSide/` are the
  repo's `processes/` and `LightSide/` folders.

### One `socket_url` for every machine

Agents started by the lobby run in the `bazaar` container, next to the lobby,
and every lobby (`server_lobby_https*.js` on the servers, `server_bazaar_local.js`
locally) listens on port 443 (plain http) inside that container. So one value
works everywhere, for Java and Python agents alike:

```properties
socket_url=http://127.0.0.1:443
socket_suburl=/bazsocket/socket.io
```

Locally, haproxy also accepts plain http on host port 443 and forwards it to
the lobby, so an agent run on the Mac outside Docker can use the same value.

pybazaar agents also honour the `BAZAAR_SOCKET_URL` environment variable,
which the docker-compose files set for the `bazaar` container
(`http://127.0.0.1:443`). If set, it replaces `socket_url`, so the
connection for every Python agent can be changed in one place.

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
| `basilica2.tutor.listeners.TutorActor`, `TutorTurnWatcher` | `tutor.listeners.tutor_actor`, `tutor.listeners.tutor_turn_watcher` |
| dialogue config (`dialogues-example.xml`) | `tutor.dialogs.load_dialogs` |
| `PresenceWatcher`, `IntroductionsHandler`, `PromptTable` | `agents.listeners.presence_watcher`, `agents.listeners.introductions_handler`, `agents.data.prompt_table` |
| `plan.PlanExecutor`, `Plan`/`Stage`/`Step` | `agents.listeners.plan.executor`, `agents.listeners.plan.plan` |
| `PromptStepHandler`, `GreetStepHandler`, `WhiteboardStepHandler`, `ChatLogHandler`, `LogoutStepHandler` | `agents.listeners.plan.handlers` |
| `basilica2.social.listeners.ActivityTracker`, `StrategyScoreComputer`, `RuleBasedTriggerComputer`, `SocialController` | `social.listeners.*` |
| `basilica2.social.events`, `StrategyScores`, `TurnCounts` | `social.events`, `social.data` |
| `basilica2.accountable.listeners.AbstractAccountableActor`, `RevoiceActor`, `SayMoreActor`, `AgreeDisagreeActor`, `AskForExplanationActor` | `accountable.listeners.abstract_accountable_actor`, `accountable.listeners.actors` |
| `dadamson.words.SynonymSentenceMatcher` (+ JWI WordNet) | `accountable.sentence_matcher`, `accountable.wordnet` |

Method names are snake_case versions of the Java ones (`addProposal` →
`add_proposal`). Handlers may be `async def`.

## Writing an agent

Most agents need no Python code. An agent folder holds:

| File | What it sets |
|---|---|
| `agent.xml` | the agent's name (`<agent name="...">`) and its components (copy one from another agent; usually only the name changes) |
| `properties/operation.properties` | the preprocessors and listeners to use, by class name; the room, the conditions; `operation.implementation=python` for Docker |
| `properties/<ClassName>.properties` | settings for each listener or actor (file name = the class's short name) |
| `properties/WebsocketChatClient.properties` | the chat server |
| `plans/` | the plan (`plan.xml`) and its prompts (`*_prompts.xml`), for `PlanExecutor` |
| `dialogues/` | tutorial dialogues: the list (`dialogues-example.xml`) and the TuTalk scenarios, for `TutorActor` |
| `dictionaries/` | word lists for `MessageAnnotator` |

For example, a tutoring agent with no code of its own
(`tests/test_shared_tutor.py` runs one):

```properties
operation.agentdefinition=agent.xml
operation.conditions=tutorial_trigger
operation.envlistener=client
operation.implementation=python
operation.preprocessors=basilica2.agents.listeners.PresenceWatcher,\
    basilica2.agents.listeners.MessageAnnotator,\
    basilica2.tutor.listeners.TutorialTriggerWatcher,\
    basilica2.tutor.listeners.TutorTurnWatcher
operation.listeners=basilica2.tutor.listeners.TutorActor,\
    basilica2.agents.listeners.plan.PlanExecutor
```

Every class in the [Java → Python map](#java--python-map) can be named this
way, by its Java name. Run `python -c "from pybazaar.core.registry import
registered_names; print(*registered_names(), sep='\n')"` for the full list.

The tutor classes have settings for behaviour that Java put in per-agent
copies, so an agent can choose it in `TutorActor.properties` /
`TutorTurnWatcher.properties` instead of needing its own class:

| Property | Generic default | Jeopardy's | Meaning |
|---|---|---|---|
| `answerOnce` | false | true | each dialogue can be accepted only once; asking again gets `alreadyanswered` |
| `alreadyanswered` | "Oops! This question has already been answered…" | same | |
| `tutorMessagePriority` | 0.75 | 0.5 | priority of the tutor's turns |
| `giveUpOnNoMatch` | true | false | after (number of students + 2) unmatched answers, carry on as if unanticipated |
| `requestpokeprompt` | "I am waiting for your response to start…" | "You can do it!" | |
| `responsepokeprompt` | "Can you rephrase your response?" | "...?" | |
| `tutorResponseTimeout` (watcher) | 60 | 30 | seconds of silence before moving on |
| `burstSeconds` (watcher) | 5 | 5 | student turns are gathered for this long before the tutor evaluates them |
| `episodeLog` (watcher) | `behaviors/episodes/{agent}.episodes.txt` | same | empty turns it off |

The Java ones (`timeout1`, `timeout2`, `start_anyways`, `dialogue_config_file`,
`dialogue_folder`, `goaheadprompt`, `dontknowprompt`, `moveonprompt`,
`tutorTimeout`, `interruptForNewDialogues`) work as in Java.

### Agents with their own behaviours

Everything that belongs to one agent stays in that agent's folder; pybazaar
holds only shared code. When an agent needs its own version of a shared class,
or a behaviour of its own:

1. Put each class in its own file in `runtime/listeners/`, named exactly
   after the class: `JeopardyTutorActor` goes in `listeners/JeopardyTutorActor.py`.
   Its settings file has the same name with `.properties`:
   `properties/JeopardyTutorActor.properties`. The `listeners/` folder needs
   an `__init__.py` (it can be empty).
2. Name the class in `operation.properties` by any dotted name ending in the
   class name, e.g. `basilica2.myagent.listeners.JeopardyTutorActor` (the Java
   name, so the same file works for the jar). pybazaar looks for it in the
   agent's `listeners/` folder; nothing else needs configuring.
3. To change a shared class, subclass it and change its `DEFAULTS` or override
   methods. For example, `listeners/JeopardyTutorActor.py`:

   ```python
   from pybazaar.tutor.listeners.tutor_actor import TutorActor

   class JeopardyTutorActor(TutorActor):
       DEFAULTS = {**TutorActor.DEFAULTS, "answerOnce": True, "tutorMessagePriority": 0.5}
   ```

4. Put the agent's tests in `<Agent>/tests/` and add that folder to `testpaths`
   in `pybazaar/pyproject.toml`. `pybazaar/tests/mock_lobby.py` has a stand-in
   chat server and helpers (`free_port`, `wait_for`, `forget_agent_modules`).

Docker runs the same `runtime/` folder, so there is nothing to copy.

`PyEchoAgent` is a minimal example (`listeners/PresenceGreeter.py`,
`listeners/EchoActor.py`). A module with another name, or holding several
classes, isn't found this way; list it in `operation.python_modules`
(e.g. `operation.python_modules=listeners.helpers`) and decorate each class with
`@register("<the name used in operation.properties>")`.

If a behaviour would be useful to other agents, put it in pybazaar instead
and add its Java name to `_BUILTIN` in `core/registry.py`.

## Differences from Java to know about

* Classes named in config that aren't ported yet are **skipped with an error
  log** rather than crashing (Java does the same for missing listener classes).
  For example, the Jeopardy agent skips `QuestionsHandler`, `Register` and
  `PromptActor`, which have no Java source in this repo either.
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
* Deliberate fix: in `TutorActor` (and so `JeopardyTutorActor`), a student turn that produces no
  tutor reply (e.g. a lone "what?", which matches TuTalk's built-in
  `_dont_know_` concept) keeps the tutor waiting for an answer. Java stopped
  listening there, so the question was stuck.
* Plans can resume after a restart: finished steps and stages are appended to
  `planstatus/<agent name>_<room>.planstatus.txt`. When a relaunch in the same
  room finds that file, it shows the same dialog as Java: "There's already a plan
  status file - Keep going from last time?" "No" starts the plan over; Yes or
  Cancel skips the steps listed. Without a display (e.g. over SSH) it asks in
  the terminal; with neither (e.g. under Docker) it keeps going without asking,
  as Java does in hands-free mode. `--plan-status resume` or
  `--plan-status restart` answers the question in advance.
* A plan step whose type has no ported step handler is skipped with a warning.
  Java waited at such a step until its timeout, or forever without one.
  Not ported yet: `dialogue`, `listen`, `gated`, `process` and the rarer step
  types, and `PresenceWatcher`'s `use_catch_up`.
* `WhiteboardActor` is a no-op placeholder. Images are sent by the chat client
  (`sendimage`), which is also how the Java agent shows them in the lobby.
* Output pacing is the same as Java: at most one proposal is published every
  2 s (`OutputCoordinator.DEFAULT_DELAY`, which tests lower), and a prompt
  holds back other output for about its reading time.
* Social behaviours: before the agent has said anything, its social-turn
  ratio is 0/0, so `RuleBasedTriggerComputer` doesn't trigger (as in Java).
  `SocialController` appends each move to
  `behaviors/tutor/<agent>.tutorbehaviors.txt` only if that folder exists; Java
  logged an error on every move when it didn't. `social_condition` and
  `participation_condition` are also read from `SocialController.properties`
  (Java read them only from system properties; the defaults are the same).
  `ActivityTracker`'s 3-minute pulse and dormant-group threshold can be set in
  an optional `ActivityTracker.properties` (`activity_prompt_pulse` in minutes,
  `group_activity_min_threshold`). `ModelBasedTriggerComputer` and
  `SocialStepHandler` aren't ported.
* Accountable talk: each actor only makes its move when its `condition_flag`
  (`revoice`, `say_more`, `agree`, `explain_other`) is one of the agent's
  conditions; otherwise it only annotates candidate messages. As in Java,
  creating one shrinks the shared `RollingWindow` to the last 5 seconds,
  which affects every listener that counts recent events. The rolling window
  runs on the agent clock (`util.timer.current_time_millis`), so it speeds up
  with `set_time_scale` like the timers do; Java used the system clock.
  The sentence matcher reproduces Java's results exactly (checked against
  the Java code on about 4,400 recorded calls, `tests/test_sentence_matcher.py`),
  including its Snowball stemmer and WordNet lookups, which are read
  directly from the agent's `dict/` folder (no extra packages). As in Java,
  `use_wordnet=false` turns off all synonym lookups, not just WordNet.
  Not ported: `AgreementActor`, `RevoicingActor`, `PressForReasoningActor`,
  `AskForRestateActor`, `MissingTopicReactor`, `RevoicableWatcher` and the
  listen step handlers.
* Not ported yet: PSI/multimodal output to PSI, bot-message history listeners,
  `ImageEvent` (camera frames are ignored), XML-format logs (plain-text logs go to `runtime/logs/`).
