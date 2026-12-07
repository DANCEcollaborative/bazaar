#!/bin/bash
#usage: ./launch_agent_docker.sh roomname roomID condition [numcols [width height]]

roomname=${1:-"Week_"};
roomID=$2;
condition=${3:-""}
cols=${4:-3};
width=${5:-300};
height=${6:-180};
rows=4;

jar_name="talk"
# Agents run from the runtime/ folder of their top-level directory in the bazaar repo,
# which docker-compose mounts at BAZAAR_AGENTS_ROOT (default /usr/bazaar). The room
# name picks the directory, ignoring case: room "jeopardybigwgu" runs
# JeopardyBigWGUAgent/runtime/ (where a Java agent's jar is jeopardybigwguagent.jar).
agents_root=${BAZAAR_AGENTS_ROOT:-/usr/bazaar}
wanted=$(echo "${roomname}agent" | tr '[:upper:]' '[:lower:]')
agentdir=""
for d in "$agents_root"/*/; do
	name=$(basename "$d")
	if [ "$(echo "$name" | tr '[:upper:]' '[:lower:]')" = "$wanted" ] && [ -d "$d/runtime" ]; then
		agentdir="${d%/}/runtime"
		break
	fi
done
if [ -z "$agentdir" ]; then
	echo "no agent folder for room '$roomname': expected $agents_root/<${roomname}agent, any case>/runtime/" >&2
	exit 1
fi

echo $agentdir
echo hello
echo $jar_name
echo bye
cd "$agentdir"
echo loading room $roomname$roomID;
echo condition:$condition;

x=$(( (($num-1) % $cols)*$width ))
y=$(( ((($num-1) / $cols)%rows)*$height ))

echo $cols across, $width x $height at $x, $y;

# echo nohup xvfb-run -a -e /dev/null java -Xmx128M -jar "${roomname}agent.jar" -room $roomname$(printf '%02d' $num) -out logs -x$x -y$y -condition "$condition" -launch &

# echo nohup java -jar "${roomname}agent.jar" -room $roomname$roomID -out logs -x$x -y$y -condition "$condition" -launch &

# nohup java -jar "${roomname}agent.jar" -room $roomname$roomID -out logs -x$x -y$y -condition "$condition" -launch &

exec java -jar "${roomname}agent.jar" -room $roomname$roomID -out logs -x$x -y$y -condition "$condition" -launch
