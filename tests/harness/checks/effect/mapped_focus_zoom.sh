#!/usr/bin/env bash
# harness: outputs=1
# Stationary focus and the magnifier must use the same screen mapping as the pointer.
set -euo pipefail
cat > "$UMBRIEL_RUNTIME_DIR/flip.glsl" <<'GLSL'
uniform float external_offset;
uniform float external_probe;
uniform float umbriel_live_available;
vec4 screen(vec2 uv) {
  if (umbriel_live_available < 0.5) return umbriel_sample(uv);
  vec2 source = vec2(external_offset - uv.x, uv.y);
  if (external_probe > 0.5) return source.x < 0.5 ? vec4(1, 0, 0, 1) : vec4(0, 0, 1, 1);
  return umbriel_sample(source);
}
GLSL
cat >> "$UMBRIEL_CONFIG" <<'TOML'
[layout]
mode = "dwindle"
[animation]
enabled = false
[input.focus]
follows_mouse = "always"
[input.cursor]
follows_focus = false
hide_timeout_ms = 0
[effects]
screen = "flip"
in_capture = true
[effects.preset.flip]
kind = "screen"
shader = "flip.glsl"
TOML
"$UMBRIEL" msg config-reload > /dev/null
for title in left right; do
  "$UMBRIEL_UNMAP_CLIENT" "mapped-$title" 1200 700 > "$UMBRIEL_RUNTIME_DIR/$title.log" 2>&1 &
  for _ in $(seq 80); do
    "$UMBRIEL" windows --json | jq -e --arg title "mapped-$title" 'any(.[]; .title == $title)' > /dev/null && break
    sleep 0.05
  done
  "$UMBRIEL" windows --json | jq -e --arg title "mapped-$title" 'any(.[]; .title == $title)' > /dev/null
done
"$UMBRIEL" settle > /dev/null

python3 - <<'PY'
import json
import os
import socket
import subprocess
import threading
import time
from pathlib import Path

exe = os.environ['UMBRIEL']
image = str(Path(os.environ['UMBRIEL_RUNTIME_DIR']) / 'zoom.png')


def run(*args):
    return subprocess.check_output(args, text=True, timeout=10)


def move(x):
    run(os.environ['UMBRIEL_POINTER_CLIENT'], '1280', '720', 'move', str(x), '300')
    run(exe, 'settle')


def active():
    return next(view['title'] for view in json.loads(run(exe, 'windows', '--json')) if view['active'])


def send(producer, replies, cursor_with_screen, probe, offset):
    request = {
        'cmd': 'effect-uniforms', 'version': 2, 'kind': 'screen', 'output': 'HEADLESS-1',
        'uniforms': [{'name': 'external_offset', 'type': 'float', 'value': offset},
                     {'name': 'external_probe', 'type': 'float', 'value': probe}],
        'input_mapping': [-1, 0, offset, 0, 1, 0, 0, 0, 1],
        'cursor_with_screen': cursor_with_screen,
    }
    producer.sendall((json.dumps(request) + '\n').encode())
    assert json.loads(replies.readline()) == {'ok': True}


def edge_at(x):
    run('grim', '-s', '1', '-o', 'HEADLESS-1', image)
    for dx, expected in [(-8, (0, 0, 255)), (8, (255, 0, 0))]:
        actual = tuple(map(int, run(os.environ['UMBRIEL_PIXEL_PROBE'], image, 'pixel', str(x + dx), '360').split()))
        assert actual == expected, f'expected edge at {x}, pixel at {x + dx} is {actual}'


def focus_case():
    move(400)
    assert active() == 'mapped-right', 'motion did not focus the displayed window'
    run(exe, 'msg', 'window-swap-left')
    run(exe, 'settle')
    assert active() == 'mapped-left', 'stationary refocus used raw coordinates after the swap'


def zoom_case(cursor_with_screen):
    move(400)
    edge_at(640)
    run(exe, 'msg', 'zoom-in')
    run(exe, 'settle')
    edge_at(580 if cursor_with_screen else 700)
    move(480)
    edge_at(600 if cursor_with_screen else 680)
    assert active() == ('mapped-right' if cursor_with_screen else 'mapped-left'), 'zoom changed the input target'
    if cursor_with_screen:
        # A new mapping moves the displayed cursor without pointer motion.
        publish(True, 1, 0.9)
        edge_at(472)
        # A mode change returns the anchor to raw coordinates, still without motion.
        publish(False, 1, 0.9)
        edge_at(520)
    run(exe, 'msg', 'zoom-reset')
    run(exe, 'settle')


with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as producer:
    producer.settimeout(3)
    producer.connect(os.environ['UMBRIEL_SOCKET'])
    snapshot = (False, 0, 1)
    stop = threading.Event()
    lock = threading.Lock()
    with producer.makefile('rb') as replies:
        def publish(cursor_mode, probe, offset):
            global snapshot
            with lock:
                snapshot = (cursor_mode, probe, offset)
                send(producer, replies, *snapshot)
            run(exe, 'settle')

        def feed():
            while not stop.wait(0.03):
                with lock:
                    send(producer, replies, *snapshot)

        worker = threading.Thread(target=feed, daemon=True)
        worker.start()
        try:
            publish(False, 0, 1)
            focus_case()
            for cursor_mode in (False, True):
                publish(cursor_mode, 1, 1)
                zoom_case(cursor_mode)
        finally:
            stop.set()
            worker.join(timeout=3)
            assert not worker.is_alive()
PY
