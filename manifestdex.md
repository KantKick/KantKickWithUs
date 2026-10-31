# ManifestDeX — the vendor's surface, and what this tree does with it

`manifest.manifestdex.com` answers one question with one call: **the request code
for a manifest id**, as plain text. Since 2026-10-27 it is the third entry in
`gmrc.REQUEST_CODE_SERVICES`, behind the two anonymous services and never in
front of them.

**Every statement here about the service is documented** — read off the site's
own documentation, not measured. Every statement about this repository is read
off the source, and the ones that say *measured* are asserted by `zaku_check` on
every run. That is still the opposite of [`ryuu.md`](ryuu.md), where the rows
worth having are the measurements that contradict the docs.

## The one endpoint

| | |
|---|---|
| Method and path | `GET /{manifestId}` |
| Path parameter | `manifestId` — `uint64`, required, "the manifest GID as a nonzero decimal integer" |
| Required header | `User-Agent: ManifestDeX/1.0` — "requests must identify the client as ManifestDeX/1.0" |
| Response body | a plain-text unsigned 64-bit integer |
| Transport | HTTPS, which is what the docs' own example uses |

```
curl -H "User-Agent: ManifestDeX/1.0" \
     https://manifest.manifestdex.com/5191741311888999039
```

The id in that example has the shape `gmrc` already deals in: no depot, no app, no
branch, no key. A request code is per *manifest*, which is why this is a
one-variable service — the same shape as the two already in the ladder.

## The four documented statuses

| Status | What the docs call it | What this tree does |
|---|---|---|
| `200` | the request code, plain text | `cdn._parse_code` — one bare decimal of at most 24 digits; anything else is refused |
| `429` | capacity reached | waits out `Retry-After`, once, capped at `cdn.RETRY_AFTER_CAP`; a second `429` is the answer |
| `502` | request rejected — "the request could not be completed" | nothing: logged, `None`, and the ladder is over |
| `504` | request timeout — "did not complete before the deadline" | the same |

**Five answers are not documented**: no `400` for a malformed id, no `401`/`403`
(there is no credential to refuse), no `404` for a manifest it does not hold, and
nothing in the `5xx` range beyond `502`/`504`. A service that documents four
answers and can send a fifth is the case a client has to survive, and every
undocumented one arrives at `cdn.http_get` as the same `None` — a fault, not an
absence. That is deliberate: this is the last service in the ladder, so there is
nothing left to fall through to, and "no code for this build" is the honest report
either way.

## Rate limit

- **60 HTTP requests per minute**, per client.
- `429` carries `Retry-After`. The prose says "the number of seconds", so
  `cdn.parse_retry_after` accepts a positive integer and nothing else — an HTTP
  date, a blank, a negative and a missing header all read as *no wait*.
- No key, no account, no per-day quota named, and no stated consequence for
  exceeding 60/min beyond the `429`.

## Where it sits in the ladder

`gmrc.REQUEST_CODE_SERVICES` is a tuple of `Service` records — `url`, `agent`,
`retry_after` — because this is the only service of the three that asks to be
addressed differently, and each difference has to be *handed to the transport*
rather than special-cased beside it. A record means the two anonymous services
keep calling `cdn.http_get` exactly as they always did, and this one carries its
own two answers to the question "how should I be asked".

| | the two anonymous ones | ManifestDeX |
|---|---|---|
| identity | none — a bare `GET` | `User-Agent: ManifestDeX/1.0`, sent by `Service.headers()` |
| the body | a bare decimal, or `{"content": "..."}` | a bare decimal, and nothing else documented |
| capacity | unstated, unsignalled | `429` + `Retry-After`, waited out once |
| other failures | unstated | `502` rejected, `504` timeout |
| position | first, then second | **last**, and only when both of the others said nothing |

**The body needed no new parser.** `cdn._parse_code` already accepts a bare
decimal of up to 24 digits, which is what a `200` is documented to be — and what
the two others answer with when they answer at all.

**The header needed one, so the transport gained a keyword rather than a second
transport.** `cdn.http_get(..., headers=...)` has always overridden
`cdn.USER_AGENT`; what is new is that the ladder passes the per-service value
instead of nothing.

**`429` needed the other one.** `cdn.http_get` used to return `None` for every
status but `404`/`410`, so "at capacity" and "gone" arrived identically and
`Retry-After` was never read. It now takes `retry_after=` — off by default, on for
this service alone — and on a `429` waits `parse_retry_after`'s answer, once, then
tries again. The wait is capped at **5 seconds** (`RETRY_AFTER_CAP`) rather than
taken at its word: the caller is holding a sweep, and a library that sits for an
hour because a third party is busy looks exactly like a library that is working.

**One at a time, in order.** This is a fallback, not a race: asking all three at
once would spend somebody else's rate limit on a code the first one was going to
give.

## What is measured, and what is only documented

| Claim | Status |
|---|---|
| this tree sends `User-Agent: ManifestDeX/1.0` to this host and a browser string to the other two | **measured** — `zaku_check`, on the header that reaches the transport |
| a `429` is waited out once and the second answer is taken | **measured** — `urlopen` replaced, so the decision is tested and no socket is opened |
| a second `429` is final, and a caller that did not ask never sleeps | **measured**, same seam |
| the retry value is clamped, and a date/garbage/negative/missing header is no wait | **measured** — `cdn.parse_retry_after`, a pure function |
| the ladder's order, and that only this service gets an agent | **measured** |
| `200` is a bare decimal; `429`/`502`/`504` mean what the docs say; 60 requests a minute; no `404` exists | **documented only** |

**No request has been made from this tree to this host.** Every vendor claim above
is still a claim, and the code is written to survive the ones that turn out to be
wrong the way the others survived: a wrong status is a `None`, a bad body is
refused by `_parse_code`, and a code that answers for a different build is refused
by `_manifest_is` before it can be cached.

## What a live run would settle

1. **One request, two headers.** With `User-Agent: ManifestDeX/1.0` and with a
   browser string, because the docs say a request *must* identify as that client
   and never say what a wrong one gets. `403`, `502` and silence are all plausible.
2. **A manifest the service cannot have.** `0` is ruled out by "nonzero"; the real
   question is a valid-shaped id nobody has, because that answer decides whether
   "no code for this build" is distinguishable from "the service is down".
3. **The same manifest twice.** `gmrc.py` records that the codes it gets today are
   per-request and ephemeral — two calls, two codes. A *stable* code here would be
   a cache key rather than a credential, and that changes what may be stored.
4. **A `429`, deliberately.** It is the only status carrying a header and the only
   one a client must act on — and the only part of this file whose client-side
   half has been tested against a fake of it rather than the thing itself.
5. **Nothing about the fetch.** The content host and path are Valve's, not this
   service's (`gmrc.manifest_url`:
   `https://steampipe.akamaized.net/depot/<d>/manifest/<m>/5/<code>`), and
   `gmrc.fetch_manifest` already refuses bytes that are not a manifest or not the
   build that was asked for.

## What this file is not

Not a claim that any of the vendor's documentation has been checked. The docs' own
description says the *source code and method* are available for purchase, so what
is written above is the HTTP surface only. Two services already answer this
question for free; the third is redundancy for when they are down, and a
dependency on a second vendor for when they are not.
