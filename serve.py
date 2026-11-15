"""Run Jarvis with the desktop screen only (no microphone, no keyboard prompt).

    python serve.py

Close the window and press Ctrl+C here to stop. For the screen together with voice and the
terminal, run  python jarvis.py --ui  instead.
"""

import threading

from events import EventBus
from server import WebApprover, open_window, start_in_thread
from service import JarvisService
from terminal_client import TerminalView


def main() -> None:
    bus = EventBus()
    web_approver = WebApprover(bus)
    service = JarvisService(bus, approver=lambda action, device, typed_only: web_approver(action, device, typed_only))
    TerminalView(bus, lambda text: None, lambda: service.name)   # prints to this console; nothing is spoken
    service.start()
    url, stop = start_in_thread(service, web_approver)
    print("Screen address (only works on this computer):", url.split("?")[0])
    print("Opened in:", open_window(url))
    print("Press Ctrl+C here to stop.")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        stop()
        print("\nStopped.")


if __name__ == "__main__":
    main()
