"""Bounded, read-only HTTP client for documented public services."""

import json
import time
import urllib.error
import urllib.parse
import urllib.request

HOSTS = {
    "pmc-oa-opendata.s3.amazonaws.com",
    "www.ebi.ac.uk",
    "europepmc.org",
    "api.crossref.org",
    "api.datacite.org",
    "api.biorxiv.org",
    "www.biorxiv.org",
    "www.medrxiv.org",
    "eutils.ncbi.nlm.nih.gov",
    "www.ncbi.nlm.nih.gov",
    "pmc.ncbi.nlm.nih.gov",
    "ftp.ncbi.nlm.nih.gov",
    "static-content.springer.com",
    "media.springernature.com",
    "link.springer.com",
    "www.nature.com",
    "www.frontiersin.org",
    "journals.plos.org",
    "ngdc.cncb.ac.cn",
    "zenodo.org",
    "api.figshare.com",
    "api.datadryad.org",
    "datadryad.org",
    "ndownloader.figshare.com",
}


def address(base, **params):
    return base + "?" + urllib.parse.urlencode(params)


def trusted(url):
    p = urllib.parse.urlsplit(url)
    return (
        p.scheme == "https"
        and p.hostname in HOSTS
        and not p.username
        and not p.password
        and p.port in (None, 443)
    )


class Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not trusted(newurl):
            raise ValueError("Unapproved redirect host")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Client:
    def __init__(self):
        self.opener = urllib.request.build_opener(Redirect())
        self.last = {}

    def bytes(self, url, cap=12_000_000, accept="*/*"):
        if not trusted(url):
            raise ValueError("Unapproved source URL")
        host = urllib.parse.urlsplit(url).hostname
        for attempt in range(3):
            time.sleep(max(0, 0.4 - (time.monotonic() - self.last.get(host, 0))))
            self.last[host] = time.monotonic()
            req = urllib.request.Request(
                url,
                headers={
                    "User-Agent": "PopSeqAtlas/1.0 (public sequencing metadata)",
                    "Accept-Encoding": "identity",
                    "Accept": accept,
                },
            )
            try:
                with self.opener.open(req, timeout=25) as resp:
                    if int(resp.headers.get("Content-Length") or 0) > cap:
                        raise ValueError("Download exceeds metadata file limit")
                    data = resp.read(cap + 1)
                    if len(data) > cap:
                        raise ValueError("Download exceeds metadata file limit")
                    return data
            except urllib.error.HTTPError as err:
                if err.code not in (408, 429, 500, 502, 503, 504) or attempt == 2:
                    raise
                delay = err.headers.get("Retry-After", "")
                if delay.isdigit() and int(delay) > 60:
                    raise
                time.sleep(int(delay) if delay.isdigit() else 2**attempt)
            except (OSError, TimeoutError):
                if attempt == 2:
                    raise
                time.sleep(2**attempt)

    def json(self, url):
        return json.loads(self.bytes(url, accept="application/json"))
