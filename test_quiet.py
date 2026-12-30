"""No tests here: keeps the others off the internet. The real thing looks from
threads of its own, which would outlive whatever a test had stood in for it."""

import skywatch
import updates


def on():
    skywatch.Watch.look = updates.Releases.look = lambda self, now: None
