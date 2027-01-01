"""Closes conversations whose work is over, and sees that they are (agent-windows/Closer.cs): a conversation counts as
closed only once it is seen gone. One that stays is closed again a few times, then that is told, and it is watched on, so
that one its owner ends by hand is known too. Used for the tasks a conversation gives out (delegations.py) and a team's
members (teams.py). The conversations are closed and looked at without this object's lock."""
import threading
import time

MOST_TRIES = 3      # how often closing is tried before it is told that it failed


class Closer:
    def __init__(self, close, retry=3.0):
        self.close_one, self.retry = close, retry
        self.lock, self.going = threading.Lock(), {}

    def close(self, terminal, state_of, told):
        """Closes a conversation. `told` hears "" once it is gone, or after the last try why it is not."""
        with self.lock:
            if not terminal or terminal in self.going:
                return
            self.going[terminal] = {"told": told, "tries": 0, "next": 0.0, "error": "", "failed": False, "busy": False}
        self._look(terminal, state_of)

    def sweep(self, state_of):
        """Now and then: those that were not gone yet."""
        with self.lock:
            due = [terminal for terminal, one in self.going.items() if not one["busy"] and time.monotonic() >= one["next"]]
        for terminal in due:
            self._look(terminal, state_of)

    def _look(self, terminal, state_of):
        with self.lock:
            one = self.going.get(terminal)
            if one is None or one["busy"]:
                return
            one["busy"] = True
        problem, gone = "", self._gone(terminal, state_of)
        if not gone and one["tries"] < MOST_TRIES:
            one["tries"] += 1
            try:
                self.close_one(terminal)
                one["error"] = ""
            except Exception as error:
                one["error"] = str(error) or type(error).__name__
            gone = self._gone(terminal, state_of)
        elif not gone and not one["failed"]:
            one["failed"], problem = True, one["error"] or "程序没有退出"
        with self.lock:
            one["busy"], one["next"] = False, time.monotonic() + self.retry
            if gone:
                self.going.pop(terminal, None)
        if gone or problem:
            one["told"](problem)

    @staticmethod
    def _gone(terminal, state_of):
        try:
            return not state_of(terminal)
        except Exception:
            return False
