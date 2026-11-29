"""The activity feed shown on each page: newest first, capped, with de-duplication
so a loop that fails every half second logs its error once, not hundreds of times."""
import datetime
import uuid


class ActivityLog:
    def __init__(self, limit: int = 100):
        self.limit = limit
        self.entries = []
        self._errors = {}        # source -> last error text reported
        self._notices = set()    # keys of notices already shown

    def add(self, type_, text, **details):
        self.entries.insert(0, {
            "id": str(uuid.uuid4()),
            "timestamp": datetime.datetime.now(datetime.UTC).isoformat(),
            "type": type_, "text": text, "details": details,
        })
        del self.entries[self.limit:]

    def report(self, source, error=None):
        """Record a loop's outcome: each distinct error once, then one recovery line."""
        text = None if error is None else f"{source} failed: {error}"
        if text == self._errors.get(source):
            return
        self._errors[source] = text
        if text:
            self.add("ERROR", text)
        else:
            self.add("INFO", f"{source} recovered")

    def notice_once(self, key, type_, text):
        """Show a notice the first time `key` occurs, until `forget(key)`."""
        if key not in self._notices:
            self._notices.add(key)
            self.add(type_, text)

    def forget(self, key):
        self._notices.discard(key)
