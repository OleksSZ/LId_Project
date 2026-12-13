"""Low-footprint page downloader: streams the body and stops at a byte limit."""

import time
from dataclasses import dataclass

import httpx


@dataclass
class FetchResult:
    url: str
    final_url: str = ""
    status_code: int | None = None
    html: str = ""
    elapsed_ms: int | None = None
    size_bytes: int = 0
    truncated: bool = False
    ssl_valid: bool | None = None
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error and self.status_code is not None and self.status_code < 400 and bool(self.html)


def _is_ssl_error(exc: Exception) -> bool:
    text = repr(exc).lower()
    return "certificate" in text or "ssl" in text


class PageFetcher:
    """Two clients: a normal one, and one that skips certificate checks.

    A site with a broken certificate is still worth auditing (and it is itself a finding),
    so on an SSL error the request is repeated without verification and ssl_valid is set to False.
    """

    def __init__(self, timeout: float, max_bytes: int, user_agent: str, max_connections: int = 20):
        headers = {"User-Agent": user_agent, "Accept": "text/html,application/xhtml+xml", "Accept-Language": "uk,ru;q=0.8,en;q=0.6"}
        limits = httpx.Limits(max_connections=max_connections, max_keepalive_connections=max_connections // 2)
        common = dict(timeout=timeout, follow_redirects=True, headers=headers, limits=limits, max_redirects=6)
        self.secure = httpx.AsyncClient(**common)
        self.insecure = httpx.AsyncClient(verify=False, **common)
        self.max_bytes = max_bytes

    async def close(self) -> None:
        await self.secure.aclose()
        await self.insecure.aclose()

    async def fetch(self, url: str, max_bytes: int | None = None) -> FetchResult:
        result = await self._fetch(self.secure, url, max_bytes)
        if result.error and result.error.startswith("SSL"):
            retry = await self._fetch(self.insecure, url, max_bytes)
            retry.ssl_valid = False if not retry.error else None
            return retry
        if result.error and url.startswith("https://") and "connect" in result.error:
            # Some small-business sites still have no HTTPS at all.
            retry = await self._fetch(self.secure, "http://" + url[len("https://"):], max_bytes)
            if not retry.error:
                return retry
        return result

    async def _fetch(self, client: httpx.AsyncClient, url: str, max_bytes: int | None) -> FetchResult:
        limit = max_bytes or self.max_bytes
        result = FetchResult(url=url)
        started = time.perf_counter()
        try:
            async with client.stream("GET", url) as response:
                result.status_code = response.status_code
                result.final_url = str(response.url)
                content_type = response.headers.get("content-type", "")
                if content_type and "html" not in content_type and "xml" not in content_type:
                    result.error = f"Не HTML ({content_type.split(';')[0]})"
                    return result
                chunks: list[bytes] = []
                async for chunk in response.aiter_bytes():
                    chunks.append(chunk)
                    result.size_bytes += len(chunk)
                    if result.size_bytes >= limit:
                        result.truncated = True
                        break
                body = b"".join(chunks)
                result.html = body.decode(response.encoding or "utf-8", errors="replace")
                if result.final_url.startswith("https://"):
                    result.ssl_valid = client is self.secure
        except httpx.TimeoutException:
            result.error = "Тайм-аут"
        except httpx.TooManyRedirects:
            result.error = "Забагато редиректів"
        except httpx.HTTPError as exc:
            text = repr(exc).lower()
            if _is_ssl_error(exc):
                result.error = "SSL: " + type(exc).__name__
            elif "name or service not known" in text or "nodename nor servname" in text or "name resolution" in text \
                    or "no address associated" in text or "getaddrinfo" in text:
                result.error = "Домен не існує (DNS)"
            else:
                result.error = "Помилка з'єднання (connect): " + type(exc).__name__
        except Exception as exc:  # malformed URLs, decoding problems: report, don't crash the run
            result.error = f"{type(exc).__name__}: {exc}"[:200]
        finally:
            result.elapsed_ms = int((time.perf_counter() - started) * 1000)
        return result
