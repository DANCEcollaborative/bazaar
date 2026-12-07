#!/bin/bash
# usage: chat_log.sh ROOM_NAME
#
# Run by ChatLogHandler (process_path=../../processes/chat_log.sh) from an agent's
# runtime directory, e.g. JeopardyBigWGUAgent/runtime/. Exports ROOM_NAME's messages
# from the lobby database and writes the chat log to that runtime's chat_logs/ folder.
# (A second argument, the old agent_directory property, is accepted and ignored.)
ROOM_PREFIX=$1
AGENT_DIR=$(pwd)
cd "$(dirname "$0")"
chmod 777 /mysql-files
mysql -u root -psmoot -h nodechat  -P 3306 <<MYSQL_QUERY
USE nodechat
SELECT 'type', 'username', 'useraddress', 'userid', 'timestamp', 'roomname', 'content' UNION ALL SELECT type,username,useraddress,userid,timestamp,'$ROOM_PREFIX' AS roomname,REPLACE(content,'"',"'") AS content FROM message JOIN (SELECT id FROM room WHERE name = '$ROOM_PREFIX') subquery ON subquery.id = message.roomid INTO OUTFILE '/mysql-files/$ROOM_PREFIX.csv' FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '"'
MYSQL_QUERY
yesterday=$(date +%m/%d/%y -d "yesterday")
python3 chat_logs.py /mysql-files/$ROOM_PREFIX.csv $ROOM_PREFIX --startdate $yesterday --starttime '00'
# rm /mysql-files/$ROOM_PREFIX.csv
mkdir -p "$AGENT_DIR/chat_logs"
mv *.csv "$AGENT_DIR/chat_logs"
