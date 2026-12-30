import re
import json
import requests

from core.display import console

class SnapchatScanner:
    """Checks Snapchat profile existence and extracts basic OSINT data."""
    def __init__(self, username):
        self.username = username
        self.url = f"https://www.snapchat.com/@{self.username}"
        self.headers = {
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36'
        }

    def scan(self):
        try:
            res = requests.get(self.url, headers=self.headers, timeout=10)
            # Snapchat's current (Next.js) profile page renders the same app
            # shell - including a generic og:title - whether the profile
            # exists or not, so Next's own error digest is the only reliable
            # not-found signal.
            if res.status_code != 200 or '"NEXT_HTTP_ERROR_FALLBACK;404"' in res.text:
                return False

            profile = None
            for blob in re.findall(r'<script type="application/ld\+json">(.*?)</script>', res.text, re.DOTALL):
                try:
                    data = json.loads(blob)
                except Exception:
                    continue
                if data.get("@type") == "ProfilePage":
                    profile = data
                    break

            if not profile:
                return False

            main_entity = profile.get("mainEntity", {})
            display_name = main_entity.get("name", "None")
            handle = main_entity.get("alternateName", self.username)

            console.module_header("SNAPCHAT")
            console.success("Snapchat Profile", handle)
            console.info("Display Name", display_name)

            # The bitmoji/profile picture's class name is CSS-module-hashed
            # (e.g. "...-module__g54tiW__cardBitmoji") - match on the stable
            # "cardBitmoji" part rather than the hash, which can change
            # between deploys. Attribute order (class vs src) isn't fixed.
            avatar_match = re.search(r'<img[^>]*class="[^"]*cardBitmoji[^"]*"[^>]*src="([^"]+)"', res.text) or \
                re.search(r'<img[^>]*src="([^"]+)"[^>]*class="[^"]*cardBitmoji[^"]*"', res.text)
            if avatar_match:
                console.info("Avatar", avatar_match.group(1))

            variant_match = re.search(r'"kind":"user-profile","variant":"(\w+)"', res.text)
            if variant_match:
                console.info("Account Type", variant_match.group(1).capitalize())

            return True

        except Exception as e:
            console.error("Snapchat Scraper", str(e))
            return False
