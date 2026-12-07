FROM eclipse-temurin:8-jdk-jammy

# Install maven
RUN apt-get update
RUN apt-get install -y netcat-openbsd screen vim wget

RUN curl -sL https://deb.nodesource.com/setup_20.x | bash -
RUN apt-get install -y nodejs
RUN apt-get update && apt-get install -y default-mysql-client
RUN apt-get install -y python3 python3-venv

# Python port of the agent framework (pybazaar): a virtualenv with its dependencies.
# pybazaar's own source comes from the bazaar repo, which docker-compose mounts at
# /usr/bazaar, so changes to it don't need a rebuild. Keep this in step with
# pybazaar/pyproject.toml.
RUN python3 -m venv /opt/pybazaar-venv \
 && /opt/pybazaar-venv/bin/pip install --no-cache-dir "python-socketio[asyncio-client]>=5.11,<6" "aiohttp>=3.9" "Pillow>=10"
ENV PYBAZAAR_PYTHON=/opt/pybazaar-venv/bin/python
ENV PYBAZAAR_SRC=/usr/bazaar/pybazaar/src
# Agents run from <Agent>/runtime/ folders of the bazaar repo (see bazaar/launch_agent_docker.sh).
ENV BAZAAR_AGENTS_ROOT=/usr/bazaar

# The lobby lives at /usr/bazaar/bazaar_server, where it is in the repo, because
# docker-compose mounts the whole bazaar repo over /usr/bazaar. Its node modules go in
# /usr/node_modules, outside that mount; Node finds them by searching parent folders.
# (Don't run npm install in the repo's bazaar_server/lobby: a host node_modules there
# would be used instead.)
WORKDIR /usr/bazaar/bazaar_server/

COPY . ./

RUN cd lobby && npm install && mv node_modules /usr/node_modules

EXPOSE 443 444 5555

# ENV DEBUG=*
# ENV DEBUG=socket.io*
ENV DEBUG=io*,-socket.io-parser,-socket.io:client,-socket.io:socket,-engine:*

CMD ["sh","-c","while ! nc -z nodechat 3306; do echo sleeping; sleep 1; done; bash ./runLobby"]
