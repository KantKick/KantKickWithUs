"""A manifest from Steam's own content host, by request code.

**Rebuilt, not copied.** The shape of this route was read out of two public
tools that use it -- `jericjan/SMD` and `mcbabel/Steam-Manifest-Downloader` --
and the code here is written against this repository's own primitives. What was
taken is the *protocol*, which is a fact about Valve's content server and
cannot be invented. What was not taken is any of their code, and this module
deliberately does not do several things theirs does:

| | theirs | here | why |
|---|---|---|---|
| the request-code URL | a NaCl-encrypted constant in the source, with the key committed beside it | a plain HTTPS constant | the "encryption" is theatre -- the author says so in the source -- and a constant that is committed next to its own key is not a secret, it is a costume |
| the request-code response | read as a string and used | read as a string and **parsed** (`cdn._parse_code`), and anything that is not an unsigned decimal is refused | a response body that is not a code must never reach a URL |
| the manifest fetch | `timeout=None`, no status check | `cdn.http_get`, which times out and returns `None` on any failure, then `has_magic` and `_manifest_is` | a 404 HTML page named `.manifest` on disk is a poisoning failure |
| the transport | plain HTTP to the service | **HTTPS only** | a request code is a bearer credential for that build; sending it in cleartext hands it to anyone on the path, and the same service answers over HTTPS with the same code |
| key sources | first writer wins, no comparison | not this module's business -- `keys.py` compares | a wrong key that wins silently surfaces later as a chunk SHA mismatch |
| anything else | a vendored 79 MB downloader, a DLL sideloader, a telemetry call | none | `zaku` installs the downloader on demand, proxies the client itself and sends nothing anywhere |

**What the route is.** Steam's content server serves a manifest at
`/depot/<depot>/manifest/<manifest>/5/<request code>`, and the request code is
what says *which* manifest of that depot is meant. Valve's own client gets one
from a CM session. The services below give one out for a manifest id, with no
session and no entitlement -- which is the whole reason a title this tool has
no licence to can be listed at all.

**Three services, and only two of them are anonymous.** The third wants a
request to name itself and answers capacity with a `429` carrying
`Retry-After`; both of those are things it *documents*, and neither has been
measured here. `manifestdex.md` has the whole surface and says which lines are
the vendor's claim rather than this repository's evidence.

**The codes are per-request and ephemeral.** Every call to a service returns a
different code for the same manifest. They are not a credential and not a cache
key, and nothing here stores one.

**Nothing is trusted before it is checked.** The bytes that come back are held
to the same standard as a mirror's: they must look like a manifest, and they
must describe *exactly* the depot and manifest that were asked for. A
substituted code therefore cannot make this tool accept a different build --
the most it can do is produce a manifest that is refused.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cdn
import log


@dataclass(frozen=True)
class Service:
    """One request-code service: where it is, as whom, and how it says "busy".

    Three fields because the three services differ in three ways, and each is
    something the transport has to be *told*: a URL to format, a user agent to
    send instead of `cdn.USER_AGENT`, and whether a `429` is an instruction or a
    fault. A record rather than a string because the third service documents
    both of the last two and the first two document neither -- a bare string
    would have to be special-cased somewhere else, which is where a service
    quietly stops being asked the way it asked to be.
    """

    url: str
    agent: str = ""              # "" is `cdn.USER_AGENT`, a browser's string
    retry_after: bool = False    # act on a documented `429` rather than flatten it

    def url_for(self, manifest_id: int) -> str:
        return self.url.format(manifest=int(manifest_id))

    def headers(self) -> dict[str, str] | None:
        """`None` when the service did not ask to be anyone in particular.

        `None` rather than a copy of the transport's own default: the browser
        string belongs to `cdn.USER_AGENT`, and duplicating it here would mean
        two places to change it and one of them stale.
        """
        return {"User-Agent": self.agent} if self.agent else None

    def get(self, manifest_id: int, timeout: int) -> bytes | None:
        return cdn.http_get(self.url_for(manifest_id), timeout=timeout,
                            headers=self.headers(),
                            retry_after=self.retry_after)


# A request code is asked for over HTTPS, and the services are tried in this
# order. All three are public and unauthenticated; none is ours.
#
# **The third is the one that documents what it wants**, which is why the ladder
# is a tuple of records: it names the client it will answer (`ManifestDeX/1.0`,
# so a browser string is explicitly not what it asked for) and it reports
# capacity with a `429` carrying `Retry-After`, the only answer in this module
# worth waiting on. `cdn.RETRY_AFTER_CAP` is how long that wait is allowed to be.
REQUEST_CODE_SERVICES = (
    Service("https://gmrc.wudrm.com/manifest/{manifest}"),
    Service("https://manifest.steam.run/api/manifest/{manifest}"),
    Service("https://manifest.manifestdex.com/{manifest}",
            agent="ManifestDeX/1.0", retry_after=True),
)

# Steam's content host. The path is the one Valve's own content server serves
# a manifest on, and the host is the one the public tools use.
CDN_HOSTS = (
    "https://steampipe.akamaized.net",
)

TIMEOUT = 45


def manifest_url(depot_id: int, manifest_id: int, code: str,
                 host: str = CDN_HOSTS[0]) -> str:
    """The content-server URL for one manifest, given a request code."""
    return (f"{host}/depot/{int(depot_id)}/manifest/{int(manifest_id)}/5/{code}")


def request_code(manifest_id: int, timeout: int = TIMEOUT) -> tuple[str, str]:
    """`(code, where)`. `code` is `""` when no service answered with one.

    The response is parsed rather than trusted: `cdn._parse_code` accepts a bare
    unsigned decimal or one inside `{"content": "..."}`, and refuses everything
    else. A service that answers with an error page must not turn into a URL.

    One at a time, in the list's order: this is a fallback, not a race, and
    asking three services at once would spend somebody else's rate limit on a
    code the first one was going to give. A service that says it is at capacity
    is not skipped past in silence -- the wait and the reason are in the log.
    """
    for service in REQUEST_CODE_SERVICES:
        url = service.url_for(manifest_id)
        body = service.get(manifest_id, timeout)
        if not body:
            continue
        code = cdn._parse_code(body.decode("utf-8", "replace"))
        if code:
            return code, url
        log.warn(f"{url} did not answer with a request code")
    return "", ""


def fetch_manifest(depot_id: int, manifest_id: int, out: Path | str = "",
                   timeout: int = TIMEOUT) -> tuple[bytes | None, str]:
    """Manifest bytes for one build, from Steam's content host.

    `(raw, where)`, where is `""` on failure. The bytes are checked the same
    way a mirror's are -- they must look like a manifest, and they must
    describe exactly the depot and manifest asked for -- so a code that answers
    for a different build is refused rather than used.

    The cache is consulted first and written on success, exactly as the mirror
    route does: the bytes are content-addressed by (depot, manifest), so a
    cached copy is always the same build.
    """
    depot_id, manifest_id = int(depot_id), int(manifest_id)

    cached = cdn.cached_manifest(out, depot_id, manifest_id)
    if cached is not None:
        return cached, f"cache {cdn.cache_dir(out)}/{cdn.manifest_name(depot_id, manifest_id)}"

    code, where = request_code(manifest_id, timeout=timeout)
    if not code:
        log.warn(f"no service gave a request code for manifest {manifest_id}")
        return None, ""

    for host in CDN_HOSTS:
        url = manifest_url(depot_id, manifest_id, code, host)
        body = cdn.http_get(url, timeout=timeout)
        if not body:
            continue
        if not cdn.has_magic(body):
            log.warn(f"{url} returned {len(body)} bytes that are not a manifest")
            continue
        if not cdn._manifest_is(body, depot_id, manifest_id):
            log.warn(f"{url} returned a manifest for a different build; "
                     "not using it")
            continue
        log.note(f"manifest {depot_id}/{manifest_id} from {url} "
                 f"({len(body)} bytes, request code from {where})")
        if out:
            cdn.cache_manifest(out, depot_id, manifest_id, body)
        return body, url

    log.warn(f"no content host had a manifest for depot {depot_id} "
             f"manifest {manifest_id}")
    return None, ""
