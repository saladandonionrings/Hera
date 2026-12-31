import html
import json
import os
import re
import requests
from core.display import console
from core.scrape import extract_profile_meta, print_profile_meta
from dotenv import load_dotenv
from urllib.parse import quote
import uuid

load_dotenv()
KEYAPI_KEY = os.getenv("KEYAPI_KEY")


class BlackbirdScanner:
    def __init__(self, username):
        self.username = username
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
            "Accept-Language": "en-US,en;q=0.9",
        }

    def check_pinterest_keyapi(self):
        """Pinterest existence via keyapi.ai's search endpoint - which is a
        fuzzy search, not an exact-username lookup, so it happily returns
        similar-looking accounts (e.g. a lookalike username with a capital
        "I" swapped for a lowercase "l") for a query that doesn't actually
        exist. Only a case-insensitive exact match on the returned
        username counts as a hit; the old pinterest_custom_check below
        (still used as a fallback when no KEYAPI_KEY is configured) is kept
        for when no key is set."""
        try:
            res = requests.get(
                "https://api.keyapi.ai/v1/pinterest/search",
                params={"username": self.username},
                headers={"Authorization": f"Bearer {KEYAPI_KEY}"},
                timeout=10,
            )
            if res.status_code != 200:
                return False, {}
            users = ((res.json().get("data") or {}).get("users")) or []
            target = self.username.strip().lower()
            user = next((u for u in users if (u.get("username") or "").strip().lower() == target), None)
            if not user:
                return False, {}
        except Exception:
            return False, {}

        meta = {}
        avatar = (user.get("image_xlarge_url") or user.get("image_large_url")
                  or user.get("image_medium_url") or user.get("image_small_url"))
        if avatar:
            meta["avatar"] = avatar
        if user.get("full_name"):
            meta["name"] = user["full_name"]

        stats = []
        if user.get("follower_count") is not None:
            stats.append(f"{user['follower_count']} followers")
        if user.get("pin_count") is not None:
            stats.append(f"{user['pin_count']} pins")
        if user.get("board_count") is not None:
            stats.append(f"{user['board_count']} boards")
        if stats:
            meta["stats"] = " / ".join(stats)

        return True, meta

    def check_twitter_twexapi(self):
        """X/Twitter existence via twexapi.io's free twitter-viewer endpoint
        - no API key required, and returns richer profile data (bio,
        location, join date, follower/following/post counts) than
        keyapi.ai's screenname endpoint, so it's tried first; keyapi.ai and
        the nitter mirrors remain as fallbacks if twexapi.io itself is
        unreachable or rate-limited."""
        try:
            res = requests.get(
                "https://twexapi.io/api/tools/twitter-viewer",
                params={"username": self.username},
                headers={
                    "accept": "*/*",
                    "referer": "https://twexapi.io/twitter-viewer",
                    "user-agent": self.headers["User-Agent"],
                },
                timeout=10,
            )
            if res.status_code != 200:
                return False, {}
            profile = (res.json().get("profile") or {})
            if not profile.get("username"):
                return False, {}
        except Exception:
            return False, {}

        meta = {}
        if profile.get("avatarUrl"):
            meta["avatar"] = profile["avatarUrl"]
        if profile.get("name"):
            meta["name"] = profile["name"]
        if profile.get("description"):
            meta["bio"] = profile["description"]
        if profile.get("location"):
            meta["location"] = profile["location"]
        if profile.get("createdAt"):
            meta["joined"] = profile["createdAt"]

        stats = []
        if profile.get("followers") is not None:
            stats.append(f"{profile['followers']} followers")
        if profile.get("following") is not None:
            stats.append(f"{profile['following']} following")
        if profile.get("posts") is not None:
            stats.append(f"{profile['posts']} posts")
        if stats:
            meta["stats"] = " / ".join(stats)

        return True, meta

    def check_twitter_keyapi(self):
        """X/Twitter existence via keyapi.ai's screenname endpoint, which
        returns the live profile record (avatar, name, bio, follower/
        following/tweet counts) straight from X's internal API - the old
        nitter_check below (still used as a fallback when no KEYAPI_KEY is
        configured) instead scrapes third-party nitter mirrors, which
        rate-limit or go down unpredictably."""
        try:
            res = requests.get(
                "https://api.keyapi.ai/v1/twitter/screenname",
                params={"screenname": self.username},
                headers={"Authorization": f"Bearer {KEYAPI_KEY}"},
                timeout=10,
            )
            if res.status_code != 200:
                return False, {}
            data = res.json().get("data") or {}
            if not data.get("profile") and not data.get("id"):
                return False, {}
        except Exception:
            return False, {}

        meta = {}
        if data.get("avatar"):
            meta["avatar"] = data["avatar"]
        if data.get("name"):
            meta["name"] = data["name"]
        if data.get("desc"):
            meta["bio"] = data["desc"]
        if data.get("location"):
            meta["location"] = data["location"]

        stats = []
        if data.get("sub_count") is not None:
            stats.append(f"{data['sub_count']} followers")
        if data.get("friends") is not None:
            stats.append(f"{data['friends']} following")
        if data.get("statuses_count") is not None:
            stats.append(f"{data['statuses_count']} tweets")
        if stats:
            meta["stats"] = " / ".join(stats)

        return True, meta

    def check_polarsteps(self):
        """Polarsteps existence via its own internal API
        (api.polarsteps.com), which returns clean profile fields directly
        instead of the fragile CSS-module-hashed class name scraping the
        HTML page required. The browser's own CORS preflight (an OPTIONS
        request) doesn't need replicating here - that's purely a browser
        mechanism, not something a server-side request has to satisfy."""
        try:
            res = requests.get(
                f"https://api.polarsteps.com/users/byusername/{quote(self.username)}",
                headers={
                    "accept": "*/*",
                    "polarsteps-api-version": "73",
                    "origin": "https://www.polarsteps.com",
                    "referer": "https://www.polarsteps.com/",
                    "user-agent": self.headers["User-Agent"],
                },
                timeout=10,
            )
            if res.status_code != 200:
                return False, {}
            data = res.json()
            if not data.get("id"):
                return False, {}
        except Exception:
            return False, {}

        meta = {}
        avatar_obj = data.get("avatar") or {}
        avatar = avatar_obj.get("thumbnail_path") or avatar_obj.get("path")
        if avatar:
            meta["avatar"] = avatar

        full_name = " ".join(p for p in [data.get("first_name"), data.get("last_name")] if p)
        if full_name:
            meta["name"] = full_name
        elif data.get("username"):
            meta["name"] = data["username"]

        if data.get("description"):
            meta["bio"] = data["description"]

        stats = []
        if data.get("trip_count") is not None:
            stats.append(f"{data['trip_count']} trips")
        if data.get("follower_count") is not None:
            stats.append(f"{data['follower_count']} followers")
        if stats:
            meta["stats"] = " / ".join(stats)

        return True, meta

    def check_bandlab(self):
        """BandLab existence via its own public API
        (bandlab.com/api/v1.3/users/{username}), which returns clean
        profile fields directly instead of the fragile default-og:image
        heuristic this replaces - that heuristic broke outright whenever
        BandLab changed its default image, and told us nothing about the
        profile besides whether it existed."""
        try:
            res = requests.get(
                f"https://www.bandlab.com/api/v1.3/users/{quote(self.username)}",
                headers={
                    "accept": "application/json",
                    "user-agent": self.headers["User-Agent"],
                },
                timeout=10,
            )
            if res.status_code != 200:
                return False, {}
            data = res.json()
            if not data.get("id") or not data.get("username"):
                return False, {}
        except Exception:
            return False, {}

        meta = {}
        picture = data.get("picture") or {}
        if picture.get("url") and not picture.get("isDefault"):
            meta["avatar"] = picture["url"]

        if data.get("name"):
            meta["name"] = data["name"]

        if data.get("about"):
            meta["bio"] = data["about"]

        if data.get("place"):
            meta["location"] = data["place"]

        if data.get("createdOn"):
            meta["joined"] = data["createdOn"]

        counters = data.get("counters") or {}
        stats = []
        if counters.get("followers") is not None:
            stats.append(f"{counters['followers']} followers")
        if counters.get("following") is not None:
            stats.append(f"{counters['following']} following")
        if counters.get("plays") is not None:
            stats.append(f"{counters['plays']} plays")
        if stats:
            meta["stats"] = " / ".join(stats)

        return True, meta

    def check_beatstars(self):
        """BeatStars existence + profile info via its own
        main.v2.beatstars.com/musician API - a missing permalink comes back
        as a JSON error body (code 404, "Musician not found!") rather than
        an HTTP 404, so the response has to be parsed either way; once
        we're parsing JSON anyway, pull every field it hands back instead
        of just existence."""
        try:
            res = requests.get(
                "https://main.v2.beatstars.com/musician",
                params={
                    "permalink": self.username,
                    "fields": "profile,user_contents,stats,bulk_deals,social_networks",
                },
                headers={
                    "accept": "application/json, text/plain, */*",
                    "user-agent": self.headers["User-Agent"],
                    "app": "WEB_MARKETPLACE",
                },
                timeout=10,
            )
            data = res.json()
            if not data.get("status"):
                return False, {}
            payload = (data.get("response") or {}).get("data") or {}
        except Exception:
            return False, {}

        profile = payload.get("profile") or {}
        meta = {}

        # avatar is an object with several resized variants, not a bare
        # URL - "original" is the highest resolution one available.
        avatar = profile.get("avatar") or {}
        avatar_url = avatar.get("original") or avatar.get("default") or avatar.get("thumb")
        if avatar_url:
            meta["avatar"] = avatar_url

        full_name = " ".join(filter(None, [profile.get("first_name"), profile.get("last_name")])).strip()
        meta["name"] = full_name or profile.get("display_name") or self.username

        bio = (profile.get("biography") or "").strip()
        # Linked outside accounts (Instagram, YouTube, etc.) are some of
        # the most useful OSINT data this API returns - there's no
        # dedicated meta field for them, so fold them into the bio text.
        social_links = payload.get("social_networks") or []
        if social_links:
            links_text = ", ".join(f"{s.get('text', '?')}: {s.get('uri', '')}" for s in social_links if s.get("uri"))
            if links_text:
                bio = f"{bio} | Social: {links_text}" if bio else f"Social: {links_text}"
        if bio:
            meta["bio"] = bio

        if profile.get("location"):
            meta["location"] = profile["location"]

        stats_parts = []
        stats = payload.get("stats") or {}
        for label in ("followers", "following", "plays"):
            if stats.get(label) is not None:
                stats_parts.append(f"{stats[label]} {label}")

        contents = payload.get("user_contents") or {}
        for label in ("tracks", "albums", "soundkits", "services", "videos", "photos", "playlists"):
            if contents.get(label):
                stats_parts.append(f"{contents[label]} {label}")

        if profile.get("user_type"):
            stats_parts.append(profile["user_type"])
        if profile.get("subscription_type") and profile["subscription_type"] != "NONE":
            stats_parts.append(f"{profile['subscription_type']} subscriber")
        stats_parts.append("Verified" if profile.get("verified") else "Not verified")

        if stats_parts:
            meta["stats"] = " / ".join(stats_parts)

        return True, meta

    def check_paypalme(self):
        """PayPal.me existence + profile info straight from the page's own
        <script id="client-data"> JSON blob - it server-renders the
        recipient's name, photo and account type into
        recipientSlugDetails.slugDetails for any slug it recognizes, so
        that's read directly instead of scraping the rendered page."""
        try:
            res = requests.get(
                f"https://www.paypal.com/paypalme/{self.username}",
                headers={"User-Agent": self.headers["User-Agent"]},
                timeout=10,
            )
            if res.status_code != 200:
                return False, {}
            match = re.search(r'<script type="application/json" id="client-data">(.*?)</script>', res.text, re.DOTALL)
            if not match:
                return False, {}
            data = json.loads(match.group(1))
            slug_details = ((data.get("recipientSlugDetails") or {}).get("slugDetails")) or {}
            # paypalmeSlugName alone isn't a safe found/not-found signal -
            # it looks like PayPal echoes the queried slug back even for a
            # slug with no real account behind it, which was producing
            # false positives with no actual profile data. payerId is an
            # internal account identifier that a nonexistent slug has no
            # reason to carry, so require both.
            if not slug_details.get("paypalmeSlugName") or not slug_details.get("payerId"):
                return False, {}
        except Exception:
            return False, {}

        user_info = slug_details.get("userInfo") or {}
        meta = {}

        avatar = user_info.get("profilePhotoUrl")
        if avatar:
            meta["avatar"] = avatar

        full_name = " ".join(filter(None, [user_info.get("givenName"), user_info.get("familyName")])).strip()
        name = user_info.get("displayName") or full_name
        if name:
            meta["name"] = name

        personalization = slug_details.get("personalizationSettings") or {}
        if personalization.get("description"):
            meta["bio"] = personalization["description"]

        stats_parts = []
        stats_parts.append("Business" if slug_details.get("intent") == "PURCHASE" else "Personal")
        stats_parts.append("Active" if slug_details.get("isProfileStatusActive") else "Inactive")
        if user_info.get("primaryCurrencyCode"):
            stats_parts.append(user_info["primaryCurrencyCode"])
        meta["stats"] = " / ".join(stats_parts)

        return True, meta

    def check_lastfm(self):
        """Last.fm profile existence + stats, scraped from the page's own
        markup - unlike BeatStars/Dailymotion/PayPal.me there's no JSON API
        here, just server-rendered HTML. No confirmed not-found capture yet,
        so a plain non-200 status is used as the signal for now."""
        try:
            res = requests.get(
                f"https://www.last.fm/user/{self.username}",
                headers={"User-Agent": self.headers["User-Agent"]},
                timeout=10,
            )
            if res.status_code != 200:
                return False, {}
            name_match = re.search(r'<h1 class="header-title">\s*<a\s+href="/user/[^"]+".*?>([^<]+)</a>', res.text, re.DOTALL)
            if not name_match:
                return False, {}
        except Exception:
            return False, {}

        meta = {}

        avatar_match = re.search(r'<img\s+src="([^"]+)"\s+alt="Avatar for', res.text)
        if avatar_match:
            meta["avatar"] = avatar_match.group(1)

        display_match = re.search(r'header-title-display-name">([^<]+?)\s*</span>', res.text)
        meta["name"] = display_match.group(1).strip() if display_match else name_match.group(1).strip()

        joined_match = re.search(r'scrobbling since ([^<]+?)\s*</span>', res.text)
        if joined_match:
            meta["joined"] = joined_match.group(1).strip()

        stats = re.findall(r'header-metadata-title">\s*([A-Za-z ]+?)\s*</h4>.*?<p[^>]*>\s*([\d,]+)</p>', res.text, re.DOTALL)
        track_match = re.search(r'class="featured-item-name"[^>]*>([^<]+)</a>', res.text, re.DOTALL)
        artist_match = re.search(r'class="featured-item-artist"[^>]*>([^<]+)</a>', res.text, re.DOTALL)

        stats_parts = [f"{label.strip()}: {count}" for label, count in stats]
        if track_match:
            top_track = track_match.group(1).strip()
            if artist_match:
                top_track += f" ({artist_match.group(1).strip()})"
            stats_parts.append(f"Top track: {top_track}")
        if stats_parts:
            meta["stats"] = " / ".join(stats_parts)

        return True, meta

    def check_dailymotion(self):
        """Dailymotion existence via its own api.dailymotion.com/user/ API -
        the profile page itself is a client-rendered SPA shell, so a
        missing account still comes back 200 with "not_found"/"Not found"
        text that isn't reliably distinguishable from a real profile's own
        content."""
        try:
            res = requests.get(
                f"https://api.dailymotion.com/user/{quote(self.username)}",
                params={"fields": "id,screenname,url"},
                headers={"accept": "application/json", "user-agent": self.headers["User-Agent"]},
                timeout=10,
            )
            if res.status_code != 200:
                return False, {}
            data = res.json()
            if not data.get("id"):
                return False, {}
        except Exception:
            return False, {}

        meta = {}
        if data.get("screenname"):
            meta["name"] = data["screenname"]
        # Stashed under a key print_profile_meta doesn't render - popped
        # off by the caller to use as the displayed profile link instead
        # of the /user/<queried-username> URL, since the API's own "url"
        # reflects the account's real (possibly differently-cased) handle.
        if data.get("url"):
            meta["profile_url"] = data["url"]
        return True, meta

    def check_letterboxd(self):
        """Letterboxd existence via its own RSS feed, not the profile page -
        the page itself sits behind Cloudflare and can get blocked (403/
        challenge) without a real browser session, but the RSS feed isn't,
        and its channel <title> is "Letterboxd - <display name>" only when
        the account exists (confirmed against a real account; a feed
        request for a nonexistent one isn't, so a non-200/unmatched title
        there is treated as not-found on a best-effort basis). The HTML
        page is still fetched afterward, best-effort, for the richer
        avatar/bio/stats fields the feed doesn't carry - if Cloudflare
        blocks it, the account is still reported found via the feed, just
        without those extras."""
        try:
            rss_res = requests.get(
                f"https://letterboxd.com/{self.username}/rss/",
                headers=self.headers,
                timeout=10,
            )
        except Exception as e:
            console.warning("Letterboxd", f"lookup failed ({str(e)[:60]})")
            return False, {}

        if rss_res.status_code == 404:
            return False, {}
        if rss_res.status_code != 200:
            # The RSS feed isn't behind Cloudflare the way the profile page
            # is, so a 404 here is a genuine not-found - anything else is
            # unexpected and worth surfacing.
            console.warning("Letterboxd", f"request blocked or failed (HTTP {rss_res.status_code})")
            return False, {}

        title_match = re.search(r"<title>Letterboxd - (.*?)</title>", rss_res.text)
        if not title_match:
            return False, {}

        meta = {"name": html.unescape(title_match.group(1)).strip()}

        # Each item's own <title> is already "Film Title, Year - ★★★★" (the
        # rating stars Letterboxd itself renders), so the 3 most recently
        # logged entries are surfaced as-is rather than re-assembled from
        # the separate filmTitle/filmYear/memberRating fields.
        recent = re.findall(r"<item>\s*<title>(.*?)</title>", rss_res.text)[:3]
        stats = [html.unescape(t).strip() for t in recent]

        try:
            res = requests.get(
                f"https://letterboxd.com/{self.username}/",
                headers=self.headers,
                timeout=10,
            )
            if res.status_code == 200 and 'class="profile-header' in res.text:
                avatar_match = re.search(r'<meta property="og:image" content="([^"]+)"', res.text)
                if avatar_match:
                    meta["avatar"] = avatar_match.group(1)

                bio_match = re.search(r'js-bio-content"[^>]*>\s*<p>(.*?)</p>', res.text)
                if bio_match:
                    bio = html.unescape(bio_match.group(1)).strip()
                    if bio:
                        meta["bio"] = bio

                for value_match in re.finditer(r'<span class="value">([\d,]+)</span><span class="definition title-all-caps[^"]*">([^<]+)</span>', res.text):
                    stats.append(f"{value_match.group(1)} {value_match.group(2).strip()}")
        except Exception:
            pass

        if stats:
            meta["stats"] = " / ".join(stats)

        return True, meta

    def check_kick(self):
        """Kick existence + profile info from its own channels API - the
        response is JSON, not an HTML page, so the generic og-tag scraper
        would come back empty. Only the fields actually useful for OSINT
        (bio, avatar, linked socials, followers, ban/live status) are
        surfaced - the API also returns internal IDs, playback tokens and
        chatroom config that aren't worth showing."""
        try:
            res = requests.get(
                f"https://kick.com/api/v1/channels/{self.username}",
                headers=self.headers,
                timeout=10,
            )
            if res.status_code != 200:
                return False, {}
            data = res.json()
            if not data.get("id"):
                return False, {}
        except Exception:
            return False, {}

        user = data.get("user") or {}
        meta = {}

        if user.get("profile_pic"):
            meta["avatar"] = user["profile_pic"]

        meta["name"] = user.get("username") or self.username

        bio_parts = []
        if user.get("bio"):
            bio_parts.append(user["bio"])
        socials = [f"{k.capitalize()}: {user[k]}" for k in
                   ("instagram", "twitter", "youtube", "discord", "tiktok", "facebook") if user.get(k)]
        if socials:
            bio_parts.append(" | ".join(socials))
        if bio_parts:
            meta["bio"] = " — ".join(bio_parts)

        stats_parts = [f"{data.get('followersCount', 0)} followers"]
        if data.get("is_affiliate"):
            stats_parts.append("Affiliate")
        if data.get("verified"):
            stats_parts.append("Verified")
        if data.get("is_banned"):
            stats_parts.append("BANNED")
        stats_parts.append("LIVE now" if data.get("livestream") else "Offline")
        meta["stats"] = " / ".join(stats_parts)

        return True, meta

    def check_gravatar(self):
        """Gravatar existence + photo via its own legacy JSON profile
        endpoint - a plain "profileUrl" substring check (the old
        behaviour) never surfaced the photo, which is the whole point of
        a Gravatar hit."""
        try:
            res = requests.get(
                f"https://en.gravatar.com/{self.username}.json",
                headers=self.headers,
                timeout=10,
            )
            if res.status_code != 200:
                return False, {}
            entries = (res.json() or {}).get("entry") or []
            if not entries:
                return False, {}
        except Exception:
            return False, {}

        data = entries[0]
        meta = {}

        photos = data.get("photos") or []
        avatar = (photos[0].get("value") if photos else None) or data.get("thumbnailUrl")
        if avatar:
            meta["avatar"] = avatar

        meta["name"] = data.get("displayName") or data.get("preferredUsername") or self.username

        return True, meta

    def check_nexon(self):
        """Vérification via l'API interne de Nexon (Email ou Username)"""
        url = "https://www.nexon.com/api/regional-auth/v1.0/no-auth/login/validate"
        headers = {
            "User-Agent": self.headers["User-Agent"],
            "Content-Type": "application/json",
            "X-Arena-Fe-Version": "account-v1.132.0-eaa30e2b",
            "Origin": "https://www.nexon.com",
            "Referer": "https://www.nexon.com/account/en/login"
        }
        payload = {
            "id": self.username,
            "deviceId": str(uuid.uuid4())
        }
        try:
            res = requests.post(url, json=payload, headers=headers, timeout=10)
            if res.status_code == 200 and not res.content:
                console.success("🎮 Nexon", f"Account found")
                return True
        except:
            pass
        return False

    def scan(self):
        console.module_header("SOCIAL MEDIAS PRESENCE")
        
        found_any = self.check_nexon()
        targets = [
            # --- socials ---
            # Instagram is not checked here - InstagramScanner (deep analysis
            # module, called separately) is the sole source for it, hitting
            # instagram.com's own API instead of a third-party proxy.
            ("X (Twitter)", f"https://x.com/{self.username}", "x_check", None),
            ("Snapchat", f"https://www.snapchat.com/@{self.username}", "snapchat_check", None),
            # TikTok is not checked here either - TikTokScanner (deep
            # analysis module) is the sole source for it.
            ("Telegram", f"https://t.me/{self.username}", "text_present", "tgme_page_extra"),
            ("Mastodon", f"https://mastodon.social/@{self.username}", "status", 200),
            ("Gab", f"https://gab.com/{self.username}", "text_present", 'property="og:type" content="profile"'),
            # Reddit is not checked here either - RedditScanner (deep
            # analysis module, pulls post/comment history from
            # deletedby.com) is the sole source for it.

            # --- cyber/dev ---
            ("GitHub", f"https://api.github.com/users/{self.username}", "github_api_check", None),
            ("Keybase", f"https://keybase.io/{self.username}", "status", 200),
            # A missing Replit account still returns 200 but with the site's
            # generic default og:image instead of a real avatar - that image
            # URL showing up in the page is the reliable "doesn't exist"
            # signal, not the status code.
            ("Replit", f"https://replit.com/@{self.username}", "text_not_present", "https://replit.com/public/images/opengraph_rebrand.jpg"),
            ("Bugcrowd", f"https://bugcrowd.com/{self.username}", "bugcrowd_check", None),

            # --- gaming, esport ---
            ("Twitch", f"https://www.twitch.tv/{self.username}", "twitch_check", None),
            # Via Kick's own channels API (JSON, not a scraped page) -
            # pulls bio/avatar/socials/followers/live status straight out
            # of the response instead of a bare existence check.
            ("Kick", f"https://kick.com/api/v1/channels/{self.username}", "kick_check", None),
            ("Discord", f"https://discord.com/invite/{self.username}", "discord_size_check", 22000),
            # Steam, Roblox and Lichess are not checked here - SteamScanner,
            # RobloxScanner and LichessScanner (main.py's username_scanners,
            # each via the site's own API) are the sole source for them, and
            # also surface avatar/name/bio this bare existence check never
            # did; keeping both produced the same site twice in results.
            ("Faceit", f"https://www.faceit.com/en/players/{self.username}", "status", 200),
            ("Chess.com", f"https://www.chess.com/member/{self.username}", "status", 200),

            # --- music, video, cinema ---
            # A username containing a dot (e.g. "thing.do") can get
            # silently resolved by Genius to just "thing" (web frameworks
            # commonly treat a trailing ".xyz" in a path as a format
            # extension) instead of 404ing - a bare status check would
            # then wrongly report the full dotted username as found.
            # Requiring the exact username to appear in the response
            # catches that mismatch.
            ("Genius (User)", f"https://genius.com/{self.username}", "genius_check", None),
            ("Genius (Artist)", f"https://genius.com/artists/{self.username}", "genius_check", None),
            # A missing/private Spotify user still returns 200 with
            # "spotify:user:" present in the page's client-side routing
            # template regardless of the username (false positives) - the
            # page's title falling back to Spotify's generic web-player
            # branding instead of a real display name is the reliable
            # "doesn't exist" signal. Also means real profile info
            # (avatar/name) gets pulled in automatically on a hit, same as
            # every other text_not_present-checked site.
            ("Spotify", f"https://open.spotify.com/user/{self.username}", "text_not_present", "Spotify - Web Player: Music for everyone"),
            # SoundCloud is not checked here either - SoundCloudScanner (deep
            # analysis module) is the sole source for it.
            # Now via check_letterboxd (parses the profile page's own
            # markup) instead of a bare status check, which told us
            # nothing about the profile besides whether it existed.
            ("Letterboxd", f"https://letterboxd.com/{self.username}/", "letterboxd_check", None),
            ("Vimeo", f"https://vimeo.com/{self.username}", "status", 200),

            # --- art/pics ---
            ("Pinterest", f"https://www.pinterest.com/{self.username}/", "pinterest_check", None),
            ("Behance", f"https://www.behance.net/{self.username}", "status", 200),
            ("VSCO", f"https://vsco.co/{self.username}/gallery", "status", 200),
            ("Flickr", f"https://www.flickr.com/people/{self.username}/", "status", 200),
            # The blog's own classic subdomain, not www.tumblr.com/<user> -
            # a missing blog serves Tumblr's own 404 error page here
            # (title "Not found.", data-status-code="404"), while a real
            # blog serves its actual theme/posts with og:title/og:image
            # meta tags extract_profile_meta can pull a name/avatar from.
            ("Tumblr", f"https://{self.username}.tumblr.com", "tumblr_check", None),

            # --- dating, adults ---
            ("Tinder", f"https://tinder.com/@{self.username}", "text_not_present", "The person you're looking for may have changed their ID but there are plenty more people to see on Tinder."),
            ("XVideos", f"https://www.xvideos.com/profiles/{self.username}", "status", 200),

            # --- forums, writings ---
            ("Medium", f"https://medium.com/@{self.username}", "text_not_present", "Out of nothing, something."),
            # Wattpad is not checked here - WattpadScanner (main.py's
            # username_scanners, via Wattpad's own api/v3/users API) is the
            # sole source for it, and also surfaces avatar/name/bio that
            # this bare existence check never did.
            ("Duolingo", f"https://www.duolingo.com/profile/{self.username}", "duolingo_check", None),
            ("Quora", f"https://www.quora.com/profile/{self.username}", "text_not_present", "Page Not Found"),
            ("GoodReads", f"https://www.goodreads.com/{self.username}", "status", 200),

            # --- profiles,links ---
            ("Linktree", f"https://linktr.ee/{self.username}", "status", 200),
            ("NGL", f"https://ngl.link/{self.username}", "ngl_check", None),
            ("BuyMeACoffee", f"https://www.buymeacoffee.com/{self.username}", "text_not_present", "couldn't find that page"),
            ("Patreon", f"https://www.patreon.com/{self.username}", "status", 200),
            # Pulls the photo/display name straight out of the JSON
            # profile instead of just confirming "profileUrl" is present.
            ("Gravatar", f"https://en.gravatar.com/{self.username}.json", "gravatar_check", None),
            # Now via check_polarsteps (Polarsteps' own api.polarsteps.com
            # API) instead of scraping the HTML page - more reliable and
            # returns real profile fields directly.
            ("Polarsteps", f"https://www.polarsteps.com/{self.username}", "polarsteps_check", None),
            ("TripAdvisor", f"https://www.tripadvisor.com/Profile/{self.username}", "status", 200),

            # --- gaming, video ---
            ("PSNProfiles", f"https://psnprofiles.com/{self.username}", "text_not_present", "This player could not be found"),
            ("Fortnite Tracker", f"https://fortnitetracker.com/profile/all/{self.username}", "status", 200),
            # Xbox is not checked here either - the xbox.com/play/user/
            # page returns 200 regardless of whether the gamertag exists
            # (false positives). XboxGamertagScanner (run separately in
            # main.py's username_scanners) hits xboxgamertag.com/search/
            # instead, which actually distinguishes found from not-found.
            ("VLR.gg", f"https://www.vlr.gg/user/{self.username}", "text_not_present", "Page Not Found"),
            ("JeuxVideo.com", f"https://www.jeuxvideo.com/profil/{self.username}", "text_not_present", "Profil introuvable"),
            # Via Dailymotion's own api.dailymotion.com/user/ API instead of
            # scraping the profile page - that page is a client-rendered
            # SPA shell, so a missing account still comes back 200 with
            # "not_found"/"Not found" text indistinguishable from a real
            # profile's own content.
            ("Dailymotion", f"https://www.dailymotion.com/user/{self.username}", "dailymotion_check", None),
            # Now via check_bandlab (BandLab's own bandlab.com/api/v1.3
            # API) instead of the generic default-og:image heuristic.
            ("BandLab", f"https://www.bandlab.com/{self.username}", "bandlab_check", None),

            # --- genealogy ---
            # A missing profile 301-redirects away; a real one renders its
            # own id link (href="/profil/<user>" class="id") in the page's
            # <h1>, which a redirect target won't happen to contain.
            ("Geneanet", f"https://www.geneanet.org/profil/{self.username}", "text_present", f'href="/profil/{self.username}" class="id"'),

            # --- payments ---
            # A real cashtag returns 200, a missing one a plain 404 - no
            # soft-404 to work around here.
            ("Cash App", f"https://cash.app/${self.username}", "status", 200),

            # PayPal.me server-renders the recipient's name/photo into a
            # <script id="client-data"> JSON blob (recipientSlugDetails) -
            # that's read directly instead of scraping the rendered page.
            ("PayPal.me", f"https://www.paypal.com/paypalme/{self.username}", "paypalme_check", None),

            # --- music ---
            # Via BeatStars' own musician API (see check_beatstars) rather
            # than the public profile page - existence is read from the
            # JSON body's own {"status":...} field, not the HTTP status,
            # since a missing permalink's error is {"status":false,
            # "data":{"code":404,...}}.
            ("BeatStars", f"https://www.beatstars.com/{self.username}", "beatstars_check", None),
            # Last.fm's profile page is plain server-rendered markup (no
            # JSON API like BeatStars/Dailymotion) - scraped directly.
            ("Last.fm", f"https://www.last.fm/user/{self.username}", "lastfm_check", None),
        ]

        found_any = False
        github_found = False
        avatars = []
        session = requests.Session()

        for site, url, check_type, check_val in targets:
            try:
                if check_type == "pinterest_check":
                    is_found, meta = self.check_pinterest_keyapi() if KEYAPI_KEY else (False, {})
                    if not is_found:
                        # No API key configured, or the keyapi.ai call
                        # itself failed (quota exhausted, outage, etc.) -
                        # fall back to scraping the profile page directly.
                        # Pinterest renders the same generic 200 page shell
                        # whether or not the account exists, so the HTTP
                        # status/redirect alone was an unreliable
                        # found/not-found signal and produced false
                        # positives for nonexistent usernames. The page's
                        # og:title meta tag is only ever the account's real
                        # display name when it genuinely exists though - a
                        # missing username renders no title at all, or the
                        # bare "Pinterest" brand title - so requiring an
                        # actually-extracted name IS the found/not-found
                        # signal here, not a separate enrichment step.
                        try:
                            res = session.get(url, headers=self.headers, timeout=10, allow_redirects=True)
                            if res.status_code == 200 and "show_error=true" not in res.url:
                                page_meta = extract_profile_meta(res.text)
                                name = (page_meta.get("name") or "").strip()
                                if name and name.lower() != "pinterest":
                                    is_found = True
                                    meta = page_meta
                        except Exception:
                            pass
                    if is_found:
                        console.success(site, url)
                        found_any = True
                        print_profile_meta(meta)
                        if meta.get("avatar"):
                            avatars.append((site, meta["avatar"]))
                    continue

                if check_type == "snapchat_check":
                    is_found = False
                    try:
                        snap_res = session.get(url, headers=self.headers, timeout=10)
                        # Snapchat renders the same generic app shell (og:title
                        # etc. always present) whether the profile exists or
                        # not - the only reliable not-found signal is Next.js's
                        # own error digest, which is absent on a real profile.
                        is_found = (
                            snap_res.status_code == 200
                            and '"NEXT_HTTP_ERROR_FALLBACK;404"' not in snap_res.text
                        )
                    except Exception:
                        pass
                    if is_found:
                        console.success(site, url)
                        found_any = True
                        meta = extract_profile_meta(snap_res.text)
                        print_profile_meta(meta)
                        if meta.get("avatar"):
                            avatars.append((site, meta["avatar"]))
                    continue

                if check_type == "x_check":
                    is_found, meta = self.check_twitter_twexapi()
                    if not is_found and KEYAPI_KEY:
                        is_found, meta = self.check_twitter_keyapi()
                    if not is_found:
                        # Both twexapi.io and keyapi.ai (if configured)
                        # failed - fall back to scraping nitter mirrors
                        # directly, regardless of why the API tiers failed.
                        instances = [f"https://nitter.net/{self.username}", f"https://nitter.cz/{self.username}", f"https://nitter.it/{self.username}"]
                        for instance_url in instances:
                            try:
                                test_res = requests.get(instance_url, headers=self.headers, timeout=5)
                                content_low = test_res.text.lower()
                                not_found_indicators = ["user not found", "not found", "unavailable", "doesn't exist", "this page doesn’t exist", "empty-feed-header"]
                                if test_res.status_code == 200 and not any(x in content_low for x in not_found_indicators):
                                    if self.username.lower() in content_low:
                                        is_found = True
                                        meta = extract_profile_meta(test_res.text)
                                        break
                            except Exception:
                                continue
                    if is_found:
                        console.success(site, url)
                        found_any = True
                        print_profile_meta(meta)
                        if meta.get("avatar"):
                            avatars.append((site, meta["avatar"]))
                    continue

                if check_type == "polarsteps_check":
                    is_found, meta = self.check_polarsteps()
                    if is_found:
                        console.success(site, url)
                        found_any = True
                        print_profile_meta(meta)
                        if meta.get("avatar"):
                            avatars.append((site, meta["avatar"]))
                    continue

                if check_type == "bandlab_check":
                    is_found, meta = self.check_bandlab()
                    if is_found:
                        console.success(site, url)
                        found_any = True
                        print_profile_meta(meta)
                        if meta.get("avatar"):
                            avatars.append((site, meta["avatar"]))
                    continue

                if check_type == "beatstars_check":
                    is_found, meta = self.check_beatstars()
                    if is_found:
                        console.success(site, url)
                        found_any = True
                        print_profile_meta(meta)
                        if meta.get("avatar"):
                            avatars.append((site, meta["avatar"]))
                    continue

                if check_type == "paypalme_check":
                    is_found, meta = self.check_paypalme()
                    if is_found:
                        console.success(site, url)
                        found_any = True
                        print_profile_meta(meta)
                        if meta.get("avatar"):
                            avatars.append((site, meta["avatar"]))
                    continue

                if check_type == "lastfm_check":
                    is_found, meta = self.check_lastfm()
                    if is_found:
                        console.success(site, url)
                        found_any = True
                        print_profile_meta(meta)
                        if meta.get("avatar"):
                            avatars.append((site, meta["avatar"]))
                    continue

                if check_type == "dailymotion_check":
                    is_found, meta = self.check_dailymotion()
                    if is_found:
                        console.success(site, meta.pop("profile_url", url))
                        found_any = True
                        print_profile_meta(meta)
                        if meta.get("avatar"):
                            avatars.append((site, meta["avatar"]))
                    continue

                if check_type == "letterboxd_check":
                    is_found, meta = self.check_letterboxd()
                    if is_found:
                        console.success(site, url)
                        found_any = True
                        print_profile_meta(meta)
                        if meta.get("avatar"):
                            avatars.append((site, meta["avatar"]))
                    continue

                if check_type == "gravatar_check":
                    is_found, meta = self.check_gravatar()
                    if is_found:
                        console.success(site, url)
                        found_any = True
                        print_profile_meta(meta)
                        if meta.get("avatar"):
                            avatars.append((site, meta["avatar"]))
                    continue

                if check_type == "kick_check":
                    is_found, meta = self.check_kick()
                    if is_found:
                        console.success(site, url.split("/api/v1/channels/")[0] + f"/{self.username}")
                        found_any = True
                        print_profile_meta(meta)
                        if meta.get("avatar"):
                            avatars.append((site, meta["avatar"]))
                    continue

                if check_type == "tumblr_check":
                    is_found = False
                    try:
                        tumblr_res = session.get(url, headers=self.headers, timeout=10, allow_redirects=True)
                        text = tumblr_res.text
                        # Tumblr can gate this subdomain behind a Cloudflare
                        # interstitial (JS/captcha challenge) instead of
                        # serving the real page or its own 404 - that page
                        # matches neither found nor not-found marker below,
                        # which silently defaulted to "found" for every
                        # username once it started appearing. Bail out
                        # without reporting anything rather than risk a
                        # false positive.
                        is_challenge = (
                            tumblr_res.status_code in (403, 503)
                            or "Just a moment" in text
                            or "cf-chl" in text
                            or "Attention Required" in text
                        )
                        if is_challenge:
                            console.warning("Tumblr", "blocked by a Cloudflare challenge - skipped")
                        else:
                            # A missing blog serves Tumblr's own classic
                            # error page (confirmed against a real
                            # nonexistent blog) - title "Not found." and a
                            # data-status-code="404" attribute right on
                            # <body>, whether or not the raw HTTP status
                            # itself is 404.
                            is_found = (
                                tumblr_res.status_code != 404
                                and 'data-status-code="404"' not in text
                                and "<title>Not found.</title>" not in text
                            )
                    except Exception:
                        pass
                    if is_found:
                        console.success(site, url)
                        found_any = True
                        meta = extract_profile_meta(tumblr_res.text)
                        print_profile_meta(meta)
                        if meta.get("avatar"):
                            avatars.append((site, meta["avatar"]))
                    continue

                res = session.get(url, headers=self.headers, timeout=10, allow_redirects=True)
                is_found = False

                if check_type == "status":
                    if res.status_code == 200: is_found = True
                elif check_type == "text_not_present":
                    if res.status_code == 200 and check_val not in res.text: is_found = True
                elif check_type == "text_present":
                    if res.status_code == 200 and check_val in res.text: is_found = True
                elif check_type == "discord_size_check":
                    generic_discord = "Discord - Group Chat That’s All Fun & Games"
                    if res.status_code == 200 and len(res.content) > check_val and generic_discord not in res.text: is_found = True
                elif check_type == "bugcrowd_check":
                    if res.status_code == 200:
                        content_low = res.text.lower()
                        error_msg = "requested page was not found"
                        if self.username.lower() in content_low and error_msg not in content_low: is_found = True
                elif check_type == "genius_check":
                    if res.status_code == 200 and self.username.lower() in res.text.lower(): is_found = True
                elif check_type == "github_api_check":
                    if res.status_code == 200 and "login" in res.text:
                        is_found = True
                        github_found = True
                elif check_type == "instagram_header_check":
                    content_type = res.headers.get("Content-Type", "")
                    content_length = int(res.headers.get("Content-Length", 0))
                    if "text/html" in content_type: is_found = True
                    elif res.status_code == 301 and content_length > 0: is_found = True
                elif check_type == "twitch_check":
                    if res.status_code == 200 and f"{self.username}" in res.text: is_found = True
                elif check_type == "youtube_custom_check":
                    if res.status_code == 200 and "404 Not Found" not in res.text and "This page isn't available" not in res.text:
                        is_found = True
                elif check_type == "breach_check":
                    if res.status_code == 200:
                        content_low = res.text.lower()
                        if "is either invalid or doesn't exist" not in content_low:
                            if self.username.lower() in content_low: is_found = True
                elif check_type == "url_not_contains":
                    if res.status_code == 200 and check_val not in res.url: is_found = True
                elif check_type == "pinterest_size_check":
                    if res.status_code == 200 and len(res.content) > check_val:
                        if self.username.lower() in res.text.lower() and "show_error=true" not in res.url: is_found = True
                elif check_type == "duolingo_check":
                    if res.status_code == 200 and "/errors/" not in res.url and "Learn a language for free" not in res.text: is_found = True
                elif check_type == "ngl_check":
                    if res.status_code == 200 and "Could not find user" not in res.text: is_found = True

                if is_found:
                    final_url = url
                    if site == "GitHub": final_url = f"https://github.com/{self.username}/"

                    console.success(site, final_url)
                    found_any = True

                    if check_type == "github_api_check":
                        try:
                            data = res.json()
                            meta = {
                                "avatar": data.get("avatar_url"),
                                "name": data.get("name"),
                                "bio": data.get("bio"),
                            }
                        except Exception:
                            meta = {}
                    elif site == "NGL":
                        # NGL's og:title/og:description are the same generic
                        # "Anonymous messages!" blurb on every profile, so the
                        # linked Instagram handle and message count are pulled
                        # out of the page's inline JS instead.
                        meta = {}
                        ig_username_match = re.search(r'var ig_username = "([^"]*)"', res.text)
                        ig_pfp_match = re.search(r'var ig_pfp_url = "([^"]*)"', res.text)
                        # The page's own <img class="pfp" src="..."> is the
                        # NGL profile picture itself - preferred over the
                        # linked-Instagram pfp JS var above, which isn't
                        # always set.
                        pfp_match = re.search(r'<img[^>]*class="pfp"[^>]*src="([^"]+)"', res.text) or \
                            re.search(r'<img[^>]*src="([^"]+)"[^>]*class="pfp"', res.text)
                        click_match = re.search(r'clickCount">(\d+)<', res.text)
                        if pfp_match and pfp_match.group(1):
                            meta["avatar"] = pfp_match.group(1)
                        elif ig_pfp_match and ig_pfp_match.group(1):
                            meta["avatar"] = ig_pfp_match.group(1)
                        if ig_username_match and ig_username_match.group(1):
                            meta["name"] = f"Instagram: @{ig_username_match.group(1)}"
                        if click_match:
                            meta["stats"] = f"{click_match.group(1)} messages sent"
                    elif site == "Geneanet":
                        # Geneanet has no og:/twitter: meta tags at all, so
                        # the generic extractor would come back empty -
                        # pull the display name, last-login date, most
                        # mentioned place and most frequent surnames out of
                        # the page's own markup instead. Most of the profile
                        # (contact info, family tree) is only visible to
                        # logged-in members, so this is necessarily partial.
                        meta = {}
                        name_match = re.search(r"<h1>([^&<]+?)&nbsp;\(", res.text)
                        if name_match:
                            meta["name"] = html.unescape(name_match.group(1)).strip()
                        last_conn_match = re.search(r"Derni\u00e8re connexion sur Geneanet\s*:\s*([^<]+)", res.text)
                        if last_conn_match:
                            meta["stats"] = f"Last login: {html.unescape(last_conn_match.group(1)).strip()}"
                        # Place links point at gw.geneanet.org; surname links
                        # share the same tc#/ts# classes but carry no href -
                        # that's what tells the two lists apart.
                        place_matches = re.findall(r'<a[^>]*class="[^"]*"[^>]*href="https://gw\.geneanet\.org/[^"]*"[^>]*>([^<]+)</a>', res.text)
                        if place_matches:
                            meta["location"] = html.unescape(place_matches[0]).strip()
                        surname_matches = re.findall(r'<a\s+target="_blank"\s+class="tc\d(?:\s+tw)?\s+ts\d">([^<]+)</a>', res.text)
                        if surname_matches:
                            meta["bio"] = "Noms fréquents: " + ", ".join(html.unescape(s).strip() for s in surname_matches[:8])
                    elif site == "Cash App":
                        # No og:/twitter: meta tags either - the profile
                        # (display name, verification, country) is in a
                        # `var profile = {...};` JS literal instead. There's
                        # no real photo, just an initial+color placeholder,
                        # so that's surfaced as text rather than as "avatar".
                        meta = {}
                        profile_match = re.search(r"var profile = (\{.*?\});", res.text, re.DOTALL)
                        if profile_match:
                            try:
                                data = json.loads(profile_match.group(1))
                            except Exception:
                                data = {}
                            if data.get("display_name"):
                                meta["name"] = data["display_name"]
                            verified = "Verified" if data.get("is_verified_account") else "Not verified"
                            meta["stats"] = " · ".join(filter(None, [data.get("formatted_cashtag"), verified, data.get("country_code")]))
                    else:
                        meta = extract_profile_meta(res.text)

                    print_profile_meta(meta)
                    if meta.get("avatar"):
                        avatars.append((site, meta["avatar"]))

            except Exception:
                continue

        if not found_any:
            console.failure("Profiles", f"No profiles found for '{self.username}'")

        if avatars:
            console.module_header("PROFILE PICTURES")
            for site, avatar_url in avatars:
                console.info(f"{site} Avatar", avatar_url)
            
        return github_found