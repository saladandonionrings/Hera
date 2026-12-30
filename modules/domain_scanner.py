import requests

from core import rdap
from core.display import console

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
DOH_URL = "https://dns.google/resolve"

# How many individual subdomains/TXT records to print inline before
# collapsing the rest into a "+N more" line - crt.sh can return thousands
# of certificate-transparency entries for a large domain.
MAX_SUBDOMAINS_SHOWN = 40
MAX_TXT_SHOWN = 10


class DomainScanner:
    """Domain OSINT: WHOIS (via RDAP), DNS records (resolve/dig-equivalents
    via DNS-over-HTTPS) and subdomain enumeration via crt.sh's certificate
    transparency log search."""

    def __init__(self, domain):
        self.domain = domain.strip().rstrip(".")

    def scan(self):
        console.module_header("DOMAIN")
        self._whois()
        self._dns_records()
        self._subdomains()
        return True

    def _whois(self):
        data, err = rdap.lookup("domain", self.domain)
        if not data:
            console.warning("WHOIS", err or "No data")
            return

        console.success("Domain", data.get("ldhName") or self.domain)

        registrar = rdap.entity_name(data, "registrar")
        if registrar:
            console.info("Registrar", registrar)

        registrant = rdap.entity_name(data, "registrant")
        if registrant:
            console.info("Registrant", registrant)

        registered = rdap.event_date(data, "registration")
        if registered:
            console.info("Registered", registered)

        expires = rdap.event_date(data, "expiration")
        if expires:
            console.info("Expires", expires)

        last_changed = rdap.event_date(data, "last changed")
        if last_changed:
            console.info("Last Changed", last_changed)

        statuses = data.get("status") or []
        if statuses:
            console.info("Status", ", ".join(statuses))

        ns = rdap.nameservers(data)
        if ns:
            console.info("Nameservers (WHOIS)", ", ".join(ns))

    def _doh(self, record_type):
        """DNS-over-HTTPS (Google's public resolver, JSON API) - covers the
        same record types as `dig`/`nslookup` without depending on those
        system binaries being installed wherever Hera runs. Returns a list
        of each answer's raw record data (empty list for NOERROR-but-empty,
        None on an outright request failure)."""
        try:
            res = requests.get(
                DOH_URL,
                params={"name": self.domain, "type": record_type},
                headers={"accept": "application/dns-json"},
                timeout=10,
            )
            data = res.json()
        except Exception:
            return None
        if data.get("Status") != 0:
            return []
        return [a.get("data") for a in (data.get("Answer") or []) if a.get("data")]

    def _dns_records(self):
        a_records = self._doh("A")
        if a_records:
            # "resolve IP", "nslookup" and "dig +short" are all the same
            # forward A-record lookup under the hood - presented as
            # separate lines since that's what was asked for.
            console.success("Resolve (A)", ", ".join(a_records))
            console.info("nslookup", ", ".join(a_records))
            console.info("dig +short", ", ".join(a_records))
        elif a_records is not None:
            console.warning("Resolve (A)", "No A record found.")
        else:
            console.warning("Resolve (A)", "DNS lookup failed.")

        aaaa = self._doh("AAAA")
        if aaaa:
            console.info("dig AAAA", ", ".join(aaaa))

        mx = self._doh("MX")
        if mx:
            console.info("dig MX", ", ".join(sorted(mx)))

        ns = self._doh("NS")
        if ns:
            console.info("dig NS", ", ".join(sorted(ns)))

        txt = self._doh("TXT")
        if txt:
            cleaned = [t.strip('"') for t in txt]
            console.info("dig TXT", f"{len(cleaned)} record(s)")
            for entry in cleaned[:MAX_TXT_SHOWN]:
                console.sub_item("TXT", entry[:200])
            if len(cleaned) > MAX_TXT_SHOWN:
                console.sub_item("...", f"and {len(cleaned) - MAX_TXT_SHOWN} more")

        soa = self._doh("SOA")
        if soa:
            console.info("dig SOA", soa[0])

        caa = self._doh("CAA")
        if caa:
            console.info("dig CAA", ", ".join(caa))
        elif caa is not None:
            console.info("dig CAA", "No CAA record (no issuer restriction).")

    def _crtsh(self):
        """Certificate-transparency subdomain enumeration via crt.sh."""
        try:
            res = requests.get(
                "https://crt.sh/",
                params={"q": f"%.{self.domain}", "output": "json"},
                headers={"User-Agent": USER_AGENT},
                timeout=25,
            )
            entries = res.json()
        except Exception:
            return None

        subdomains = set()
        for entry in entries or []:
            for name in (entry.get("name_value") or "").split("\n"):
                name = name.strip().lstrip("*.").lower()
                if name and name != self.domain.lower():
                    subdomains.add(name)
        return subdomains

    def _crtname(self):
        """Second, independent certificate-transparency subdomain source
        (crt.name) - merged with crt.sh's results rather than shown as its
        own section, since both are just subdomain lists for the same
        domain and crt.sh alone can be rate-limited or incomplete."""
        try:
            res = requests.get(
                "https://crt.name/v1/search",
                params={"apex": self.domain},
                headers={"User-Agent": USER_AGENT},
                timeout=15,
            )
            lines = res.text.splitlines()
        except Exception:
            return None

        subdomains = set()
        for line in lines:
            name = line.strip().lstrip("*.").lower()
            if name and name != self.domain.lower():
                subdomains.add(name)
        return subdomains

    def _subdomains(self):
        crtsh_subs = self._crtsh()
        crtname_subs = self._crtname()

        if crtsh_subs is None and crtname_subs is None:
            console.warning("Subdomains", "Certificate-transparency lookup failed (crt.sh and crt.name).")
            return

        subdomains = (crtsh_subs or set()) | (crtname_subs or set())
        if not subdomains:
            console.warning("Subdomains", "No subdomains found in certificate transparency logs.")
            return

        sorted_subs = sorted(subdomains)
        console.success("Subdomains", f"{len(sorted_subs)} unique subdomain(s) found")
        for sub in sorted_subs[:MAX_SUBDOMAINS_SHOWN]:
            console.sub_item("Subdomain", sub)
        if len(sorted_subs) > MAX_SUBDOMAINS_SHOWN:
            console.sub_item("...", f"and {len(sorted_subs) - MAX_SUBDOMAINS_SHOWN} more")
