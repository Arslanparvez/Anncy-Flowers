"""Local process abuse limits; deploy edge limits for multiple replicas."""
import threading
import time
from collections import OrderedDict
from fastapi.responses import JSONResponse


class RequestLimits:
    def __init__(self, app, max_bytes=2 * 1024 * 1024, per_minute=600):
        self.app, self.max_bytes, self.per_minute = app, max_bytes, per_minute
        self.clients = OrderedDict()
        self.lock = threading.Lock()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        peer = (scope.get("client") or ("unknown", 0))[0]
        now = time.monotonic()
        with self.lock:
            start, count = self.clients.pop(peer, (now, 0))
            if now - start >= 60:
                start, count = now, 0
            self.clients[peer] = (start, count + 1)
            while len(self.clients) > 10000:
                self.clients.popitem(last=False)
        if count >= self.per_minute:
            return await JSONResponse({"detail": "Too many requests; retry shortly"}, 429,
                                       headers={"Retry-After": "60"})(scope, receive, send)
        # Buffer only up to the cap before forwarding; cap applies even without Content-Length.
        messages, size = [], 0
        while True:
            message = await receive()
            size += len(message.get("body", b""))
            if size > self.max_bytes:
                return await JSONResponse({"detail": "Request body exceeds 2 MiB"}, 413)(scope, receive, send)
            messages.append(message)
            if not message.get("more_body", False):
                break
        async def replay():
            return messages.pop(0) if messages else await receive()
        await self.app(scope, replay, send)
