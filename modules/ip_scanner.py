import os

import requests
from dotenv import load_dotenv

from core import rdap
from core.display import console

load_dotenv()

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"


class IPScanner:
    """IP address OSINT: WHOIS (via RDAP), geoIP, VirusTotal reputation and
    (optionally) historical WHOIS."""

    def __init__(self, ip):
        self.ip = ip.strip()

    def scan(self):
        console.module_header("IP ADDRESS")
        self._whois()
        self._geoip()
        self._virustotal()
        self._abuseipdb()
        self._whois_history()
        return True

    def _whois(self):
        data, err = rdap.lookup("ip", self.ip)
        if not data:
            console.warning("WHOIS", err or "No data")
            return

        console.success("Network", data.get("name") or data.get("handle") or "Unknown")
        if data.get("startAddress") and data.get("endAddress"):
            console.info("Range", f"{data['startAddress']} - {data['endAddress']}")
        if data.get("type"):
            console.info("Allocation Type", data["type"])
        if data.get("country"):
            console.info("Country", data["country"])

        org = rdap.entity_name(data, "registrant") or rdap.entity_name(data, "administrative")
        if org:
            console.info("Organization", org)

        last_changed = rdap.event_date(data, "last changed") or rdap.event_date(data, "registration")
        if last_changed:
            console.info("Last Changed", last_changed)

        if data.get("port43"):
            console.info("WHOIS Server", data["port43"])

    def _geoip(self):
        try:
            res = requests.get(f"https://ipapi.co/{self.ip}/json/", headers={"User-Agent": USER_AGENT}, timeout=10)
            geo = res.json()
        except Exception as e:
            console.warning("GeoIP", f"lookup failed ({str(e)[:60]})")
            return

        if geo.get("error"):
            console.warning("GeoIP", geo.get("reason", "lookup failed"))
            return

        location = ", ".join(filter(None, [geo.get("city"), geo.get("region"), geo.get("country_name")]))
        if location:
            console.success("Location", location)
        if geo.get("org"):
            console.info("ISP / Org", geo["org"])
        if geo.get("asn"):
            console.info("ASN", geo["asn"])
        if geo.get("timezone"):
            console.info("Timezone", geo["timezone"])
        if geo.get("latitude") is not None and geo.get("longitude") is not None:
            console.info("Coordinates", f"{geo['latitude']}, {geo['longitude']}")

    def _virustotal(self):
        api_key = os.getenv("VIRUSTOTAL_API_KEY")
        if not api_key:
            console.warning("VirusTotal", "Skipped - set VIRUSTOTAL_API_KEY in .env to enable.")
            return

        try:
            res = requests.get(
                f"https://www.virustotal.com/api/v3/ip_addresses/{self.ip}",
                headers={"x-apikey": api_key},
                timeout=15,
            )
            if res.status_code != 200:
                console.warning("VirusTotal", f"HTTP {res.status_code}")
                return
            attrs = (res.json().get("data") or {}).get("attributes") or {}
        except Exception as e:
            console.warning("VirusTotal", f"lookup failed ({str(e)[:60]})")
            return

        stats = attrs.get("last_analysis_stats") or {}
        total = sum(v for v in stats.values() if isinstance(v, int))
        malicious = stats.get("malicious", 0)
        suspicious = stats.get("suspicious", 0)
        if malicious or suspicious:
            console.error("VirusTotal", f"{malicious} malicious / {suspicious} suspicious (of {total} engines)")
        else:
            console.success("VirusTotal", f"Clean ({stats.get('harmless', 0)} harmless of {total} engines)")

        if attrs.get("reputation") is not None:
            console.info("VT Reputation", attrs["reputation"])
        if attrs.get("as_owner"):
            console.info("AS Owner", attrs["as_owner"])

    def _abuseipdb(self):
        """Community-reported abuse history via AbuseIPDB - get a free key
        at abuseipdb.com/account/api. Skips gracefully when not configured,
        same as the other optional integrations above."""
        api_key = os.getenv("ABUSEIPDB_API_KEY")
        if not api_key:
            console.warning("AbuseIPDB", "Skipped - set ABUSEIPDB_API_KEY in .env to enable.")
            return

        try:
            res = requests.get(
                "https://api.abuseipdb.com/api/v2/check",
                params={"ipAddress": self.ip, "maxAgeInDays": 90, "verbose": "true"},
                headers={"Key": api_key, "Accept": "application/json"},
                timeout=15,
            )
            if res.status_code != 200:
                console.warning("AbuseIPDB", f"HTTP {res.status_code}")
                return
            data = (res.json() or {}).get("data") or {}
        except Exception as e:
            console.warning("AbuseIPDB", f"lookup failed ({str(e)[:60]})")
            return

        score = data.get("abuseConfidenceScore", 0)
        total_reports = data.get("totalReports", 0)
        if score or total_reports:
            console.error("AbuseIPDB", f"{score}% confidence of abuse ({total_reports} report(s))")
        else:
            console.success("AbuseIPDB", "No abuse reports")

        if data.get("usageType"):
            console.info("Usage Type", data["usageType"])
        if data.get("isp"):
            console.info("ISP", data["isp"])
        if data.get("domain"):
            console.info("Domain", data["domain"])
        hostnames = data.get("hostnames") or []
        if hostnames:
            console.info("Hostnames", ", ".join(hostnames[:5]))
        if data.get("countryCode"):
            console.info("Country Code", data["countryCode"])
        if data.get("isTor"):
            console.warning("Tor Exit Node", "Yes")
        if data.get("numDistinctUsers"):
            console.info("Distinct Reporters", data["numDistinctUsers"])
        if data.get("lastReportedAt"):
            console.info("Last Reported", data["lastReportedAt"])

    def _whois_history(self):
        """Optional - historical WHOIS/allocation records aren't exposed by
        any free API, so this requires the user's own WhoisXML API key.
        Skips gracefully when not configured, same as the other optional
        integrations in this project (see modules/phone.py's Telegram
        check)."""
        api_key = os.getenv("WHOISXML_API_KEY")
        if not api_key:
            console.warning("WHOIS History", "Skipped - set WHOISXML_API_KEY in .env to enable.")
            return

        try:
            res = requests.get(
                "https://www.whoisxmlapi.com/whoisserver/WhoisHistoryService",
                params={"apiKey": api_key, "domainName": self.ip, "outputFormat": "json"},
                timeout=20,
            )
            data = res.json()
        except Exception as e:
            console.warning("WHOIS History", f"lookup failed ({str(e)[:60]})")
            return

        records = (data.get("recordsCount") if isinstance(data, dict) else None)
        if records is None:
            console.warning("WHOIS History", data.get("messages") or "No data returned.")
            return
        console.success("WHOIS History", f"{records} historical record(s)")
