"""Show Codex OSC 7501 status reports next to the tmux window name."""

import os
import re
import select
import subprocess
import sys
from contextlib import closing


BADGE = {
    "working": "#[fg=white,bg=blue,bold] ▶ #[default]",
    "done": "#[fg=#63ff95,bg=#005c30,nobold,noreverse] ✓ #[default]",
    "error": "#[fg=white,bg=red,bold] × #[default]",
    "blocked": "#[fg=black,bg=yellow,bold] ! #[default]",
    "question": "#[fg=black,bg=yellow,bold] ? #[default]",
    "permission": "#[fg=black,bg=yellow,bold] 批 #[default]",
    "auth": "#[fg=black,bg=yellow,bold] 登录 #[default]",
    "idle": "",
}

# Ignore reports with an ID. They belong to dialogs with their own lifecycle.
PREFIX = b"\x1b]7501;state="
REPORT = re.compile(
    re.escape(PREFIX)
    + rb"(?:(working|idle|done|error|blocked):app=codex"
    rb"(?::kind=(permission|question|auth))?|(clear))(?:\x1b\\|\x07)"
)


def reports(chunks):
    pending = b""
    for chunk in chunks:
        if chunk is None:
            yield "clear"
            return
        data = pending + chunk
        end = 0
        for match in REPORT.finditer(data):
            yield (match[2] or match[1] or match[3]).decode("ascii")
            end = match.end()
        # Keep a short prefix in case a control sequence spans two reads.
        start = data.rfind(b"\x1b]", max(end, len(data) - 80))
        tail = data[start:] if start >= 0 else b""
        if tail and (tail.startswith(PREFIX) or PREFIX.startswith(tail)):
            pending = tail
        else:
            pending = b"\x1b" if data.endswith(b"\x1b") else b""


def chunks(pane_pid):
    if sys.platform != "darwin":
        yield from iter(lambda: os.read(0, 65536), b"")
        return

    # On macOS, watch for process exit so a Codex crash releases the pane pipe.
    group = subprocess.check_output(["ps", "-p", pane_pid, "-o", "tpgid="])
    with closing(select.kqueue()) as queue:
        events = [
            select.kevent(0, filter=select.KQ_FILTER_READ, flags=select.KQ_EV_ADD),
            select.kevent(int(group), filter=select.KQ_FILTER_PROC,
                          flags=select.KQ_EV_ADD, fflags=select.KQ_NOTE_EXIT),
        ]
        while True:
            ready = queue.control(events, 2)
            events = []
            for event in ready:
                if event.filter == select.KQ_FILTER_PROC:
                    yield None
                    return
                data = os.read(0, 65536)
                if not data:
                    return
                yield data


def monitor(socket, pane, pane_pid):
    tmux = ["tmux", "-S", socket]
    # The title can indicate work or a pending request. Only a done event marks completion.
    title = subprocess.check_output(
        tmux + ["display-message", "-pt", pane, "#{pane_title}"], text=True
    )
    initial = "idle"
    if title.startswith(("[ ! ] Action Required", "[ . ] Action Required")):
        initial = "blocked"
    elif re.match(r"^[⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏] ", title):
        initial = "working"

    def update(value):
        subprocess.run(tmux + ["set-option", "-pt", pane, "@codex_badge", BADGE[value]])

    update(initial)
    # Always handle the first event so idle can clear a restored badge.
    state = None
    for event in reports(chunks(pane_pid)):
        if event == "clear":
            subprocess.run(tmux + ["pipe-pane", "-t", pane])
            break
        if event != state:
            update(event)
            state = event
    # Another tool may have replaced the pipe. On EOF, remove only our badge.
    subprocess.run(tmux + ["set-option", "-upt", pane, "@codex_badge"])


if __name__ == "__main__":
    monitor(*sys.argv[1:])
