# UI notes for the backend

- DELETE /api/table/... and POST /api/logout never read the request body. A client that sends one leaves bytes on the keep-alive
  connection and the next request fails with 501 "Unsupported method ('{}GET')". The UI sends no body for those two calls, but the
  server should drain Content-Length for every request (call `self._body()` or read and discard in `_route`).
- Playbooks: there is no "insert after row N". Adding a step to a middle playbook POSTs at the end and calls `move up` repeatedly.
  An endpoint like `POST /api/table/playbooks` with `after_id` would be cleaner.
- Proxy values can contain a login. The UI shows host:port only and makes such cells read-only, but the API still returns the raw value;
  the server should mask it.
- `queue_videos` dry run returns `marks` but no `result.plan`, so the preview shows a per-row table, not a task list.
