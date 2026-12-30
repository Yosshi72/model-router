"""Best-effort lifecycle and attention reporting to a Herdr pane."""
import os
import subprocess
import time


class HerdrReporter:
    SOURCE = "custom:model-router"
    AGENT = "Model Router"

    def __init__(self, binary, pane):
        self.binary = binary
        self.pane = pane
        self.sequence = time.time_ns()

    @classmethod
    def from_env(cls):
        if os.getenv("HERDR_ENV") != "1":
            return None
        binary = os.getenv("HERDR_BIN_PATH")
        pane = os.getenv("HERDR_PANE_ID")
        return cls(binary, pane) if binary and pane else None

    def _run(self, args):
        try:
            subprocess.run(
                [self.binary, *args], stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                check=False, timeout=0.75,
            )
        except (OSError, subprocess.SubprocessError):
            # Herdr is an optional UI integration; it must not interrupt chat.
            pass

    def report(self, state, message=None):
        self.sequence = max(self.sequence + 1, time.time_ns())
        args = ["pane", "report-agent", self.pane,
                "--source", self.SOURCE, "--agent", self.AGENT,
                "--state", state, "--seq", str(self.sequence)]
        if message:
            args.extend(("--message", message))
        self._run(args)

    def notify(self, title, body, sound):
        self._run(["notification", "show", title, "--body", body, "--sound", sound])

    def release(self):
        self.sequence = max(self.sequence + 1, time.time_ns())
        self._run(["pane", "release-agent", self.pane,
                   "--source", self.SOURCE, "--agent", self.AGENT,
                   "--seq", str(self.sequence)])
