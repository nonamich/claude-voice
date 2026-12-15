#!/usr/bin/env python3
"""Voice bridge: use Claude Code's built-in dictation to type into any focused field.

  bridge.py toggle   start/stop recording (starts the daemon on first use)
  bridge.py daemon   run the daemon in the foreground
  bridge.py stop     stop the daemon

A hidden `claude` TUI lives in a pty. Held Space (hold mode) records,
the transcript is read from its prompt box and inserted into the focused window
into the focused window with ONE clipboard paste after stopping (never per-character
typing: xdotool remaps the X keymap per Cyrillic char and GNOME Shell freezes).
Nothing is ever submitted to the model.
"""
import fcntl
import os
import select
import socket
import subprocess
import sys
import threading
import time

D = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, D)
import evkeys  # noqa: E402  (Wayland: kernel virtual keyboard)
import xkeys  # noqa: E402  (XTest via ctypes: never touches the X keymap)

WAYLAND = bool(os.environ.get("WAYLAND_DISPLAY"))
GTK_ENV = dict(os.environ, GDK_BACKEND="x11")  # GTK helpers run on XWayland, see NOTES (Wayland)

SOCK = os.path.join(D, "bridge.sock")
LOG = os.path.join(D, "bridge.log")
STATE = os.path.join(D, "state")
PIDFILE = os.path.join(D, "pid")
LOCK = os.path.join(D, "daemon.lock")
DRYRUN = os.path.join(D, "dryrun")
LIVE = os.path.join(D, "live.txt")   # live transcript, shown by the tray overlay
FINAL = os.path.join(D, "final.txt") # text composed in the overlay (may contain manual edits)
COLS, ROWS = 120, 30
IDLE_EXIT = 365 * 24 * 3600  # stays alive (tray icon) until 'Quit dictation'


def log(msg):
    with open(LOG, "a") as f:
        f.write(time.strftime("%H:%M:%S ") + msg + "\n")


def notify(msg):
    subprocess.Popen(
        ["notify-send", "-t", "2500", "-h", "string:x-canonical-private-synchronous:voice",
         "Voice", msg],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ---------------------------------------------------------------- client ----
def send_cmd(cmd):
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(60)
    s.connect(SOCK)
    s.sendall(cmd.encode())
    try:
        reply = s.recv(1024).decode()
    except ConnectionResetError:
        reply = "closed"
    s.close()
    return reply


def client(cmd):
    # Ignore extra presses while the daemon is still starting (they would
    # queue up and immediately stop the recording).
    try:
        if cmd == "toggle" and open(STATE).read().strip() == "starting":
            os.kill(int(open(PIDFILE).read()), 0)
            return "starting"
    except (OSError, ValueError):
        pass
    try:
        return send_cmd(cmd)
    except (FileNotFoundError, ConnectionRefusedError):
        if cmd == "stop":
            return "not running"
    if os.path.exists(SOCK):
        os.unlink(SOCK)
    subprocess.Popen([sys.executable, os.path.abspath(__file__), "daemon"],
                     start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        time.sleep(0.2)
        if os.path.exists(SOCK):
            try:
                return send_cmd(cmd)
            except ConnectionRefusedError:
                pass
    notify("Dictation daemon failed to start (see bridge.log)")
    return "error"


# ---------------------------------------------------------------- daemon ----
def mic_streams():
    """Number of apps currently capturing from any microphone."""
    try:
        out = subprocess.run(["pactl", "list", "source-outputs", "short"],
                             capture_output=True, text=True, timeout=2).stdout
        return len([l for l in out.splitlines() if l.strip()])
    except Exception:
        return 0


class Daemon:
    def __init__(self):
        import pexpect
        import pyte
        self.pexpect, self.pyte = pexpect, pyte
        self.child = None
        self.mode = "idle"   # idle | recording | finishing | flushing
        self.prev = ""
        self._last_sync = 0.0
        self.lock = threading.Lock()
        self.job_token = 0      # identifies the current paste job (cancel bumps it)
        self.job_done = False
        self.target_win = None
        self.compose_text = ""
        self.mic_count = 0
        self.base = None
        threading.Thread(target=self._mic_monitor, daemon=True).start()
        self.set_state("starting")
        self.spawn()

    @property
    def recording(self):
        return self.mode == "recording"

    def set_state(self, st):
        with open(STATE, "w") as f:
            f.write(st)

    # --- text insertion: one clipboard paste (Ctrl+V / Ctrl+Shift+V in terminals).
    def _safe_to_type(self):
        """False while a modifier key is down (Ctrl+Alt still held from the hotkey would
        turn our Ctrl+V into Ctrl+Alt+V) or while the screen is locked."""
        try:
            if WAYLAND:
                held = evkeys.held_modifiers()   # None without /dev/input access: cannot tell
            else:
                with xkeys.Display() as d:
                    held = d.held_modifiers()
            if held:
                return False
            lock = subprocess.run(
                ["gdbus", "call", "--session", "--dest", "org.gnome.ScreenSaver",
                 "--object-path", "/org/gnome/ScreenSaver",
                 "--method", "org.gnome.ScreenSaver.GetActive"],
                capture_output=True, text=True, timeout=1).stdout
            return "true" not in lock
        except Exception:
            return False  # when unsure, do not type

    @staticmethod
    def _is_terminal():
        try:
            wid = subprocess.check_output(["xdotool", "getactivewindow"], timeout=1).decode().strip()
            cls = subprocess.check_output(["xprop", "-id", wid, "WM_CLASS"], timeout=1).decode().lower()
        except Exception:
            return False
        return any(t in cls for t in ("terminal", "kitty", "alacritty", "xterm", "tilix",
                                      "konsole", "terminator", "wezterm", "foot", "ptyxis"))

    @staticmethod
    def _clip_get():
        try:
            r = subprocess.run(["xclip", "-selection", "clipboard", "-o", "-t", "UTF8_STRING"],
                               capture_output=True, timeout=1)
            return r.stdout if r.returncode == 0 else None
        except Exception:
            return None

    _clip_proc = None

    @classmethod
    def _clip_set(cls, data):
        """Hand the text to a helper that owns the clipboard until someone else copies."""
        if cls._clip_proc and cls._clip_proc.poll() is None:
            cls._clip_proc.terminate()
        primary = ["--primary"] if WAYLAND else []    # Shift+Insert pastes PRIMARY in terminals
        p = subprocess.Popen(["/usr/bin/python3", os.path.join(D, "clipset.py")] + primary,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, env=GTK_ENV)
        p.stdin.write(data)
        p.stdin.close()
        p.stdout.readline()          # "ready"
        cls._clip_proc = p

    def _active_window(self):
        """None on Wayland: no window ids, so the paste goes to whatever window has focus."""
        if WAYLAND:
            return None
        try:
            return subprocess.check_output(["xdotool", "getactivewindow"], timeout=1).decode().strip()
        except Exception:
            return None

    def _paste_worker(self, text, token):
        """Runs off the main loop: wait for released modifiers, refocus the window dictation
        started in, paste once. The text stays in the clipboard so it can be pasted anywhere."""
        data = text.encode()
        try:
            waited = time.time()
            while not os.path.exists(DRYRUN) and not self._safe_to_type():
                if token != self.job_token:
                    return
                if time.time() - waited > 8:
                    self._clip_set(data)
                    notify("Keys were held too long - text copied, press Ctrl+V to insert")
                    log("paste skipped: modifiers held; text left in clipboard")
                    return
                time.sleep(0.05)
            if token != self.job_token:
                return
            if os.path.exists(DRYRUN):
                return
            self._clip_set(data)                      # stays there: paste it anywhere later
            for _ in range(20):                       # wait until the new owner is visible
                if self._clip_get() == data:
                    break
                time.sleep(0.05)
            if self.target_win and self._active_window() != self.target_win:
                subprocess.run(["wmctrl", "-i", "-a", hex(int(self.target_win))], timeout=2)
                time.sleep(0.35)                      # let the overlay hide and focus return
            time.sleep(0.12)                          # clipboard managers need a moment
            if token != self.job_token:
                return
            if WAYLAND:
                evkeys.paste()
            else:
                keys = ("Control_L", "Shift_L", "v") if self._is_terminal() else ("Control_L", "v")
                with xkeys.Display() as d:
                    d.combo(*keys)
            time.sleep(0.15)
        except Exception as e:
            log("paste error: %r" % e)
            notify("Paste failed - text copied, press Ctrl+V to insert")
        finally:
            if token == self.job_token:
                self.job_done = True

    def _mic_monitor(self):
        # off the main loop: pactl must never delay the key-repeat sent to claude
        while True:
            time.sleep(0.7)
            self.mic_count = mic_streams() if self.recording else 0

    @staticmethod
    def clean(t):
        return t.replace("█", "").replace("▇", "").strip()

    def live_sync(self):
        """Publish the transcript so far for the tray overlay (no typing into apps)."""
        now = time.time()
        if now - self._last_sync < 0.1:
            return
        self._last_sync = now
        t = self.clean(self.input_text())
        if t != self.prev:
            self.prev = t
            tmp = LIVE + ".tmp"
            with open(tmp, "w") as f:
                f.write(t)
            os.replace(tmp, LIVE)

    def spawn(self):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("CLAUDE") and k != "ANTHROPIC_API_KEY"}
        env["TERM"] = "xterm-256color"
        self.screen = self.pyte.Screen(COLS, ROWS)
        self.stream = self.pyte.ByteStream(self.screen)
        self.child = self.pexpect.spawn("claude", [], cwd=os.path.join(D, "work"),
                                        dimensions=(ROWS, COLS), env=env)
        self.mode = "idle"
        self.ready = False
        self.born = time.time()

    def pump(self, t=0.2):
        end = time.time() + t
        while True:
            left = max(0.0, end - time.time())
            try:
                self.stream.feed(self.child.read_nonblocking(65536, timeout=left))
            except self.pexpect.TIMEOUT:
                return True
            except self.pexpect.EOF:
                log("claude exited")
                return False
            if time.time() >= end:
                return True

    def text(self):
        return "\n".join(l.rstrip() for l in self.screen.display)

    def input_text(self):
        """Text inside the prompt box (between the two rule lines)."""
        lines = [l.rstrip() for l in self.screen.display]
        start = None
        for i in range(len(lines) - 1, -1, -1):
            if lines[i].startswith("❯"):
                start = i
                break
        if start is None:
            return ""
        parts = [lines[start][1:].strip()]
        for l in lines[start + 1:]:
            if l.startswith("─") or not l.strip():
                break
            parts.append(l.strip())
        txt = " ".join(p for p in parts if p).strip()
        return "" if txt.startswith('Try "') else txt

    def wait_ready(self, timeout=40):
        end = time.time() + timeout
        while time.time() < end:
            if not self.pump(0.3):
                return False
            t = self.text()
            if "Yes, I trust this folder" in t or "New MCP server found" in t:
                log("blocked by dialog:\n" + t)
                notify("Hidden claude needs a one-time confirmation (see bridge.log)")
                return False
            if "API Usage Billing" in t or "Not logged in" in t or "/login" in t:
                log("hidden claude is not logged in:\n" + t)
                notify("Dictation needs login: run 'claude' in a terminal, then /login")
                return False
            if "❯" in t and "hold space to speak" in t or "tap" in t and "❯" in t:
                self.ready = True
                self.set_state("idle")
                return True
            if "❯" in t and time.time() > end - timeout + 6:
                self.ready = True
                self.set_state("idle")
                return True
        return False

    def recycle(self):
        """Restart the hidden claude (a long-lived one can lose its voice connection)."""
        log("recycling hidden claude")
        self.empties = 0
        self.set_state("starting")
        try:
            self.child.close(force=True)
        except Exception:
            pass
        self.spawn()
        self.wait_ready()

    def ensure_alive(self):
        if not self.child.isalive():
            self.spawn()
        if not self.ready:
            return self.wait_ready()
        return True

    def start_recording(self):
        # hold mode: first press, then key-repeat (sent by the main loop)
        self.child.send(" ")
        self.pump(0.6)
        self.prev = ""
        self.base = None
        self.target_win = self._active_window()
        self.rec_started = time.time()
        with open(LIVE, "w") as f:
            f.write("")
        self.mode = "recording"
        self.set_state("recording")
        return "recording"

    def begin_finish(self):
        """Second press: returns at once; tick() waits for the final transcript."""
        self.mode = "finishing"
        self.set_state("transcribing")
        self.fin_t0 = time.time()
        self.fin_last, self.fin_since = "", self.fin_t0
        return "finishing"

    def tick(self):
        """Non-blocking progress of finishing/pasting, called from the main loop."""
        now = time.time()
        if self.mode == "finishing":
            self.live_sync()
            t = self.input_text()
            if t != self.fin_last:
                self.fin_last, self.fin_since = t, now
            done = ((t and now - self.fin_since > 0.6) or
                    (not t and now - self.fin_t0 > 5) or now - self.fin_t0 > 12)
            if done:
                text = self.clean(self.input_text()) or self.recover_submitted()
                if not text:
                    # nothing heard: hidden claude may be stale - record its screen, recycle it
                    log("empty transcript; screen:\n" + self.text())
                    self.empties = getattr(self, "empties", 0) + 1
                    self.stale = self.empties >= 2      # one empty take is usually just silence
                else:
                    self.empties = 0
                self.compose_text = text
                self.prev = ""
                tmp = LIVE + ".tmp"
                with open(tmp, "w") as f:
                    f.write(text)
                os.replace(tmp, LIVE)
                try:
                    os.unlink(FINAL)
                except OSError:
                    pass
                self.mode = "composing"
                self.set_state("composing")     # the overlay now hands back its final text
                self.comp_t0 = now
        elif self.mode == "composing":
            if os.path.exists(FINAL):
                text = open(FINAL).read().strip()
            elif now - self.comp_t0 > 2.5:
                text = self.compose_text        # overlay not running: use our own transcript
            else:
                return
            if not text:
                self.finish_idle()
                return
            self.mode = "pasting"
            self.job_done = False
            self.job_token += 1
            self.paste_t0 = now
            self.paste_len = len(text)
            self.set_state("pasting")
            threading.Thread(target=self._paste_worker, args=(text, self.job_token),
                             daemon=True).start()
        elif self.mode == "pasting":
            if self.job_done or now - self.paste_t0 > 20:
                log("inserted %d chars (%.1fs after stop)" % (self.paste_len, now - self.fin_t0))
                self.clear_input()
                self.finish_idle()

    def finish_idle(self):
        self.mode = "idle"
        self.set_state("idle")
        if getattr(self, "stale", False) or time.time() - getattr(self, "born", time.time()) > 21600:
            self.stale = False
            self.recycle()
        for f in (LIVE, FINAL):
            try:
                os.unlink(f)
            except OSError:
                pass

    def cancel(self, why="cancelled"):
        """Drop the pending insertion and reset."""
        self.job_token += 1
        self.clear_input()
        self.finish_idle()
        log(why)
        return "cancelled"

    def recover_submitted(self):
        """If tap mode auto-submitted, take the text from history and interrupt."""
        lines = [l.rstrip() for l in self.screen.display]
        hist = [l for l in lines if l.startswith("❯ ") and len(l) > 2]
        if len(hist) >= 1 and ("esc to interrupt" in self.text() or "…" in self.text()):
            self.child.send("\x1b")
            self.pump(0.5)
            log("recovered auto-submitted text")
            return hist[-1][2:].strip()
        return ""

    def clear_input(self):
        for ctrl in ("\x15", "\x15", "\x03"):
            self.child.send(ctrl)
            self.pump(0.3)
            if not self.input_text():
                return

    def toggle(self):
        if not self.ensure_alive():
            return "error"
        if self.mode == "recording":
            return self.begin_finish()
        if self.mode in ("finishing", "composing", "pasting"):
            return self.cancel("cancelled by user")
        return self.start_recording()

    def abort(self, why):
        """Another app started recording: stop quietly so the two don't type over each other."""
        self.cancel("aborted: " + why)
        notify(why)


def daemon():
    lock = os.open(LOCK, os.O_CREAT | os.O_RDWR)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return  # another daemon already owns the lock
    d = Daemon()
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(SOCK)
    srv.listen(4)
    log("daemon up")
    with open(PIDFILE, "w") as f:
        f.write(str(os.getpid()))
    tray = subprocess.Popen(['/usr/bin/python3', os.path.join(D, 'tray.py'), str(os.getpid())],
                            stdout=subprocess.DEVNULL, stderr=open(os.path.join(D, 'tray.log'), 'w'),
                            env=GTK_ENV)
    d.wait_ready()
    last_use = time.time()
    try:
        while time.time() - last_use < IDLE_EXIT:
            wait = 0.033 if d.mode == "recording" else (0.05 if d.mode != "idle" else 1.0)
            r, _, _ = select.select([srv, d.child.child_fd], [], [], wait)
            if d.recording:
                d.child.send(" ")
                d.live_sync()
                last_use = time.time()
            if srv in r:
                conn, _ = srv.accept()
                cmd = conn.recv(64).decode().strip()
                last_use = time.time()
                try:
                    if cmd == "toggle":
                        reply = d.toggle()
                    elif cmd == "stop":
                        conn.sendall(b"bye")
                        conn.close()
                        break
                    elif cmd == "dump":
                        log("dump:\n" + d.text())
                        reply = "ok"
                    else:
                        reply = "unknown"
                except Exception as e:  # keep the daemon alive
                    log("error: %r" % e)
                    reply = "error"
                conn.sendall(reply.encode())
                conn.close()
            elif d.child.child_fd in r:
                # short pump while recording keeps the key-repeat gap small
                if not d.pump(0.01 if d.recording else 0.05):
                    d.spawn()
            d.tick()
    finally:
        tray.terminate()
        try:
            d.child.close(force=True)
        finally:
            if os.path.exists(SOCK):
                os.unlink(SOCK)
        log("daemon down")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "toggle"
    if mode == "daemon":
        daemon()
    else:
        print(client(mode))
