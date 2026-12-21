#!/bin/zsh
# usage: run.sh NAME INBOX(true|false) KILL(yes|no)
export PATH=/opt/homebrew/opt/openjdk@21/bin:$PATH DOCKER_HOST=unix://$HOME/.docker/run/docker.sock
D=/Applications/Docker.app/Contents/Resources/bin/docker
J=${J:-$(cd "$(dirname "$0")/.." && pwd)/target/inbox-consumer-0.1.0.jar}
LOG=${LOG:?set LOG to the NASA July 1995 access log}
NAME=$1; INBOX=$2; KILL=$3; T=$NAME
kt(){ $D exec resume-env-broker-1 /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 "$@"; }
kg(){ $D exec resume-env-broker-1 /opt/kafka/bin/kafka-consumer-groups.sh --bootstrap-server localhost:9092 "$@"; }
kt --create --topic $T --partitions 3 >/dev/null; kt --create --topic $T.DLT --partitions 3 >/dev/null

app(){ java -jar $J --app.inbox.enabled=$INBOX --app.topic=$T --spring.kafka.consumer.group-id=$NAME; }
app > $NAME.consumer1.log 2>&1 &
PID=$!
sleep 14
$D exec resume-env-db-1 psql -U app -qc "TRUNCATE inbox, hourly_traffic"
java -Dloader.main=dev.flowguard.inbox.Replay -cp $J org.springframework.boot.loader.launch.PropertiesLauncher $LOG $T 140000 2 > /tmp/$NAME.replay.log 2>&1 &
RP=$!
T0=$(python3 -c "import time;print(time.time())")
if [ "$KILL" = yes ]; then
  sleep 6; kill -9 $PID; echo "killed consumer at $(date +%T)"
  $D exec resume-env-db-1 psql -U app -tc "select count(*) from inbox" | tr -d ' \n'; echo " inbox rows at kill"
  app > $NAME.consumer2.log 2>&1 &
  PID=$!
fi
wait $RP
for i in $(seq 1 90); do
  LAG=$(kg --describe --group $NAME 2>/dev/null | awk 'NR>2 && $6 ~ /^[0-9]+$/ {s+=$6} END{print s+0}')
  [ "$LAG" = 0 ] && break; sleep 2
done
T1=$(python3 -c "import time;print(time.time())"); python3 -c "print('drain seconds from first send to zero lag: %.1f for 279992 messages -> %.0f msg/s' % ($T1-$T0-0, 279992/($T1-$T0)))"
sleep 3; kill $PID 2>/dev/null
$D exec resume-env-db-1 psql -U app -tc "select 'requests', sum(requests), 'bytes', sum(bytes), 'inbox', (select count(*) from inbox) from hourly_traffic"
