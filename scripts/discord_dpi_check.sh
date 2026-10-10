#!/bin/sh
# Подбор стратегии обхода блокировки Discord (см. docs/DISCORD.md).
#
# Поднимает tpws на свободном порту с каждой стратегией по очереди и считает,
# сколько запросов к Discord прошло. Рядом — контрольный незаблокированный хост:
# часть стратегий чинит Discord, но ломает обычный трафик, и такую брать нельзя.
#
# Между запросами пауза: фильтр после срабатывания придерживает адрес на
# несколько секунд, и плотный цикл занижает результат.
#
# Запуск на сервере:  sh scripts/discord_dpi_check.sh
TPWS=${TPWS:-/home/langame/zapret-v72.13/binaries/linux-x86_64/tpws}
PORT=${PORT:-10800}
TRIES=${TRIES:-20}
POST_TRIES=${POST_TRIES:-5}
TARGET=https://discord.com/api/v10/gateway
CONTROL=https://api.telegram.org/
# Отправка сообщения — то, ради чего контур существует, и мерить надо её.
# Короткий GET проходит и на негодной стратегии: ответ на POST заметно длиннее,
# и стратегии, режущие обратный поток (--mss), спотыкаются именно здесь.
# Задать BOT_TOKEN и TEST_CHANNEL — канал в служебном сервере, не в боевом:
# каждая попытка пишет туда сообщение и тут же его удаляет.
BOT_TOKEN=${BOT_TOKEN:-}
TEST_CHANNEL=${TEST_CHANNEL:-}

[ -x "$TPWS" ] || { echo "не найден tpws: $TPWS"; exit 1; }

check() {
  timeout 15 curl -s -o /dev/null -w '%{http_code}' --socks5-hostname 127.0.0.1:$PORT "$1"
}

run() {
  desc="$1"; shift
  "$TPWS" --socks --bind-addr=127.0.0.1 --port=$PORT "$@" >/tmp/tpws-check.log 2>&1 &
  pid=$!
  sleep 1
  if ! kill -0 "$pid" 2>/dev/null; then
    echo "  не запустился — $desc: $(tail -1 /tmp/tpws-check.log)"
    return
  fi
  ok=0
  i=1
  while [ $i -le "$TRIES" ]; do
    [ "$(check "$TARGET")" = "200" ] && ok=$((ok + 1))
    sleep 2
    i=$((i + 1))
  done
  ctrl=0
  i=1
  while [ $i -le 5 ]; do
    [ "$(check "$CONTROL")" != "000" ] && ctrl=$((ctrl + 1))
    i=$((i + 1))
  done
  post_result=""
  if [ -n "$BOT_TOKEN" ] && [ -n "$TEST_CHANNEL" ]; then
    post_ok=0
    i=1
    while [ $i -le "$POST_TRIES" ]; do
      body=$(timeout 25 curl -s --socks5-hostname 127.0.0.1:$PORT -X POST         -H "Authorization: Bot $BOT_TOKEN" -H "Content-Type: application/json"         -d '{"content":"проверка стратегии обхода"}'         "https://discord.com/api/v10/channels/$TEST_CHANNEL/messages")
      msg_id=$(echo "$body" | grep -o '"id": *"[0-9]*"' | head -1 | grep -o '[0-9][0-9]*')
      if [ -n "$msg_id" ]; then
        post_ok=$((post_ok + 1))
        timeout 25 curl -s -o /dev/null --socks5-hostname 127.0.0.1:$PORT -X DELETE           -H "Authorization: Bot $BOT_TOKEN"           "https://discord.com/api/v10/channels/$TEST_CHANNEL/messages/$msg_id"
      fi
      sleep 2
      i=$((i + 1))
    done
    post_result=", отправка $post_ok/$POST_TRIES"
  fi
  kill "$pid" 2>/dev/null
  wait "$pid" 2>/dev/null
  echo "  discord $ok/$TRIES$post_result, контроль $ctrl/5 — $desc  [$*]"
}

echo "цель: $TARGET, попыток на стратегию: $TRIES"
run "текущая: sniext+1 + disorder + mss 88" --split-pos=sniext+1 --disorder --mss=88
run "sniext+1 + disorder"                   --split-pos=sniext+1 --disorder
run "sniext+1 + oob"                        --split-pos=sniext+1 --oob
run "1,sniext+1 + disorder + oob"           --split-pos=1,sniext+1 --disorder --oob
run "midsld + oob"                          --split-pos=midsld --oob
run "1,midsld + oob + tlsrec midsld"        --split-pos=1,midsld --oob --tlsrec=midsld
run "sniext+1 + disorder + mss 1200"        --split-pos=sniext+1 --disorder --mss=1200
echo
echo "Годится стратегия с высокими discord И отправкой, при контроле 5/5."
echo "Прописать в ExecStart ~/.config/systemd/user/tpws.service, затем:"
echo "  systemctl --user daemon-reload && systemctl --user restart tpws"
