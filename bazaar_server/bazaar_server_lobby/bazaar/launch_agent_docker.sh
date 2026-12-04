#!/bin/bash
#usage: ./launch_agent_docker.sh roomname roomID condition [numcols [width height]]

roomname=${1:-"Week_"};
roomID=$2;
condition=${3:-""}
cols=${4:-3};
width=${5:-300};
height=${6:-180};
rows=4;

jar_name= "talk"
agentdir="../agents/${roomname}agent/"

echo $agentdir
echo hello
echo $jar_name
echo bye
cd $agentdir
echo loading room $roomname$roomID;
echo condition:$condition;

x=$(( (($num-1) % $cols)*$width ))
y=$(( ((($num-1) / $cols)%rows)*$height ))

echo $cols across, $width x $height at $x, $y;

# echo nohup xvfb-run -a -e /dev/null java -Xmx128M -jar "${roomname}agent.jar" -room $roomname$(printf '%02d' $num) -out logs -x$x -y$y -condition "$condition" -launch &

# Agents whose properties/operation.properties says operation.implementation=python
# (or, as before, whose folder has an agent.py) run the Python port (pybazaar) instead
# of the jar. Set BAZAAR_AGENT_IMPL=java to run the jar anyway (or =python to require
# Python). PYBAZAAR_PYTHON is the interpreter with pybazaar's dependencies (set up in
# the Dockerfile); PYBAZAAR_SRC is pybazaar's source (mounted by docker-compose).
impl=${BAZAAR_AGENT_IMPL:-auto}
if [ "$impl" = "auto" ] && { [ -f agent.py ] || grep -Eq '^[[:space:]]*operation\.implementation[[:space:]]*[=:][[:space:]]*python[[:space:]]*$' properties/operation.properties 2>/dev/null; }; then
	impl=python
fi
if [ "$impl" = "python" ]; then
	pybazaar_python=${PYBAZAAR_PYTHON:-/opt/pybazaar-venv/bin/python}
	pybazaar_src=${PYBAZAAR_SRC:-/usr/bazaar/pybazaar/src}
	if [ -f agent.py ]; then entry=agent.py; else entry="-m pybazaar"; fi
	echo PYTHONPATH="$pybazaar_src" nohup $pybazaar_python $entry -room $roomname$roomID -out logs -x$x -y$y -condition "$condition" -launch
	PYTHONPATH="$pybazaar_src${PYTHONPATH:+:$PYTHONPATH}" nohup $pybazaar_python $entry -room $roomname$roomID -out logs -x$x -y$y -condition "$condition" -launch &
else
	echo nohup java -jar "${roomname}agent.jar" -room $roomname$roomID -out logs -x$x -y$y -condition "$condition" -launch &

	nohup java -jar "${roomname}agent.jar" -room $roomname$roomID -out logs -x$x -y$y -condition "$condition" -launch &
fi
