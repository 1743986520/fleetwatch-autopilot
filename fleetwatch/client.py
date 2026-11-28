"""HTTP client for the monitoring API (Python standard library only).

Two operations:
* fetch_nodes()      — GET the configured API URL, parse the node list.
* restart_service()  — POST to the remediation endpoint for one service.

Any network or JSON problem raises FetchError; the agent catches it, writes
an "error" trace line and skips the cycle instead of crashing.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request


class FetchError(Exception):
    """Raised when the monitoring API cannot be fetched or parsed."""


class MonitorClient:
    def __init__(
        self,
        api_url: str,
        timeout: float = 5.0,
        restart_url_template: str = "",
    ) -> None:
        self.api_url = api_url
        self.timeout = timeout
        self.restart_url_template = restart_url_template

    # -- reads ---------------------------------------------------------------
    def fetch_nodes(self) -> list:
        try:
            request = urllib.request.Request(
                self.api_url, headers={"Accept": "application/json"}
            )
            with urllib.request.urlopen(request, timeout=self.timeout) as resp:
                raw = resp.read()
        except (urllib.error.URLError, OSError) as exc:
            raise FetchError(f"fetch failed: {exc}") from exc
        try:
            data = json.loads(raw.decode("utf-8", errors="replace"))
        except json.JSONDecodeError as exc:
            raise FetchError(f"invalid JSON from monitoring API: {exc}") from exc
        if isinstance(data, dict):
            nodes = data.get("nodes")
        else:
            nodes = data
        if not isinstance(nodes, list):
            raise FetchError("unexpected payload shape: expected a node list")
        return nodes

    # -- the one mutating operation ------------------------------------------
    def restart_url(self, node_id: str) -> str:
        if self.restart_url_template:
            return self.restart_url_template.format(
                node_id=urllib.parse.quote(node_id, safe="")
            )
        parts = urllib.parse.urlparse(self.api_url)
        origin = f"{parts.scheme}://{parts.netloc}"
        return (
            f"{origin}/api/nodes/"
            f"{urllib.parse.quote(node_id, safe='')}/restart-service"
        )

    def restart_service(self, node_id: str, service: str) -> dict:
        url = self.restart_url(node_id)
        body = json.dumps({"service": service}).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=body,
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as resp:
                raw = resp.read()
        except (urllib.error.URLError, OSError) as exc:
            raise FetchError(f"restart request failed: {exc}") from exc
        try:
            result = json.loads(raw.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            return {"ok": True, "raw": raw[:200].decode("utf-8", errors="replace")}
        if isinstance(result, dict):
            return result
        return {"ok": True, "result": result}
