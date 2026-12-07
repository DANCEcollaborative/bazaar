// const express = require('express');
// const app = express();

// const mysql      = require('mysql');
// const mysql_auth = {
//       host     : 'nodechat',
//       user     : 'root',
//       password : 'smoot',
//       port     : 3306
//     };
// const connection;
const winston    = require('winston');
const bodyParser = require('body-parser');
const {pool, promisePool} = require('./database')
const {Worker, isMainThread} = require('worker_threads');

const lti = require('ims-lti');

const { EventHubConsumerClient } = require("@azure/event-hubs");
const { ContainerClient } = require("@azure/storage-blob");    
const { BlobCheckpointStore } = require("@azure/eventhubs-checkpointstore-blob");

const connectionString = "";    
const eventHubName = "useractions";
const consumerGroup = "$Default"; // name of the default consumer group
const storageConnectionString = "";
const containerName = "eventhubcheckpoints";

const consumer_key = "BazaarLTI";
const consumer_secret = "BLTI";
const localPort = 443;
const localHost = '0.0.0.0';
const localURL = "/bazaar";

//variables for grading
// const url = require('url');
const request = require('request');
const OAuth   = require('oauth-1.0a');
const Crypto = require("crypto");

const app = require('express')();
const server = require('http').createServer(app);
const io = require('socket.io')(server, {path: '/bazsocket', allowEIO3: true, pingTimeout: 20000});
const path = require('path'); 

server.listen(localPort);

const generateXML = function(lis_result_sourcedid , curScore){
    const result = '<?xml version = "1.0" encoding = "UTF-8"?>'
               + '<imsx_POXEnvelopeRequest xmlns = "http://www.imsglobal.org/services/ltiv1p1/xsd/imsoms_v1p0">'
               + '<imsx_POXHeader>'
               + '<imsx_POXRequestHeaderInfo>'
               + '<imsx_version>V1.0</imsx_version>'
               + '<imsx_messageIdentifier>99999999123</imsx_messageIdentifier>'
               + '</imsx_POXRequestHeaderInfo>'
               + '</imsx_POXHeader>'
               + '<imsx_POXBody>'
               + '<replaceResultRequest>'
               + '<resultRecord>'
               + '<sourcedGUID>'
               + '<sourcedId>' + lis_result_sourcedid + '</sourcedId>'
               + '</sourcedGUID>'
               + '<result>'
               + '<resultScore>'
               + '<language>en</language>'
               + '<textString>' + curScore + '</textString>'
               + '</resultScore>'
               + '</result>'
               + '</resultRecord>'
               + '</replaceResultRequest>'
               + '</imsx_POXBody>'
               + '</imsx_POXEnvelopeRequest>';
    return result;
}

function sleep(milliseconds) {
//console.log("sleep start");
  const start = new Date().getTime();
  while (1) {
    if ((new Date().getTime() - start) > milliseconds){
      break;
    }
  }
//console.log("sleep over");
}

const generateRequest = function(Url,lis_result_sourcedid,curScore){
    const postHead = {
        url: Url,
        method: 'POST',
        'content-type': 'application/xml',
        data: generateXML(lis_result_sourcedid,curScore)
    };

    return postHead;
}

// app.use(bodyParser.urlencoded());
app.use(bodyParser.urlencoded({ extended: true }));
app.use(require('express').json({ limit: '10mb' }));

// Adding content security policy
app.use(function(req, res, next) {
    res.setHeader("Content-Security-Policy", "default-src 'self' https://docs.google.com/ https://erebor.lti.cs.cmu.edu:* https://bazaar.lti.cs.cmu.edu:* https://bree.lti.cs.cmu.edu:* https://forum.lti.cs.cmu.edu:* https://collab.lti.cs.cmu.edu:* https://cdn.jsdelivr.net/gh/DANCECollaborative/ https://exodar.oli.cmu.edu/baz/static/ https://vlab-chatbot.vercel.app/; connect-src 'self' ws://bazaar.lti.cs.cmu.edu/bazsocket/ ws://bree.lti.cs.cmu.edu/bazsocket/ http://bazaar.lti.cs.cmu.edu/bazsocket/ http://bree.lti.cs.cmu.edu/bazsocket/ wss://bazaar.lti.cs.cmu.edu/bazsocket/ wss://bree.lti.cs.cmu.edu/bazsocket/ https://bazaar.lti.cs.cmu.edu/bazsocket/ https://bree.lti.cs.cmu.edu/bazsocket/ http://bazaar.lti.cs.cmu.edu/local/bazsocket/ http://bree.lti.cs.cmu.edu/local/bazsocket/ wss://bazaar.lti.cs.cmu.edu/local/bazsocket/ wss://bree.lti.cs.cmu.edu/local/bazsocket/ https://bazaar.lti.cs.cmu.edu/ https://bree.lti.cs.cmu.edu/ https://cdn.jsdelivr.net/gh/DANCECollaborative/ wss://128.2.204.249:40001; style-src 'self' https://cdn.jsdelivr.net https://fonts.googleapis.com/css https://cdn.jsdelivr.net/gh/DANCECollaborative/ https://rawgit.com/gtomar/ 'unsafe-inline'; script-src 'self' https://cdn.socket.io/3.1.1/socket.io.min.js https://ajax.googleapis.com/ajax/libs/jquery/1.7.1/jquery.min.js https://rawgit.com/gtomar/ https://rawgit.com/marinawang/ https://cdnjs.cloudflare.com/ajax/libs/socket.io/ https://cdn.jsdelivr.net 'unsafe-inline'; font-src 'self' https://fonts.gstatic.com/ https://cdn.jsdelivr.net/npm/katex@0.19.1/dist/fonts/; img-src * data:; frame-src 'self' https://sketchfab.com/ https://colab.research.google.com/ https://docs.google.com/ https://vlab-chatbot.vercel.app/");
    return next();
});

app.get('/room_status_all', async (req, res) => {
  //console.log("app.get('/room_status_all')");
  const query = 'SELECT name from nodechat.room where name like "normaldist%"';
  // console.log(query);
  try {
    const [rows, fields] = await promisePool.query(query);
    let num_list = "";
    for (var i = 0; i < rows.length; i++) num_list += "<p>" + rows[i].name + "</p>";
    res.send("<body>" + num_list + "</body>");
  } catch (err) {
  //console.log(err);
    res.send(500, "<body><h2>Error</h2><p>Couldn't fetch data</p></body>");
  }

});

app.get('/room_status*', async (req, res) => {
  //console.log("app.get('/room_status*')");
  const query = 'SELECT name from nodechat.room where name like "normaldist%"';
  // console.log(query);
  try {
    const [rows, fields] = await promisePool.query(query);
    let num_list = "";
    for (var i = 0; i < rows.length; i++) num_list += "<p>" + rows[i].name + "</p>";
    res.send("<body>" + num_list + "</body>");
  } catch (err) {
  //console.log(err);
    res.send(500, "<body><h2>Error</h2><p>Couldn't fetch data</p></body>");
  }

});

app.get('/welcome*', async (req, res) => {
  //console.log("Welcome");
    res.sendFile(__dirname + ath.join(__dirname, './html_pages/' + '/welcome.html'));
});


// May call setTeam_ to launch an agent 
app.get('/login*', async (req, res) => {
//console.log("Enter app.get /login");
  teamNumber = 0;
  logger = winston.createLogger({
    transports: [
      new (winston.transports.Console)()]
  });

  const query = 'INSERT INTO nodechat.consent (roomname, userid, consent) VALUES (' + promisePool.escape(req.query.roomName + req.query.roomId) + ',' + promisePool.escape(req.query.id) + ',' + (req.query.consent !== "undefined" && req.query.consent == "agree" ? 1 : 0) + ')';
  // console.log(query);
  try {
    await promisePool.query(query);
  } catch (err) {
  //console.log("error from db room insert " + err);
  }

  if (1) {        								// if(1) is always true? 
    teamNumber = req.query.roomId;
    setTeam_(teamNumber, req, logger, res);
  }
//console.log("Exit app.get /login");
});


// May launch an agent directly -- IS THIS USED? 
app.post('/login*', async (req, res) => {
   console.log("*** YES, THIS app.post(/login IS USED ***");
  teamNumber = 0;
  logger = winston.createLogger({
    transports: [
      new (winston.transports.Console)()]
  });

  // console.log("SELECT count from nodechat.room_prefix" + ' where name=' + req.query.roomName);
  try {
    let [rows, fields] = null;
    try {
      [rows, fields] = await promisePool.query("SELECT count from nodechat.room_prefix"
        + ' where name=' + promisePool.escape(req.query.roomName));
    } catch (err) {
      throw new Error("Couldn't fetch data for room " + req.query.roomName);
    }
    if (rows.length === 0) {
      // console.log('insert into nodechat.room_prefix set name=' + req.query.roomName + ', created=NOW(), comment="auto-created", count=1;');
      try {
        await promisePool.query('insert into nodechat.room_prefix set name=' + promisePool.escape(req.query.roomName) + ', created=NOW(), comment="auto-created", count=1;');
      } catch (err) {
        throw new Error("Couldn't create room " + req.query.roomName);
      }
    } else {
      teamNumber = rows[0].count;
      // console.log('count : ' + teamNumber);
      // console.log('users : ' + numUsers);
      if ((!(req.query.roomName + pad(teamNumber, 2) in numUsers)) || numUsers[req.query.roomName + pad(teamNumber, 2)] <= 0) {
        teamNumber = teamNumber + 1;
        // console.log('increased count : ' + teamNumber);
        // console.log('update nodechat.room_prefix set count=' + teamNumber + ' where name=' + req.query.roomName);
        try {
          await promisePool.query('insert into nodechat.room_prefix set name=' + promisePool.escape(req.query.roomName) + ', created=NOW(), comment="auto-created", count=1;');
        } catch (err) {
          throw new Error("Couldn't update count for room " + req.query.roomName);
        }
        numUsers[req.query.roomName + pad(teamNumber, 2)] = 0;
      //console.log("exec ../bazaar/launch_agent_docker.sh " + req.query.roomName + " " + teamNumber + ' "none"');
        exec("../bazaar/launch_agent_docker.sh " + req.query.roomName + " " + teamNumber + ' "none"', puts);
        sleep(5000);
        setTeam(teamNumber, req, logger, res);
      } else {
        setTeam(teamNumber, req, logger, res);
      }
      // console.log("successful");
    }
  } catch (err) {
  //console.log(err);
    res.send(500, header_stuff + "<body><h2>Error</h2><p>" + err.message + "':</p><pre>" + err + "</pre></body>");
  }
//console.log("Exit app.post /login");

});

app.post('/forward_oais_msg', async (req, res) => {

    console.log("socket.on('forward_oais_message')");
    console.log(req.query.room);
    console.log(req.query.username);
    console.log(req.query.msg);
    parsedMsg = "multimodal:::true;%;from:::OPEBot;%;to:::group;%;speech:::" + decodeAndFixString(req.query.msg);
    console.log(parsedMsg)
    io.sockets.in(req.query.room).emit('sendchat', req.query.username, parsedMsg);
    io.sockets.in(req.query.room).emit('updatechat', req.query.username, parsedMsg);
 
    res.status(200).send("OAIS Message received");
});


// ---------------------------------------------------------------------------
// CAMERA API ROUTES
// iPhone camera.html POSTs frames here; they are relayed into the Socket.IO
// room as multimodal updatechat messages so WebsocketChatClient receives them.
// ---------------------------------------------------------------------------

// How often the iPhone should capture and POST a frame (ms).
const CAMERA_UPLOAD_INTERVAL_MS = 10000;

// Per (room, cameraUsername) frame counter so Bazaar can detect dropped
// frames separately for each camera active in a room.
const cameraFrameCounts = {};   // { [`${roomName}::${cameraUsername}`]: number }

// ---------------------------------------------------------------------------
// GET /bazaar/api/camera/health
// camera.js calls this once on startup to learn the upload interval.
// ---------------------------------------------------------------------------
app.get('/bazaar/api/camera/health', (req, res) => {
    console.log('[CAMERA] GET /bazaar/api/camera/health');
    res.json({ cameraUploadIntervalMs: CAMERA_UPLOAD_INTERVAL_MS });
});


// ---------------------------------------------------------------------------
// POST /bazaar/api/camera/session
// camera.js calls this when the user presses "Start camera".
// Body: { sessionId: string }  — sessionId is the Socket.IO room name.
// ---------------------------------------------------------------------------
app.post('/bazaar/api/camera/session', (req, res) => {
    const { sessionId } = req.body || {};

    if (!sessionId || typeof sessionId !== 'string' || !sessionId.trim()) {
        return res.status(400).json({ error: 'sessionId is required.' });
    }

    const room = sessionId.trim();

    console.log(`[CAMERA] Session paired: room="${room}"`);
    res.status(200).json({ ok: true, sessionId: room });
});


// ---------------------------------------------------------------------------
// POST /bazaar/api/camera/frame
// camera.js posts one JPEG frame here every CAMERA_UPLOAD_INTERVAL_MS ms.
//
// Body:
//   {
//     sessionId:   string,            // Socket.IO room name
//     imageBase64: string,            // JPEG as base64 (no data: prefix)
//     mimeType:    string,            // "image/jpeg"
//     width:       number,
//     height:      number,
//     problemId:   string | undefined // optional hint for the agent
//   }
//
// The frame is relayed into the room as a multimodal updatechat message.
// WebsocketChatClient's existing .on("updatechat") listener receives it.
// ---------------------------------------------------------------------------
// ---------------------------------------------------------------------------
// Username that the Java tutoring agent (WebsocketChatClient) connects to the
// room as. 
const BOT_USERNAME = 'OPEBot';

// ---------------------------------------------------------------------------
// Username camera.js's own Socket.IO connection joins the room as. Matches
// the "Camera" + User ID prefix camera.js uses (see CAMERA_USERNAME_PREFIX
// in camera.js). Frame broadcasts below look up the camera client's actual
// joined username by this prefix rather than hardcoding one, so the sender
// identity always matches whichever User ID was entered on camera.html.
const CAMERA_USERNAME_PREFIX = 'Camera_';

// Finds the username the camera client actually joined `room` under (i.e.
// the first username in that room starting with CAMERA_USERNAME_PREFIX).
// Falls back to the bare prefix if the camera client hasn't joined yet
// (e.g. a frame POST that raced ahead of the socket's 'adduser' join).
// function findCameraUsername(room) {
//     const roomUsernames = usernames[room];
//     if (roomUsernames) {
//         const match = Object.keys(roomUsernames).find(name => name.startsWith(CAMERA_USERNAME_PREFIX));
//         if (match) return match;
//     }
//     return CAMERA_USERNAME_PREFIX;
// }

// Emit a message to only the socket(s) in `room` whose username matches
// BOT_USERNAME, instead of broadcasting to the whole room.
// Falls back to logging a warning (and sending nothing) if no matching
// socket is found, rather than silently blasting the image to everyone.
function emitToAgentOnly(room, event, ...args) {
    // Look the recipient up by username via user_sockets (room -> username -> socket)
    // instead of going through io.sockets.adapter.rooms / io.sockets.sockets.get(socketId).
    // That id-based path silently misses sockets whose socket.id was reassigned to a
    // custom (possibly undefined) id in addUser -- e.g. socket.id = id -- which happens
    // BEFORE socket.join(room), so the adapter ends up registering the room membership
    // under the wrong/undefined id. user_sockets is keyed by username, not socket.id,
    // so it finds the socket regardless of what its .id property currently holds.
    console.log("emitToAgentOnly -- room=" + room + "  --  event=" + event);
    const roomSockets = user_sockets[room];
    if (!roomSockets) {
        console.log(`[CAMERA] No sockets tracked for room "${room}"; nothing to send to.`);
        return;
    }

		console.log("emitToAgentOnly -- BOT_USERNAME = " + BOT_USERNAME);
    const s = roomSockets[BOT_USERNAME];
		console.log("emitToAgentOnly -- s = roomSockets[BOT_USERNAME] = " + s);
    if (!s) {
        console.log(
            `[CAMERA] No socket in room "${room}" matched username ` +
            `"${BOT_USERNAME}". Usernames present: [${Object.keys(roomSockets).join(', ')}]`
        );
        return;
    }
		console.log("emitToAgentOnly -- about to emit");
    s.emit(event, ...args);
}

// DIAGNOSTIC: for `room`, logs (a) the socket ids Socket.IO's own room
// adapter currently considers live members of that room, and (b) every
// username this app's own user_sockets bookkeeping has registered for that
// room, cross-checking each bookkeeping entry's socket.id against the
// adapter's live set. A username that shows liveMember=false is registered
// in our bookkeeping but NOT actually a member of the room as far as
// io.sockets.in(room).emit(...) is concerned -- i.e. any broadcast to this
// room will silently skip that socket, even though addUser()/user_sockets
// think it's still connected here. This is exactly the failure mode
// emitToAgentOnly() above was written to route around for OPEBot; this
// helper makes it visible for every other username sharing the room
// (e.g. the ClientServer/JupyterLab connection), which currently has no
// such bypass.
function logRoomMembership(room, callerTag) {
    const liveMemberIds = Array.from(io.sockets.adapter.rooms.get(room) || []);
    const roomSockets = user_sockets[room] || {};
    const bookkeepingUsernames = Object.keys(roomSockets);
    console.log(`[DIAG][ROOM] (${callerTag}) room="${room}" liveSocketIds=[${liveMemberIds.join(', ')}]`);
    if (bookkeepingUsernames.length === 0) {
        console.log(`[DIAG][ROOM] (${callerTag}) no usernames registered in user_sockets["${room}"]`);
        return;
    }
    bookkeepingUsernames.forEach((uname) => {
        const s = roomSockets[uname];
        const socketId = s ? s.id : undefined;
        const isLiveMember = !!socketId && liveMemberIds.includes(socketId);
        console.log(`[DIAG][ROOM] (${callerTag})   username="${uname}" socket.id=${socketId} connected=${s ? s.connected : 'n/a'} liveMember=${isLiveMember}`);
    });
}
// ---------------------------------------------------------------------------

app.post('/bazaar/api/camera/frame', (req, res) => {
    const { sessionId, problemId, imageBase64, mimeType, width, height, username, userId } = req.body || {};

    if (!sessionId || typeof sessionId !== 'string' || !sessionId.trim()) {
        return res.status(400).json({ error: 'sessionId is required.' });
    }
    if (!imageBase64 || typeof imageBase64 !== 'string') {
        return res.status(400).json({ error: 'imageBase64 is required.' });
    }

    const room = sessionId.trim();

    // Prefer the identity the camera itself reports (sent by camera.js on
    // every frame upload); fall back to scanning the room's joined users
    // only for older camera.js clients that predate this field.
//     const cameraUsername = (username && String(username).trim()) || findCameraUsername(room);

    const cameraUsername = username;
    const cameraUserID = userId;
    console.log("info", "app.post('/bazaar/api/camera/frame:  username: " + username + "  --  userId: " + userId);
    

    // Frame counter is keyed per (room, cameraUsername) so multiple cameras
    // active in the same room each get their own dropped-frame count
    // instead of sharing one that jumps between interleaved uploads.
    const frameCounterKey = `${room}::${cameraUsername}`;
    if (!(frameCounterKey in cameraFrameCounts)) {
        cameraFrameCounts[frameCounterKey] = 0;
    }
    cameraFrameCounts[frameCounterKey] += 1;
    const frameCount = cameraFrameCounts[frameCounterKey];

    // Multimodal message delimiters
    const MM_SEP = ';%;';
    const KV_SEP = ':::';

    const parts = [
        `multimodal${KV_SEP}true`,
        `from${KV_SEP}${cameraUsername}`,
        `to${KV_SEP}group`,
        `frameCount${KV_SEP}${frameCount}`,
        `width${KV_SEP}${width || 0}`,
        `height${KV_SEP}${height || 0}`,
        `mimeType${KV_SEP}${mimeType || 'image/jpeg'}`,
        `cameraframe${KV_SEP}${imageBase64}`,
    ];

    if (userId && String(userId).trim()) {
        parts.push(`userId${KV_SEP}${String(userId).trim()}`);
    }

    if (problemId && String(problemId).trim()) {
        parts.push(`problemId${KV_SEP}${String(problemId).trim()}`);
    }

    const multimodalMsg = parts.join(MM_SEP);

    // Emit only to the tutoring agent's socket. WebsocketChatClient's existing
    // .on("updatechat") listener receives it and detects the cameraframe:::
    // tag — but other room participants (human clients) no longer get the
    // full base64 payload pushed to their browsers on every frame.
		emitToAgentOnly(room, 'updatechat', cameraUsername, multimodalMsg);

    console.log(`[CAMERA] Frame ${frameCount} relayed to room "${room}" (${width}x${height})`);
    res.status(200).json({ ok: true, frameCount });
});


function decodeAndFixString(str) {
  // Decode URL-encoded characters
  const decodedString = decodeURIComponent(str);

  // Replace escaped apostrophes (if needed)
  const fixedString = decodedString.replace(/\\'/g, "'");

  return fixedString;
}


// Parses the "multimodal:::true;%;key:::value;%;..." wire format proxy.py
// builds (new_chat_message / new_present_message) into a plain object, e.g.
// "multimodal:::true;%;from:::Chas Murray;%;speech:::hi" ->
// {multimodal: "true", from: "Chas Murray", speech: "hi"}.
// Returns {} for data that isn't in this format (e.g. plain-text chat sent
// directly by a browser client's own socket) so callers can safely fall
// back to that socket's own identity.
function parseMultimodalFields(data) {
	const fields = {};
	String(data).split(';%;').forEach(function (kv) {
		const sepIdx = kv.indexOf(':::');
		if (sepIdx > -1) {
			fields[kv.slice(0, sepIdx)] = kv.slice(sepIdx + 3);
		}
	});
	return fields;
}


function createWorker() {
  return new Worker('./agentup.js');
}

const worker = createWorker();

const agentLaunch = async (roomName, teamNumber) => {
//console.log("agentLaunch: Launching agent -- roomName = " + roomName + "  -- teamNumber = " + teamNumber);
  worker.postMessage({
    roomName: roomName,
    teamNumber: teamNumber
  });
}


function setTeam_(teamNumber,req,logger,res) {
  //console.log("Enter setTeam_");
	if( (!(req.query.roomName + teamNumber in numUsers)) )
	{
			numUsers[req.query.roomName + teamNumber] = 0;
		//console.log("setTeam_: agentLaunch(" + roomname_prefix + "," + teamNumber + ")");
			agentLaunch(req.query.roomName, teamNumber);
	}
	//teamNumber = req.query.roomId;
	let html_page = 'index';
	if(req.query.html != undefined) html_page = req.query.html;

	const roomname = req.query.roomName + teamNumber;
	const url = localURL + '/chat/' + roomname  + '/' + req.query.id + '/' +
														 req.query.username + '/' + req.query.perspective + '/' + '?html=' + html_page + '&forum=' + req.query.forum;

//console.log("setTeam_, url: " + url);
	res.writeHead(301,{Location: url});
	res.end();

	logger.log("info","Number of users : " + numUsers[roomname]);
	logger.log("info","Team number : " + teamNumber);

	//Replace accepts a value between 0 and 1.
   /* provider.outcome_service.send_replace_result(1, function(err, result){
	//console.log("Grade submitted: " + result) // True or false
	});*/

  //console.log("Exit setTeam_");
}


function setTeam(teamNumber,req,provider,logger,res)
{
  //console.log("Enter setTeam");
	/*if( (!(req.query.roomName + pad(teamNumber, 2) in numUsers)) || numUsers[req.query.roomName + pad(teamNumber, 2)] <= 0)
	{
			numUsers[req.query.roomName + pad(teamNumber, 2)] = 0;
		exec("../bazaar/launch_agent_docker.sh " + req.query.roomName + " " + teamNumber + ' "none"', puts);
		sleep(5000);
	}*/
	let html_page = 'index';
	if(req.query.html != undefined) html_page = req.query.html;
	const roomname = req.query.roomName + pad(teamNumber, 2);
	const url = localURL + '/chat/' + roomname + '/' + provider.userId + '/?html=' + html_page;
//console.log("setTeam, url: " + url);

	res.writeHead(301,{Location: url});
	res.end();

	logger.log("info","Number of users : " + numUsers[roomname]);
	logger.log("info","Team number : " + teamNumber);
	logger.log("info","provider : " + provider.username);
//console.log(provider);
	//console.log(provider);
	//Replace accepts a value between 0 and 1.
	provider.outcome_service.send_replace_result(1, function(err, result){
	//console.log("Grade submitted: " + result) // True or false
	});
  //console.log("Exit setTeam");
        
}


function setTeam_fromSocket(clientID,roomName,teamNumber,userID,username,logger) {
  	console.log("Enter setTeam_fromSocket");
    const roomNameAndNumber = roomName + teamNumber;
    let perspective = null;							// hardcoded for now
    let forum = "undefined";						// hardcoded for now
	// if ( (!(roomNameAndNumber in numUsers)) || (clientID == 'ClientServer') )
	if (!(roomNameAndNumber in numUsers))
	{
		numUsers[roomNameAndNumber] = 0;
		console.log("setTeam_fromSocket: agentLaunch(" + roomName + "," + teamNumber + ")");
		agentLaunch(roomName, teamNumber);
	}
    else
    {       
	   console.log("setTeam_fromSocket: NOT EXECUTING agentLaunch(" + roomName + "," + teamNumber + ")");
	}
        	
	// 	console.log("setTeam_fromSocket: agentLaunch(" + roomName + "," + teamNumber + ")");
	// 	agentLaunch(roomName, teamNumber);

	logger.log("info","Number of users : " + numUsers[roomNameAndNumber]);
	logger.log("info","Team number : " + teamNumber);
	
	console.log("Number of users : " + numUsers[roomNameAndNumber]);
	console.log("Team number : " + teamNumber);
  	//console.log("Exit setTeam_fromSocket");
}


function addUser(socket, room, username, temporary, id, perspective) {
		console.log("info", "addUser, enter: -- room: " + room + "  -- username: " + username + "  -- temporary: " + temporary + "  -- id: " + id + "  -- perspective: " + perspective);
    if (username != "VirtualErland" || username != "BazaarAgent") {		// This seems intended to exclude Bazaar agents from user count but is incomplete
        if (room in numUsers) {		
           	numUsers[room] = numUsers[room] + 1;
		} else {
			numUsers[room] = 1;
		}	
	}
	
    if (isBlank(username)) {
    //console.log("isBlank(username) is true; username = " + username);
	    origin = socket.handshake.address
	    username = "Guest "+(origin.address+origin.port).substring(6).replace(/\./g, '');
	}
	   
   	if(isBlank(room))
		room = "Limbo"
	
	socket.temporary = temporary;   // don't log anything to the db if this flag is set	
	socket.username = username;		// store the username in the socket session for this client
	socket.room = room;				// store the room name in the socket session for this client	
// 	socket.id = id; 
	socket.Id = id;					// ??? Why socket.Id (title case)? 	
	
	
	console.log("info", "addUser -- socket.room: " + socket.room + "  -- socket.username: " + socket.username + "  -- socket.temporary: " + socket.temporary + "  -- socket.id: " + socket.id);

	// add the client's username to the global list
	if(!usernames[room])
		usernames[room] = {};
	usernames[room][username] = id;

	console.log("info", "addUser -- usernames[room][username]: " + usernames[room][username]);

	// set user perspective
	if(!user_perspectives[room])
	  	user_perspectives[room] = {};
	user_perspectives[room][username] = perspective;

	// Join room 
//console.log("function addUser: Joining room " + room);
	socket.join(room);
	
	// Add to user_sockets list
	if(!user_sockets[room])
		user_sockets[room] = {};
	user_sockets[room][username] = socket;

	printUserSockets("function addUser");

	loadHistory(socket, false);			// ??? Why is history loaded?
	io.sockets.in(socket.room).emit('updateusers', usernames[socket.room], user_perspectives[socket.room], "update");
	//socket.emit('updaterooms', [room,], room);
}


// Registers a participant who is being multiplexed over an already-open
// shared socket, instead of getting their own socket.io connection.
//
// Background: proxy.py opens exactly ONE Bazaar socket per session/room
// (the "ClientServer" connection), established using whichever participant
// happens to trigger it first -- see BazaarConnector.connect() in proxy.py.
// That first participant's identity is registered normally, via the
// isServerConnection branch in the 'connection' handler below, which calls
// addUser(). Every later participant added to the same ACS thread does NOT
// get a new socket -- proxy.py just emits 'updatepresence' on the existing
// one (see handle_chat_participant_added in proxy.py). This function does
// the same room-scoped bookkeeping addUser() does for that later
// participant, WITHOUT touching the shared socket's own
// socket.username/socket.room/socket.Id -- those must stay put, since
// logMessage(), the 'sendchat' handler, and disconnect cleanup all key off
// of them for this one shared socket.
function registerPresenceUser(socket, room, username, id, perspective) {
	console.log("info", "registerPresenceUser -- room: " + room + "  -- username: " + username + "  -- id: " + id);

	if (username != "VirtualErland" || username != "BazaarAgent") {
		if (room in numUsers) {
			numUsers[room] = numUsers[room] + 1;
		} else {
			numUsers[room] = 1;
		}
	}

	if (isBlank(room))
		room = "Limbo";

	if (!usernames[room])
		usernames[room] = {};
	usernames[room][username] = id;

	if (!user_perspectives[room])
		user_perspectives[room] = {};
	user_perspectives[room][username] = perspective;

	if (!user_sockets[room])
		user_sockets[room] = {};
	user_sockets[room][username] = socket;

	printUserSockets("registerPresenceUser");

	io.sockets.in(room).emit('updateusers', usernames[room], user_perspectives[room], "update");
	io.sockets.in(room).emit('updatepresence', username, 'join', id, perspective);
}



function delay(ms) {
  return new Promise(resolve => setTimeout(resolve, ms));
}


app.get('/chat*', async (req, res) => {

//console.log("Enter app.get /chat");
  let html_page = 'index';
  if (req.query.html !== undefined) html_page = req.query.html;

  res.sendFile(path.join(__dirname, './html_pages/' + html_page + '.html'));
//console.log("Exit app.get /chat");
});

app.get('/discussionnew.css', async (req,res) => {
    res.sendFile(__dirname + '/discussionnew.css')
});

app.get('/bazaar/static/*', async (req, res) => {
  const file = req.path.substring(req.path.lastIndexOf('/') + 1);
  res.sendFile(path.join(__dirname, './static/' + file))
});


app.get('/observe/*', async (req, res) => {
    res.sendFile(__dirname + '/index_ccc.html');
});

app.get('/data/*', async (req, res) => {
    groups = /\/data\/([^\/]+)/.exec(req.url)	  
    room = groups[1];

    exportCSV(room, res);

});


app.get('*', async (req, res) => {
 //console.log("app.get(*): ");
});





app.post('/',function(req, res) {
    const provider = new lti.Provider(consumer_key, consumer_secret);
    const isValidG = false;
    provider.valid_request(req,function(err,isValid){
        isValidG = isValid;
    });
    if(isValidG){
      //console.log(provider.userId);
        // res.writeHead(301,{Location: 'http://erebor.lti.cs.cmu.edu:8007/team?userId='+provider.userId});
        res.end();

        //grading
        const score = 0.5; //dummy grade

        if(score >=0 && score <=1){
          //console.log(provider);
            outcome_url = provider.lis_outcome_service_url;
            //outcome_url = outcome_url.replace("https","http");
            outcome_url = outcome_url.replace("localhost",req.ip);
            result_sourcedid = provider.lis_result_sourcedid;
            //result_sourcedid = result_sourcedid.replace("https","http");
            result_sourcedid = result_sourcedid.replace("localhost",req.ip);
          //console.log("outcome_url is: "+outcome_url);
          //console.log("result source id is: "+result_sourcedid);

            //building OAuth
            const oauth = OAuth({
                consumer: {
                    public: consumer_key,
                    secret: consumer_secret
                },
                signature_method: 'HMAC-SHA1'
            });

            const oauth_body_hash = Crypto.createHash('sha1').update(generateXML(result_sourcedid,score)).digest().toString('base64');
            //console.log(oauth.authorize( generateRequest(outcome_url, result_sourcedid, score),oauth_body_hash));
            request({
                url: outcome_url,
                method: 'POST',
                //followAllRedirects:"true",
                //https: "false",
                'content-type': 'application/xml',
                form: generateXML(result_sourcedid,score),
                headers: oauth.toHeader( oauth.authorize( generateRequest(outcome_url, result_sourcedid, score),oauth_body_hash))
            },function(err,res){
              //console.log("res.body: "+res.body);
            });
        }
    }else{
        res.end("Invalid consumer secret and consumer key!");
    }
    
    
}).listen(8006);

console.log("server is running on 8006");



// === LOBBY CODE === // 

HOST = null; // localhost
PORT = 444; 

//const CONDITIONS = ["revoice", "press_reasoning", "agree"];
const CONDITIONS = ["none"]; // hyeju changed this value
const TEAM_SIZE = 2; // hyeju changed 3 => 2
//number of messages of history to keep in memory
const MESSAGE_BACKLOG = 200,
    //idle timeout before "booting" a user who's idle - at least five seconds
    SESSION_TIMEOUT =   7*1000,
//how long to wait after the most recent particpant has joined before attempting a team assignment - should be greater than session_timeout
    GROUP_DELAY = 	0, // hyeju changed this value -- then Chas changed it from 15*1000
    // LAST_RESORT_TIMEOUT =  2*50*1000, //this is when the system tells students to come back later
    LAST_RESORT_TIMEOUT =  600*1000, //this is when the system tells students to come back later
    // LOCKDOWN_TIMEOUT = 15*60*1000; //no more students!
    // LOCKDOWN_TIMEOUT =  7*24*60*60*1000; //lobby open for 7 days
    LOCKDOWN_TIMEOUT =  365*24*60*60*1000; //lobby open for 1 year
	
let LOCKDOWN_TIME = 0;
// let LOCKDOWN_TIME = 365*24*60*60*1000; //lobby open for 1 year
let START_TIME = new Date().getTime();
const chat_url = "https://bazaar.lti.cs.cmu.edu/bazaar/chat/";
const roomname_prefix = "fcdsp2";
// const create_script = "../../scripts/create-cc-rooms.sh"

// when the daemon started
let starttime = (new Date()).getTime();
let lastJoin = new Date();
let teamMemberNames = {};

function getLoginInstructionText(nick)
{
    const now = new Date().getTime();
    message = "<p>Welcome to the matchmaker lobby. Hang on &#8212; it may take up to 10 minutes to match you as we wait for other students to arrive. We'll match you up with a peer as soon as we can.</p><p>Follow the instructions on screen as they appear!</p>"
    return message;
}

function getUserInstructionText(nick, i, condition)
{    
    instructions = 'After you join your team\'s discussion area, please follow the virtual agent\'s instructions there.';
    return instructions;
}

let conditionOffset = -1;
let numTeams = 2300;
let nextID = 0;
let teams = [];
let supplicants = [];

let numUsers = {};
let teamNumber = 0;

const csv = require('csv');
const util = require('util')
const exec = require('child_process').exec;

let logger;


function puts(error, stdout, stderr) { console.log(stdout) }

const fu = require("./fu"),
    sys = require("util"),
    url = require("url"),
    qs = require("querystring");

function parseTime(start_minutes, base_time)
{
    if(base_time == null)
        tim = new Date();
    else
        tim = new Date(base_time)
        
    if(start_minutes.indexOf(":") >=0)
        {
            start_oclock = start_minutes.split(":");
            if(tim.getHours() > parseInt(start_oclock[0]))
                start_oclock[0] = parseInt(start_oclock[0])+12;
            
            tim.setHours(start_oclock[0]);
            tim.setMinutes(parseInt(start_oclock[1]));
            tim.setSeconds(0);
            tim = tim.getTime(); //time in ms
        }
    else
        tim = tim.valueOf() + (start_minutes * 60 * 1000);
        
    return tim; //time in ms
}

//when lockdown_time == 0, server stays open forever
console.log("node server.js [room_prefix] [first_team_num] [team_start_time | minutes_until_start] lockdown_time");
if(process.argv.length > 2)
{
    winston.log('info', process.argv);
    roomname_prefix = process.argv[2];
    if(process.argv.length > 3)
    {
        numTeams = process.argv[3] - 1;
        if(process.argv.length > 4)
        {
            START_TIME = parseTime(process.argv[4]);	
            winston.log('info', new Date(START_TIME) + " <-- start time parsed");    
            
            if(process.argv.length > 5)
            {
                LOCKDOWN_TIME = parseTime(process.argv[5], START_TIME);
                LOCKDOWN_TIMEOUT = LOCKDOWN_TIME - START_TIME;
                winston.log('info', new Date(LOCKDOWN_TIME) + " <-- lockdown parsed");
                winston.log('info', (LOCKDOWN_TIMEOUT/60000) + " min <-- lockdown timeout");
            }
        }	
    }
}


if(LOCKDOWN_TIME == 0)
{
    LOCKDOWN_TIME = START_TIME+LOCKDOWN_TIMEOUT
}
    
if(LOCKDOWN_TIMEOUT > 0)
{   // This message was showing when it shouldn't. Most expeditious fix was commenting out the message. 
    // winston.log('info', new Date(LOCKDOWN_TIME) + " <-- lockdown set");
	// setTimeout(function (){ channel.appendMessage("System", "msg", "This session is now closed. No new students can join. If you don't have a partner yet, please come back later!" ,"all"); }, LOCKDOWN_TIME - new Date().getTime())
}

//logs team information -- who's on what team
const teamLogger = winston.createLogger({
  transports: [
    new (winston.transports.Console)(),
    new (winston.transports.File)({ filename: 'logs/teams.log' })
  ]
});

// winston.add(winston.transports.File, { filename: 'logs/server.log'});
winston.add(new winston.transports.File({ filename: 'logs/server.log' }));

winston.log('info', "The room prefix is "+roomname_prefix+". The first condition will be '"+CONDITIONS[numTeams+conditionOffset+1]+"'");
winston.log('info', "Teams will be assigned starting at "+new Date(START_TIME));
winston.log('info', "The first assigned team will be Team "+(numTeams+1));


const channel = new function () 
{
  const messages = [],
      callbacks = [];

  this.appendMessage = function (nick, type, text, target_nick) 
  {
    const m = { nick: nick
            , type: type // "msg", "join", "part", "alive"
            , text: text
            , target_nick: target_nick
            , timestamp: (new Date()).getTime()
            };

    switch (type) {
      case "msg":
        winston.log('info', new Date()+" "+nick+" @ "+target_nick +": "+ text);
        break;
      case "join":
        winston.log('info', nick + " join");
        break;
      case "part":
        winston.log('info', nick + " part");
        break;
    }

    messages.push( m );

    //while (callbacks.length > 0) 
    for (var i = 0; i < callbacks.length; i++) 
    {
        const pending = callbacks[i];
        if(channel.isVisible(m, pending.nickUnique))
        {
            pending.callback([m]);
            callbacks.splice(i, 1);
        }
    }

    while (messages.length > MESSAGE_BACKLOG)
      messages.shift();
  };

  this.getMessages = function (since, nickUnique, callback) 
  {
    const matching = [];
    
    
    for (var i = 0; i < messages.length; i++) 
    {
        var message = messages[i];
        if(message.timestamp > since && channel.isVisible(message, nickUnique))
        {
            matching.push(message);
        }
    }

    if (matching.length != 0) 
    {
      callback(matching);
    } 
    else 
    {
        callback([]);
      //callbacks.push({ timestamp: new Date(), callback: callback, nick:nick});
    }
  };
/*  
  this.isVisible = function(message, nick)
	{     return nick && (message.target_nick == nickUnique 
			      || nick == "System" || nick == message.nick 
			      || (message.nick == "System" 
				  && (message.target_nick == "all" 
				      || message.target_nick == "everyone")));   
	}
*/  
  this.isVisible = function(message, nickUnique)
	{     return message.target_nick == nickUnique || message.target_nick == "all" || message.target_nick == "everyone"; 
	}

  // clear old callbacks
  // they can hang around for at most 30 seconds.
  setInterval(function () 
  {
    const now = new Date();
    while (callbacks.length > 0 && now - callbacks[0].timestamp > 5*1000) 
    {
      callbacks.shift().callback([]);
    }
  }, 2000);
};

const sessions = {};

//when a user joins the lobby
function createSession (nick,consent,reset) 
{
  // winston.log('info',"server_lobby_https.js, createSession -- " + nick + " trying to join, consent="+consent + " reset="+reset);
  if (nick.length > 50) return null;
   
  //rejects invalid nicknames
  if (/[^\w_\-^! ]/.exec(nick)) 
  {
	winston.log('info',"server_lobby_https.js, createSession -- invalid nickname: " + nick);
	  return null;
  }

/*
  for (const i in sessions) 
  {
    const session = sessions[i];
    if (session && session.nick === nick)     // I think this handles repeat user nicknames by destroying any previous with same nickname
    {
	//"reset" should always be true. It comes from the UI,
	//but hyeju has hard-coded it to true in the server. 
	if(!reset)
	    return null;
	else
	{
	
	    sessions[i].destroy()
	    winston.log('info', nick + " has been reset.");
	    break;
	}
    }
  }
*/

  const session = 
  { 
    nick: nick, 
    id: (nextID++).toString(),
    timestamp: new Date(),
    // timeString: new Date().getTime().toString(),
    nickUnique: nick + new Date().getTime().toString(),
    // nickUnique: nick + timeString,
    consent: consent,

	// console.log("In const session, nickUnique = " + nickUnique); 

    poke: function () 
    {
      const now = new Date();
      session.timestamp = now;
    },

    destroy: function () 
    {
      channel.appendMessage(session.nick, "part", "bye", "System");
      const index = supplicants.indexOf(session)
      if(index > -1)
      {  
        supplicants.splice(index, 1);
      }
      delete sessions[session.id];
    }
  };

  sessions[session.id] = session;
  return session;
}

function pad(num, digits)
{
    let str = '' + num;
    while (str.length < digits) 
    {
        str = '0' + str;
    }
   
    return str;
}

function shuffle(array) 
{
    let tmp, current, top = array.length;

    if(top) while(--top) {
	    current = Math.floor(Math.random() * (top + 1));
	    tmp = array[current];
	    array[current] = array[top];
	    array[top] = tmp;
	}

    return array;
}

// interval where team formation and idle user removal happens
setInterval(function () 
{
  // console.log("Enter setInterval");
  const now = new Date(); 
  // console.log("setInterval, now = " + now.toString()); 
 
  for (const id in sessions) 
  { 

    if (!sessions.hasOwnProperty(id)) continue;
    const session = sessions[id];

    if (now - session.timestamp > SESSION_TIMEOUT) 
    {
      winston.log('info', "booting "+session.nick+": "+(now - session.timestamp)+" ms since last update");
      
      session.destroy();
    }

    let team = []
    let teamNumber = 0;
    let condition = "?";
          
    if(now - START_TIME < 0)
    {
	shuffle(supplicants);
	return;
    }
    if(lastJoin < START_TIME)
	lastJoin = START_TIME;

    teamsize = TEAM_SIZE
    
    if(supplicants.length >= teamsize && now - lastJoin > GROUP_DELAY) //assemble a team
    {
        winston.log('info', "check for regular-sized homogenous-consent group");


            const teamConsent = true; //change this when team consent matching logic is added back
            for(var i = 0; i < supplicants.length && team.length < TEAM_SIZE; i++)
            {
                var member = supplicants[i];
                
                team.push(member);
            }
            
            if(team.length >= teamsize)
            {
                numTeams++;
                teamNumber = numTeams;
		conditionNum = (teamNumber + conditionOffset)%CONDITIONS.length
                condition = CONDITIONS[conditionNum];
                
                teams.push({number:teamNumber, members:team, consent:teamConsent, conditionNum:conditionNum});
		
		//create room if it's not there
		//exec(create_script+" "+roomname_prefix+" "+teamNumber, puts);

                 //launch agent!
                paddedTeamNumber = pad(teamNumber,2);

			//console.log("setInterval: about to 'exec' ../bazaar/launch_agent_docker.sh "+roomname_prefix+" "+paddedTeamNumber+' "'+condition+'"')
                exec("../bazaar/launch_agent_docker.sh "+roomname_prefix+" "+paddedTeamNumber+' "'+condition+'"', puts);
                //break;
            }
            else team = [];
    } else if(team.length == 0 
	    && supplicants.length > 0
	    && supplicants.indexOf(session) >= 0
	    && now - lastJoin > LAST_RESORT_TIMEOUT) { 
	    
		// console.log("About to send timeout message");
		member = session;
		winston.log('info', "advising student "+member.nickUnique+" to come back later");
		// channel.appendMessage("System", "msg", member.nick+", there's nobody else to match you with right now. Below you can see the best times to come back to meet discussion partners.<br/><img src=\"http://erebor.lti.cs.cmu.edu/dal/dist.png\" width=\"600\" height=\"250\">", member.nick);    
		channel.appendMessage("System", "msg", member.nick+", it looks like there is not a match for you because no one else is present in the lobby right now for this activity. Don't worry! You are still eligible to complete the 3rd part of this study to receive your payment. *IMPORTANT*: In order to remain eligible for the rest of this study, <b><a href=\"https://forms.gle/HNJUWYzaLYBwL53t6\">please follow this link and enter your email address</a></b> to mark your attendance in the lobby today.", member.nickUnique);              
		supplicants.splice(supplicants.indexOf(member),1);
		setTimeout(function(member)
		{
			return function()
			{
		member.destroy() 
			}
		}(member), 10000); 
    }
   
    //deploy and inform!
    if(team.length > 0)
    {
	winston.log('info', "putting "+team.length+" new users on team "+teamNumber);
	const theTeam = teams[teamNumber-1];
	const condition = CONDITIONS[0];//condition];        
//console.log("condition: "+condition);

	for(var i = 0; i < team.length; i++)
        {
         
            const member = team[i];
            
            const memberID = i + 1; 
            const html = "sharing_space_chat_mm"
	
            const roomname = roomname_prefix+pad(teamNumber,2);
            const url = chat_url + roomname + "/" + memberID + "/" + member.nick + "/undefined/?html=" + html + "&forum=undefined";
            
	    const instructions = getUserInstructionText(member.nick, i, condition);

            supplicants.splice(supplicants.indexOf(member),1);
            teamMemberNames[member.nickUnique] = {number:teamNumber, url:url, condition:condition};
            
            winston.log('info', "adding "+member.nickUnique+" to Team "+teamNumber+", condition="+condition);
            teamLogger.log('info', "User:"+member.nickUnique+", Team:"+teamNumber+", condition:"+condition);
            

	    channel.appendMessage("System", "msg", member.nick+", you're on Team "+teamNumber+".", member.nickUnique)            
            setTimeout(function(member, teamNum, url, instructions)
            {
                return function()
                {
                    instructions = '<p>Your team\'s discussion area is ready, '+member.nick+'. <a href="'+url +'" target="_blank"> Follow this link to join the discussion.</a></p><p>'+instructions+'</p>';
        	    channel.appendMessage("System", "msg", instructions, member.nickUnique);
                }
            }(member, teamNumber, url, instructions), 4000); 
        }
	team = [];
    }
  }
  // console.log("Exit setInterval");
}, 5*1000);



fu.listen(Number(process.env.PORT || PORT), HOST);

fu.get("/", fu.staticHandler("index.html"));
fu.get("/style.css", fu.staticHandler("style.css"));
fu.get("/client.js", fu.staticHandler("client.js"));
fu.get("/jquery-1.2.6.min.js", fu.staticHandler("jquery-1.2.6.min.js"));

fu.get("/who", function (req, res) {
  const nicks = [];
  for (const id in sessions) {
    if (!sessions.hasOwnProperty(id)) continue;
    const session = sessions[id];
    nicks.push(session.nick);
  }
  res.simpleJSON(200, { nicks: nicks
                      , rss: 0
                      });
});

//this is the incoming message from the client that triggers session creation.
fu.get("/join", function (req, res) 
{
  let parsed = qs.parse(url.parse(req.url).query);
  let id = parsed.id; 
  // const nick = parsed.nick + "#" + id;
  let nick = parsed.nick;
  let consent = parsed.consent;
//  const reset = parsed.reset;
  // hyeju changed this part
  let reset = "true";

  winston.log('info',req.url);
  winston.log('info',url.parse(req.url).query);
  winston.log('info',Object.keys(parsed));

  if (nick == null || nick.length == 0) {
    res.simpleJSON(200, {error: "Please use only letters and spaces in your name."});
    return;
  }
  
  const session = createSession(nick, consent==="true",reset==="true");
  if (session == null) 
  {
    res.simpleJSON(200, {error: "Username already active. If you're re-joining with the same name, try again in 15 seconds."});
    return;
  }

  winston.log('info', "connection: " + nick + "@" + res.connection.remoteAddress + ": consent="+(consent==="true") + " reset="+parsed.reset);

  channel.appendMessage(session.nick, "join", "joined!", "System");
  
  if(nick == "System")
  {
      channel.appendMessage("System", "msg", "Welcome.", session.nickUnique);
  }
  else if(reset==="true" || !(nickUnique in teamMemberNames)) //don't re-apply existing names to the team pool - they can re-join their old team!
  {
      const now = new Date();
      if(LOCKDOWN_TIMEOUT > 0 && now > LOCKDOWN_TIME)
      {
          channel.appendMessage("System", "msg", "Sorry, this lobby session has closed already.", session.nickUnique);
      }
      else
      {
	// hyeju changed the mssage here to "hi"
	  if(reset==="true")
	      channel.appendMessage("System", "msg", "Hi, "+nick+".", session.nickUnique);

          lastJoin = new Date();
          supplicants.push(session);
          const instruction = getLoginInstructionText(session.nick);
          if(instruction)
	      channel.appendMessage("System", "msg",instruction, session.nickUnique); 
      }
  }
  else
  {
      channel.appendMessage("System", "msg", "Welcome back, "+nick+"! Your username is already active on Team "+teamMemberNames[nickUnique].number
        +'. <a href="'+teamMemberNames[nickUnique].url+'" target="_blank">Follow this link to return to your team\'s discussion area.</a>', nick);  
      //channel.appendMessage("System", "msg", "Remember, "+teamMemberNames[nickUnique].instructions, nickUnique);
  }

res.simpleJSON(200, { id: session.id
                      , nick: session.nick
                      , rss: 0
                      , starttime: starttime
                      });
});

//this is where we receive the keepalive message from the client
fu.get("/alive", function (req, res) {
  const id = qs.parse(url.parse(req.url).query).id;
  let session;
  if (id && sessions[id]) {
    session = sessions[id];
    session.poke();
  }
  res.simpleJSON(200, { rss: 0 });
});

//this is when the client can tell us that they've left -- doesn't always happen
fu.get("/part", function (req, res) {
  const id = qs.parse(url.parse(req.url).query).id;
  let session;
  if (id && sessions[id]) {
    session = sessions[id];
    session.destroy();
  }
  res.simpleJSON(200, { rss: 0 });
});

//the client is asking for new messages since the given timestamp
fu.get("/recv", function (req, res) {
  const parsed = qs.parse(url.parse(req.url).query);
  if (!parsed.since) 
  {
    res.simpleJSON(400, { error: "Must supply since parameter" });
    return;
  }
  let id = parsed.id;
  let nick = "";
  let session;
  if (id && sessions[id]) 
  {
    session = sessions[id];
    nick = session.nick;
    nickUnique = session.nickUnique; 
    session.poke();
  }

  const since = parseInt(parsed.since, 10);
  if(session)
  {
      channel.getMessages(since, nickUnique, function (messages) 
      {
      
        let myMessages = [];
        session.poke();
        for(var i = 0; i < messages.length; i++)
        {
          const message = messages[i];
          //if (nick && (message.target_nick == nickUnique || nick == "System" /* || nick == message.nick */))
          {
            myMessages.push(message);
          }
         
        }
        res.simpleJSON(200, { messages: myMessages, rss: 0 });
      });
    }
    else
    {
        res.simpleJSON(200, { messages: [], rss: 0 });
    }
});

//the client is sending a chat message to the matchmaker system
fu.get("/send", function (req, res) {
  const id = qs.parse(url.parse(req.url).query).id;
  let text = qs.parse(url.parse(req.url).query).text;

  const session = sessions[id];
  if (!session || !text) {
    res.simpleJSON(400, { error: "No such session id" });
    return;
  }

  session.poke();

  let target = "System"
  const atMatcher =  /^@(\S+)\s+(.*)$/;
  if(atMatcher.test(text) && session.nick == "System")
  {
    const match = atMatcher.exec(text);
    target=match[1];
    if(target == "all" || target == "everyone")
	text = match[2];
  }

  channel.appendMessage(session.nick, "msg", text, target);
  res.simpleJSON(200, { rss: 0 });
});

async function eventHubReceive() {
  // Create a blob container client and a blob checkpoint store using the client.
  const containerClient = new ContainerClient(storageConnectionString, containerName);
  const checkpointStore = new BlobCheckpointStore(containerClient);

  // Create a consumer client for the event hub by specifying the checkpoint store.
  const consumerClient = new EventHubConsumerClient(consumerGroup, connectionString, eventHubName, checkpointStore);

  // Subscribe to the events, and specify handlers for processing the events and errors.
  const subscription = consumerClient.subscribe({
      processEvents: async (events, context) => {
	if (events.length === 0) {
          // console.log(`No events received within wait time. Waiting for next interval`);
          return;
        }
        for (const event of events) {
        //console.log(`=== eventHubReceive event: '${event.body}' from partition: '${context.partitionId}' and consumer group: '${context.consumerGroup}'`);
          eventHubPostTest(); 
        }
        // Update the checkpoint.
        await context.updateCheckpoint(events[events.length - 1]);
      },

      processError: async (err, context) => {
      //console.log(`Error : ${err}`);
      }
    }
  );

  // After 30 seconds, stop processing.
  //   await new Promise((resolve) => {
  //     setTimeout(async () => {
  //       await subscription.close();
  //       await consumerClient.close();
  //       resolve();
  //     }, 30000);
  //   });
}


eventHubReceive().catch((err) => {
//console.log("Error occurred: ", err);
}); 


function callback(error, response, body) {
    if (!error && response.statusCode == 200) {
      //console.log("=== callback response 200, body = " + body);
    }
}


function eventHubPostTest () {

	var headers = {
		'content-type': 'application/json'
	};

	var dataString = '{"admin_secret": "ymuabuippdimkgskicwuxaknlkzkxqeo"}';

	var options = {
		url: 'https://opemanager.azurewebsites.net/auth/admin',
		method: 'POST',
		headers: headers,
		body: dataString
	};
	
	request(options, callback);
}
 

// sockets by username
let user_sockets = {};

// Timestamp (ms since epoch) of the last known activity for each socket,
// keyed by socket.id. Updated on connect and on every event the socket
// emits (via socket.onAny below). Used by the stale-socket reaper to
// decide which sockets have gone quiet and should be cleaned up.
const socketLastActivity = {};

// How long a socket may sit with no activity at all before the reaper
// force-disconnects it as abandoned.
const SOCKET_IDLE_TIMEOUT_MS = 150 * 60 * 1000; // 150 minutes

// How often the reaper sweeps for idle/disconnected sockets.
const SOCKET_REAP_INTERVAL_MS = 5 * 60 * 1000; // 5 minutes

// Removes a socket's bookkeeping from usernames / user_perspectives /
// user_sockets / numUsers. This is the single source of truth for "a user
// left" cleanup -- both the normal 'disconnect' handler and the reaper
// below call this so entries can't be left behind by either path.
function removeSocketFromRoom(socket) {
	if ((socket.username != "VirtualErland" || socket.username != "BazaarAgent") && socket.room in numUsers) {
		numUsers[socket.room] = numUsers[socket.room] - 1;
	}
	if (socket.room in usernames && socket.username in usernames[socket.room]) {
		const id = usernames[socket.room][socket.username];
		const perspective = user_perspectives[socket.room] && user_perspectives[socket.room][socket.username];
		delete usernames[socket.room][socket.username];
		io.sockets.in(socket.room).emit('updateusers', usernames[socket.room], user_perspectives[socket.room], "update");
		io.sockets.in(socket.room).emit('updatepresence', socket.username, 'leave', id, perspective);
		logMessage(socket, "leave", "presence");
	}
	if (socket.room in user_sockets && socket.username in user_sockets[socket.room]) {
		// Only delete if this is still the socket on file for that username --
		// otherwise a newer reconnect under the same username would have its
		// live entry blown away by a late cleanup of the old socket.
		if (user_sockets[socket.room][socket.username] === socket) {
			delete user_sockets[socket.room][socket.username];
		}
	}
	delete socketLastActivity[socket.id];
}

// Periodically sweep for sockets that are no longer any use to us and
// scrub them out of the tracking maps (this is what "lists lots of
// sockets that are no longer connected" was pointing at -- usernames /
// user_sockets / user_perspectives entries that outlived their socket).
//
//   1) Sockets that have had literally no activity (no event of any kind)
//      for SOCKET_IDLE_TIMEOUT_MS get force-disconnected. That runs the
//      normal 'disconnect' handler, which calls removeSocketFromRoom().
//   2) Belt-and-suspenders: any user_sockets/usernames/user_perspectives
//      entry whose socket is already gone or !connected (e.g. because
//      'disconnect' never fired -- process restart, a missed edge case)
//      gets scrubbed directly, without waiting on a socket event.
setInterval(function () {
	const now = Date.now();
	const allSockets = (typeof io.sockets.sockets.values === 'function')
		? Array.from(io.sockets.sockets.values())
		: Object.values(io.sockets.sockets);
	const liveIds = new Set(allSockets.map(s => s.id));

	for (const s of allSockets) {
		const last = socketLastActivity[s.id] || now;
		if (now - last > SOCKET_IDLE_TIMEOUT_MS) {
			winston.log('info', "Reaper: force-disconnecting idle socket " + s.id
				+ " (username=" + s.username + ", room=" + s.room + ") -- idle " + (now - last) + "ms");
			s.disconnect(true);
		}
	}

	for (const room in user_sockets) {
		for (const username in user_sockets[room]) {
			const s = user_sockets[room][username];
			if (!s || !s.connected || !liveIds.has(s.id)) {
				winston.log('info', "Reaper: scrubbing stale entry -- room=" + room + " username=" + username);
				delete user_sockets[room][username];
				if (usernames[room]) delete usernames[room][username];
				if (user_perspectives[room]) delete user_perspectives[room][username];
			}
		}
	}
}, SOCKET_REAP_INTERVAL_MS);

// debug helper: print every username and socket currently tracked in user_sockets
function printUserSockets(caller) {
// 	console.log("info", "=== user_sockets dump from " + caller + " ===");
	for (const room in user_sockets) {
		for (const username in user_sockets[room]) {
			const s = user_sockets[room][username];
// 			console.log("info", "  room: " + room + "  username: " + username + "  socket.id: " + (s ? s.id : "undefined/stale"));
		}
	}
	console.log("info", "=== end user_sockets dump ===");
}

// usernames which are currently connected to each chat room
let usernames = {};

// user_perspectives
let user_perspectives = {};
// rooms which are currently available in chat
let rooms = [];

function isBlank(str)
{
    return !str || /^\s*$/.test(str)
}
const header_stuff = "<head>\n"+
"\t<link href='http://fonts.googleapis.com/css?family=Oxygen' rel='stylesheet' type='text/css'>\n"+
"\t<link href='http://ankara.lti.cs.cmu.edu/include/discussion.css' rel='stylesheet' type='text/css'>\n"+
"</head>";


function isServerConnection(auth) {
  // If the auth object is present, and has a "configuration" property,
  // which is an object that itself has a "clientID" property, whose value
  // is equal to 'DCSS', then this is a DCSS client connection.
  return auth && auth.agent && auth.agent.configuration && 
  		 (auth.agent.configuration.clientID === 'ClientServer' || auth.agent.configuration.clientID === 'ChatServer' || auth.agent.configuration.clientID === 'LogReplayer' || auth.agent.configuration.clientID === 'DCSS');
//   		 (auth.agent.configuration.clientID === 'ClientServer' || auth.agent.configuration.clientID === 'ClientServer-NoEcho' || auth.agent.configuration.clientID === 'DCSS');
}

function translateClientServerAuthToBazaar(auth) {
  /*
    auth format follows. *** indicates property is currently used
    {
      agent: {
        id: int,      			***
        name: string,			***
        configuration: {
          clientID: string		***
        }
      }
      chat: {
        id: int					***
      }
      run: {
        id: int
      },
      user: {
        id: int,
        name: string
        role: {
        	id, name, description
        },
      }
    }    
  */  

  return {
    clientID: auth.agent.configuration.clientID,
    agent: auth.agent.name,
    roomName: auth.chat.id,
    userID: auth.user.id,
    username: auth.user.name
  };
}





function exportCSV(room, res) {
	// const connection = mysql.createConnection(mysql_auth);
	
	 
	pool.query("SELECT DATE_FORMAT(m.timestamp, '%Y-%m-%d'), DATE_FORMAT(m.timestamp, '%H:%i:%s'),  m.type, m.content, m.username from nodechat.message "
				+ 'as m join nodechat.room as r on m.roomid=r.id '
				+ 'where r.name=' + pool.escape(room) + ' order by timestamp', function (err, rows, fields) { 

	if(err) {
	//console.log(err);
		 res.send(500, header_stuff+"<body><h2>Export Error</h2><p>Couldn't fetch data for room '"+room+"':</p><pre>"+err+"</pre></body>");
	} else if(rows.length == 0) {
			res.send(404, header_stuff+"<body><h2>Empty Room</h2><p>Couldn't fetch data for empty room '"+room+"'.</p></body>");
	} else {
		 rows.unshift(['DATE', 'TIME', 'TYPE', 'TEXT', 'AUTHOR']);                
		 res.set('Content-Type', 'text/csv');
		 res.header("Content-Disposition", "attachment;filename="+room+".csv");
				 csv().from(rows).to(res);
	}
});
}
      

function loadHistory(socket, secret)
{
//console.log("Enter loadHistory");
    if(!socket.temporary) {
        //const connection = mysql.createConnection(mysql_auth);
        let id = null;
        if(socket.room in usernames && socket.username in usernames[socket.room]) {
	    	id = usernames[socket.room][socket.username];
        }

        let perspective = null;
        if(socket.room in user_perspectives && socket.username in user_perspectives[socket.room]) {
            perspective = user_perspectives[socket.room][socket.username];
        }
 
        
    	pool.query('insert ignore into nodechat.room set name=' + pool.escape(socket.room) + ', created=NOW(), modified=NOW(), comment="auto-created";', function (err, rows, fields) {
            setTimeout( function(socket) {
                // const connection = mysql.createConnection(mysql_auth);
                 
				pool.query('SELECT m.timestamp, m.type, m.content, m.username from nodechat.message '
					+ 'as m join nodechat.room as r on m.roomid=r.id '
					+ 'where r.name=' + pool.escape(socket.room) + ' and not(m.type like "private") order by timestamp', function (err, rows, fields) {
					if (err) 
					//console.log(err);						
					socket.emit('dump_history', rows);
			
					if(!secret) {
						io.sockets.in(socket.room).emit('updatepresence', socket.username, 'join', id, perspective);
						logMessage(socket, "join", "presence");
					}
				});
             
            // connection.end()
            }, 100, socket);

        });
    }
    else if(!secret)
    {
      id = socket.id; 
      let perspective = null;
	    io.sockets.in(socket.room).emit('updatepresence', socket.username, 'join', id, perspective);
    }
//console.log("Exit loadHistory");
}

// senderOverride/senderIdOverride let a caller attribute a logged message to
// someone other than socket.username/socket.Id -- needed for the shared
// "ClientServer" socket (see registerPresenceUser's comment above), which
// relays chat from whichever ACS participant actually sent it, not just
// whoever's identity happens to be cached on that one socket. Every
// pre-existing call site omits these two args, so they default to the old
// socket.username/socket.Id behavior and nothing else changes.
function logMessage(socket, content, type, senderOverride, senderIdOverride) {
	//console.log("logMessage, socket.room = " + socket.room);

    if(socket.temporary) return;

    const sender = senderOverride || socket.username;
    const senderId = (senderIdOverride !== undefined && senderIdOverride !== null && senderIdOverride !== '')
        ? senderIdOverride : socket.Id;

    //const connection = mysql.createConnection(mysql_auth);

  	pool.query('update nodechat.room set modified=now() where room.name=' + pool.escape(socket.room) + ';', function (err, rows, fields) {
         if (err) {
         //console.log("Error on update nodechat.room set modified=now() where room.name=' + pool.escape(socket.room) + ';', function (err, rows, fields)")
          //console.log(err);
        	}
    });

    endpoint = "unknown"
    if(socket.handshake)
		endpoint = socket.handshake.address;

//console.log("logMessage, pool.escape(socket.room) = " + pool.escape(socket.room));
//console.log("logMessage, pool.escape(sender) = " + pool.escape(sender));
//console.log("logMessage, pool.escape(endpoint.address) = " + pool.escape(endpoint.address));
//console.log("logMessage, pool.escape(endpoint.port) = " + pool.escape(endpoint.port));
//console.log("logMessage, pool.escape(senderId) = " + pool.escape(senderId));
//console.log("logMessage, pool.escape(socket.id) = " + pool.escape(socket.id));
//console.log("logMessage, pool.escape(content) = " + pool.escape(content));
//console.log("logMessage, pool.escape(type) = " + pool.escape(type));

    query = 'insert into nodechat.message (roomid, username, useraddress, userid, content, type, timestamp)'
    		+ 'values ((select id from nodechat.room where name=' + pool.escape(socket.room) + '), '
    		+ '' + pool.escape(sender) + ', ' + pool.escape(endpoint.address + ':' + endpoint.port) + ', ' + pool.escape(senderId) + ', ' + pool.escape(content) + ', '
    		+ pool.escape(type) + ', now());';

	//console.log("logMessage: starting pool.query to mysql2");  
 	 pool.query(query, function (err, rows, fields) {
         if (err) {
         //console.log("Error on pool.query(query, function (err, rows, fields)")
          //console.log(err);
        }
            
    });   
	//   connection.end()  
  	//console.log("logMessage: completed pool.query to mysql2 {by giving to worker thread}");  
	//console.log("Exit logMessage");  
}

// io.set('log level', 1);
// DEBUG=io*

// DIAGNOSTIC: track how many times each socket ID has triggered 'connection'
const _connectionCounts = {};

io.sockets.on('connection', async (socket) => {
	// DIAGNOSTIC: log repeated connections and listener counts to diagnose duplicate message delivery
	_connectionCounts[socket.id] = (_connectionCounts[socket.id] || 0) + 1;
	console.log(`[DIAG][CONNECT] socket.id=${socket.id} connection#=${_connectionCounts[socket.id]} room=${socket.room || '(none yet)'}`);
	if (_connectionCounts[socket.id] > 1) {
		console.warn(`[DIAG][CONNECT] *** REPEATED CONNECTION for socket.id=${socket.id} — this will stack listeners ***`);
	}

	// Mark this socket alive now, and keep marking it alive on every event
	// it emits (chat messages, adduser, etc). The reaper above uses this
	// timestamp to decide when a socket has gone quiet for too long.
	socketLastActivity[socket.id] = Date.now();
	socket.onAny(() => { socketLastActivity[socket.id] = Date.now(); });

		// console.log("socket.handshake.auth.token = " + socket.handshake.auth.token);
		// console.log("socket.handshake.auth.clientID = " + socket.handshake.auth.clientID);

		if (isServerConnection(socket.handshake.auth)) {

			const {
			  token,
			  clientID, 
			  agent,
			  roomName,
			  userID,
			  username
			} = translateClientServerAuthToBazaar(socket.handshake.auth);
		  
		console.log("socket ID: " + socket.id);
		console.log("token = " + token);
		console.log("clientID = " + clientID);
		console.log("agent = " + agent);
		console.log("roomName = " + roomName);
		console.log("userID = " + userID);
		console.log("username = " + username); 
				
		socket.clientID = clientID;    		
		socket.agent = agent;  				// agent ==> roomName elsewhere in this file
		socket.roomName = roomName;         // roomName ==> teamNumber elsewhere in this file 
		socket.userID = userID;  
		room = agent + roomName; 
		//console.log("room: " + room); 
		
		logger = winston.createLogger({
			transports: [
				new (winston.transports.Console)()]
		});	
		setTeam_fromSocket(clientID,agent,roomName,userID,username,logger);
	
		let temporary = false; 
		let perspective = null; 
		addUser(socket, room, username, temporary, userID, perspective)
	}
	

    // when the client emits 'snoop', this listens and executes
	socket.on('snoop', async (room, id, perspective) => {
	
	   origin = socket.handshake.address
	   username = "Data Collector @ "+origin.address;
	   if(isBlank(room))
            room = "Limbo"
	
	    //don't log anything to the db if this flag is set
	    socket.temporary = false;
	
	    // store the username in the socket session for this client
	    socket.username = username;
	    // store the room name in the socket session for this client
	    socket.room = room;
            //socket.Id = id;
	    // add the client's username to the global list
	    if(!usernames[room])
	      usernames[room] = {};
	    usernames[room][username] = id;

            if(!user_perspectives[room])
              user_perspectives[room] = {};
            user_perspectives[room][username] = perspective;

	    // send client to room 1
	    socket.join(room);
	    // echo to client they've connected
		
	    loadHistory(socket, true);
	});


	// when the client emits 'adduser', this listens and executes
	socket.on('adduser', async (room, username, temporary, id, perspective) => {
	  //console.log("info", "Enter socket.on_adduser: -- room: " + room + "  -- username: " + username + "  -- id: " + id);
	    addUser(socket, room, username, temporary, id, perspective);
	  //console.log("info", "Exit socket.on_adduser");
	});
	// DIAGNOSTIC: listener counts — should always be 1; higher values mean stacked listeners from repeated connections
	console.log(`[DIAG][LISTENERS] socket.id=${socket.id} adduser=${socket.listenerCount('adduser')} sendchat=${socket.listenerCount('sendchat')} disconnect=${socket.listenerCount('disconnect')}`);


	// when the client emits 'sendchat', this listens and executes
	//
	// FIX: `data` may be the multimodal-encoded chat string proxy.py builds
	// in new_chat_message() -- "multimodal:::true;%;from:::<name>;%;speech:::<msg>"
	// -- when it's relaying a chat message an ACS participant typed, over
	// the one shared "ClientServer" socket for the room (see
	// registerPresenceUser's comment above for why that socket is shared).
	// This used to broadcast and log every such message under
	// socket.username -- whichever identity happened to be cached on that
	// shared socket -- so a message from anyone but that one cached
	// identity showed up attributed to the wrong sender. Now the actual
	// sender is pulled out of `data`'s `from` field when present, and only
	// falls back to socket.username for plain (non-multimodal) chat text,
	// e.g. a browser client sending its own message on its own socket.
	socket.on('sendchat', async (data)  => {
		//console.log("socket.on('sendchat'): socket.room = " + socket.room);
		// we tell the client to execute 'updatechat' with 2 parameters
		console.log("info","socket.on_sendchat: -- room: " + socket.room + "  -- username: " + socket.username + "  -- text: " + data);

		if (!socket.username)
			{ socket.username = "OPEBot" }

		const chatFields = parseMultimodalFields(data);
		const sender = chatFields.from || socket.username;
		const senderId = (socket.room in usernames && sender in usernames[socket.room])
			? usernames[socket.room][sender] : undefined;

		logMessage(socket, data, "text", sender, senderId);
                console.log("socket.on('sendchat'): socket.clientID = " + socket.clientID + " sender = " + sender);

		// logRoomMembership(socket.room, 'sendchat');

// 		if (socket.clientID == "ClientServer-NoEcho") {
// 			// Do nothing for no echo
// 		else if (socket.username == "MLAgent")
		if (sender == "MLAgent")
			io.sockets.in(socket.room).emit('interjection', { message: data });
		else {
			io.sockets.in(socket.room).emit('updatechat', sender, data);
			}
	});


// ================================= VERSION WITH ROOM EXPLICITLY SPECIFIED =================================
	// when the client emits 'sendchatwithroom', this listens and executes
	// FIX: same sender-attribution fix as 'sendchat' above.
	socket.on('sendchatwithroom', async (room, data)  => {
		//console.log("socket.on('sendchat'): socket.room = " + socket.room);
		// we tell the client to execute 'updatechat' with 2 parameters
		console.log("info","socket.on_sendchatwithroom: -- room: " + room + "  -- username: " + socket.username + "  -- text: " + data);

		if (!socket.username)
			{ socket.username = "OPEBot" }

		const chatFields = parseMultimodalFields(data);
		const sender = chatFields.from || socket.username;
		const senderId = (room in usernames && sender in usernames[room])
			? usernames[room][sender] : undefined;

		logMessage(socket, data, "text", sender, senderId);
                console.log("socket.on('sendchatwithroom: -- room: " + room + " socket.clientID = " + socket.clientID + " sender = " + sender);

		// logRoomMembership(room, 'sendchatwithroom');

// 		if (socket.clientID == "ClientServer-NoEcho") {
// 			// Do nothing for no echo
// 		else if (socket.username == "MLAgent")
		if (sender == "MLAgent")
			io.sockets.in(room).emit('interjection', { message: data });
		else
			io.sockets.in(room).emit('updatechat', sender, data);
	});



	// when the client emits 'sendfile', this listens and executes
	socket.on('sendfile', async (data)  => {
		logMessage(socket, data, "sendfile");
        console.log("socket.on('sendfile'): socket.room = " + socket.room + " socket.clientID = " + socket.clientID + " socket.username = " + socket.username);
		io.sockets.in(socket.room).emit('sendfile', socket.username, data);	
//		io.sockets.in(socket.room).emit('sendfile', socket.username, data, (ack) => {
//		if (ack) {
//			console.log('File sent successfully to at least one client in the room.');
//		} else {
//			console.log('No acknowledgement received. Potential delivery issues.');
//		}
	});


	// when the client emits 'logevent', this listens and executes
	socket.on('logevent', async (tag, details)  => {
		logMessage(socket, tag, details, "logevent");
        console.log("socket.on('logevent'): socket.clientID = " + socket.clientID + " socket.username = " + socket.username + " tag = " + tag + "  details = " + details);
        io.sockets.in(socket.room).emit('logevent', tag, details);		
	});


	// when the client emits 'logstate', this listens and executes
	socket.on('logstate', async (statetag, statevalue, sendlog, logtag)  => {
		logMessage(socket, statetag, statevalue, "logstate");
        console.log("socket.on('logstate'): socket.clientID = " + socket.clientID + " socket.username = " + socket.username + " statetag = " + statetag + "  statevalue = " + statevalue + " sendlog = " + sendlog + "  logtag = " + logtag);
        io.sockets.in(socket.room).emit('logstate', statetag, statevalue, sendlog, logtag);		
	});


	// when the client emits 'endevent', this listens and executes
	socket.on('endevent', async (enddata)  => {
		logMessage(socket, enddata, "endevent");
        console.log("socket.on('endevent'): socket.clientID = " + socket.clientID + " socket.username = " + socket.username + " enddata = " + enddata );
        io.sockets.in(socket.room).emit('endevent', enddata);		
	});


	// when the client emits 'sendcommandevent', this listens and executes
	socket.on('sendcommandevent', async (command)  => {
		logMessage(socket, command, "sendcommandevent");
        console.log("socket.on('sendcommandevent'): socket.clientID = " + socket.clientID + " command = " + command);
        io.sockets.in(socket.room).emit('sendcommandevent', command);		
	});

// ================================= VERSION WITH ROOM EXPLICITLY SPECIFIED =================================
	// when the client emits 'sendcommandeventwithroom', this listens and executes
	socket.on('sendcommandeventwithroom', async (room, command)  => {
		logMessage(socket, command, "sendcommandeventwithroom");
        console.log("socket.on('sendcommandeventwithroom'): room = " + room + "  socket.clientID = " + socket.clientID + " command = " + command);
        io.sockets.in(room).emit('sendcommandevent', command);		
	});



	// when the client emits 'starttimer', this listens and executes
	socket.on('starttimer', async (time)  => {
		logMessage(socket, command, "starttimer");
        console.log("socket.on('starttimer'): socket.clientID = " + socket.clientID + " time = " + command);
        io.sockets.in(socket.room).emit('starttimer', time);		
	});


	// when the client emits 'updatepresence', this listens and executes
	//
	// `data` is the multimodal-encoded presence string proxy.py builds in
	// new_present_message(): "multimodal:::true;%;from:::<name>;%;userID:::<id>;%;presence:::join"
	//
	// FIX: this used to blindly rebroadcast socket.username -- the identity
	// of whichever participant's join first established this shared
	// "ClientServer" socket (proxy.py opens ONE Bazaar socket per room, not
	// per participant) -- along with the raw `data` blob as an opaque
	// second argument that nothing here ever parsed. Every later
	// participant sharing that same socket was therefore never registered
	// in usernames[room]/user_sockets[room], so they never showed up as
	// present, even though their 'updatepresence' event clearly arrived
	// (visible in the proxy pod's logs). This parses the actual joining
	// participant out of `data` and registers them via
	// registerPresenceUser() instead of trusting socket.username.
	socket.on('updatepresence', async (data)  => {
		logMessage(socket, data, "updatepresence");

		const presenceFields = parseMultimodalFields(data);
		const presenceUsername = presenceFields.from || socket.username;
		const presenceUserID = presenceFields.userID;
		const presenceAction = presenceFields.presence || 'join';

		console.log("socket.on('updatepresence'): socket.clientID = " + socket.clientID +
			" presenceUsername = " + presenceUsername + " presenceUserID = " + presenceUserID +
			" presenceAction = " + presenceAction);

		if (presenceAction === 'join' &&
			!(socket.room in usernames && presenceUsername in usernames[socket.room])) {
			registerPresenceUser(socket, socket.room, presenceUsername, presenceUserID, null);
		} else {
			io.sockets.in(socket.room).emit('updatepresence', presenceUsername, presenceAction, presenceUserID, null);
		}
	});


	// when the client emits 'request', this listens and executes
	socket.on('request', async (data)  => {	
	//console.log("Enter socket.on_request"); 	
	//console.log("socket.username: " + socket.username);
		// io.sockets.in(socket.room).emit('updatechat', socket.username, data);
		socket.in(socket.room).broadcast.emit('updatechat', socket.username, data.value);
	//console.log("Exit socket.on_request"); 
	})
	
	

// 	// when the client emits 'sendpm', this listens and executes
// 	socket.on('sendpm', async (data, to_user)  => {
// 		console.log("info", "socket.on_sendpm - enter: -- room: " + socket.room + "  -- to_user: " + to_user + "  -- id: " + usernames[socket.room][socket.username]);
// 		printUserSockets("socket.on_sendpm");
// 		logMessage(socket, data, "private");
// 		console.log("info", "socket.on_sendpm: socket.username: " + socket.username + "  -- data: " + data);
// 		if (socket.username.startsWith('Private_')) {
// 			to_user = BOT_USERNAME;
// 		}
// 		console.log("info", "socket.on_sendpm - before specify socket: -- room: " + socket.room + "  -- to_user: " + to_user);
// 		const s = user_sockets[socket.room][to_user];
// 		if(s) {
// 			console.log("info", "socket.on_sendpm, emitting update_private_chat -- socket.username: " + socket.username + "  -- to_user: " + to_user + "  -- data: " + data);
// 			s.emit('update_private_chat', socket.username, data);
// 		} else {
// 			console.log("info", "socket.on_sendpm - target socket for user " + to_user + " is stale/disconnected -- did not emit");
// 				}
// 	});
// 	
// 	
		

	// when the client emits 'sendpm', this listens and executes
	socket.on('sendpm', async (data, to_user)  => {
		console.log("info", "socket.on_sendpm - enter: -- room: " + socket.room + "  -- to_user: " + to_user + "  -- id: " + usernames[socket.room][socket.username]);
		printUserSockets("socket.on_sendpm");
		logMessage(socket, data, "private");
		console.log("info", "socket.on_sendpm: socket.username: " + socket.username + "  -- data: " + data);
		if (socket.username.startsWith('Private_')) {
			console.log("info", "socket.on_sendpm from Private_... sending to emitToAgentOnly");
			emitToAgentOnly(socket.room, 'updatechat', socket.username, data);

			// Echo this message to any OTHER sockets in the same room that are
			// logged in under this exact same 'Private_*' username (e.g. a second
			// browser tab/window signed in as the same "Private_1" user), so every
			// live connection for that pseudo-user sees what was sent, with the
			// message still appearing to come from that same username.
			// The sender's own socket is deliberately excluded: private_space.html
			// already appends the message locally the instant it's sent (see
			// sendMessage()), so echoing it back to the sender too would show it
			// twice.
			const privateRoomSockets = (typeof io.sockets.sockets.values === 'function')
				? Array.from(io.sockets.sockets.values())
				: Object.values(io.sockets.sockets);
			const siblingPrivateSockets = privateRoomSockets.filter(
				(s) => s !== socket && s.room === socket.room && s.username === socket.username
			);
			if (siblingPrivateSockets.length > 0) {
				console.log("info", "socket.on_sendpm, echoing Private_ message to " + siblingPrivateSockets.length + " sibling socket(s) sharing username " + socket.username + " in room " + socket.room);
				siblingPrivateSockets.forEach((s) => s.emit('update_private_chat', socket.username, socket.username, data));
			} else {
				console.log("info", "socket.on_sendpm - no other sockets found sharing username " + socket.username + " in room " + socket.room + " -- nothing to echo");
			}
		} else {
			if (!to_user) {
				to_user = BOT_USERNAME;
			}
			console.log("info", "socket.on_sendpm - not from 'Private_: -- room: " + socket.room + "  -- to_user: " + to_user);
			// Emit to every connected socket that shares this room and username --
			// not just the single (and possibly stale/overwritten) socket cached in
			// user_sockets. A user can have more than one live connection for the
			// same room/username (e.g. multiple tabs or a reconnect race), and all
			// of them should receive the private chat update.
			const allSockets = (typeof io.sockets.sockets.values === 'function')
				? Array.from(io.sockets.sockets.values())
				: Object.values(io.sockets.sockets);
			const matchingSockets = allSockets.filter(
				(s) => s.room === socket.room && s.username === to_user
			);
			if (matchingSockets.length > 0) {
				console.log("info", "socket.on_sendpm, emitting update_private_chat to " + matchingSockets.length + " socket(s) -- socket.username: " + socket.username + "  -- to_user: " + to_user + "  -- data: " + data);
				matchingSockets.forEach((s) => s.emit('update_private_chat', to_user, socket.username, data));
			} else {
				console.log("info", "socket.on_sendpm - no connected socket for user " + to_user + " in room " + socket.room + " -- did not emit");
			}
		}
	});
	
	
    // when the client emits 'sendhtml', this listens and executes
	socket.on('sendhtml', async (data) => {
		// we tell the client to execute 'updatechat' with 2 parameters
		//console.log("sending html "+data+"on behalf of "+socket.username)
		
		logMessage(socket, data, "html");
		io.sockets.in(socket.room).emit('updatehtml', socket.username, data);
	});
	
	// when the client emits 'sendimage', this listens and executes
	socket.on('sendimage', async (data)  => {
		logMessage(socket, data, "image");
		io.sockets.in(socket.room).emit('updateimage', socket.username, data);
	});

 
	// when the client emits 'ready', this listens and executes
	socket.on('ready', async (data)  => {
		logMessage(socket, data, "ready");
		io.sockets.in(socket.room).emit('updateready', socket.username, data);
	});
	
        // when the client emits 'global_unready', this listens and executes
	socket.on('global_ready', async (data) => {
		logMessage(socket, "global "+data, "ready");
		io.sockets.in(socket.room).emit('update_global_ready', data);
	});

	socket.on('switchRoom', async (newroom) => {
		// leave the current room (stored in session)
	    if(socket.room in usernames && socket.username in usernames[socket.room])
	        delete usernames[socket.room][socket.username];
	    io.sockets.in(socket.room).emit('updateusers', usernames[socket.room]);
	    io.sockets.in(socket.room).emit('updatepresence', username,  'leave');
		
	    logMessage(socket, "leave", "presence");
	    socket.leave(socket.room);
	    // join new room, received as function parameter
	    socket.join(newroom);
	    // sent message to OLD room
	    // update socket session room title
	    socket.room = newroom;
	    
	    usernames[socket.room][socket.username] = username;
	    io.sockets.in(socket.room).emit('updateusers', usernames[socket.room]);
	    io.sockets.in(socket.room).emit('updatepresence', username, 'join');
	    
	    socket.emit('updaterooms', [room,], newroom);
	    logMessage(socket, "join", "presence");
	});
	
	socket.on("connect_error", (err) => {
	  console.log(`>>> ERROR >>> connect_error due to ${err.message}`);
	});

	// when the user disconnects... perform this
	socket.on('disconnect', async (reason) => {
	// DIAGNOSTIC: log disconnect reason — transport-level reasons (e.g. 'transport close', 'ping timeout') 
	// indicate the OS/Docker TCP stack is dropping connections and triggering reconnects that stack listeners
	console.log(`[DIAG][DISCONNECT] socket.id=${socket.id} reason=${reason} room=${socket.room} username=${socket.username}`);
    try {
    	console.log("info", "socket.on_disconnect: -- room: " + socket.room + "  -- username: " + socket.username + "  -- id: " + usernames[socket.room][socket.username]);
    	printUserSockets("disconnect"); 
    } catch (e) {
    }


	// TEMPORARILY DISTINGUISHING BY EXISTENCE OF AUTH TOKEN
	// NOTE: this used to *skip* the usernames/user_sockets/numUsers cleanup
	// entirely for token-bearing (server/agent) connections, which is why
	// stale entries for those sockets kept piling up forever. Cleanup now
	// always runs via removeSocketFromRoom(); the token branch just adds
	// its extra socket.leave(token) on top.
 	if ( typeof socket.handshake.auth.token !== 'undefined' && socket.handshake.auth.token ) {
	//console.log("token is NOT 'undefined'; issuing -leave- with token");
		socket.leave(socket.handshake.auth.token);
	}

	removeSocketFromRoom(socket);

	if (socket.room)
		socket.leave(socket.room);

  });
});