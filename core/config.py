import ipaddress
import re

import phonenumbers

# Liste des domaines reconnus comme étant gérés par ProtonMail
PROTON_DOMAINS = [
    "proton.me",
    "protonmail.com",
    "pm.me",
    "protonmail.ch",
    "passmail.net"
]

def is_valid_email(target):
    """
    Vérifie si la cible fournie est une adresse email (True) ou un pseudo (False).
    """
    return re.match(r"[^@]+@[^@]+\.[^@]+", target) is not None

def is_valid_phone(target):
    """
    Vérifie si la cible fournie est un numéro de téléphone (True) plutôt qu'un
    email/pseudo. Un numéro sans '+' est interprété par défaut en France.
    """
    candidate = target.strip()
    if not re.match(r"^\+?[\d\s\-\.\(\)]{6,}$", candidate):
        return False
    try:
        region = None if candidate.startswith("+") else "FR"
        parsed = phonenumbers.parse(candidate, region)
        return phonenumbers.is_valid_number(parsed)
    except phonenumbers.NumberParseException:
        return False

def is_valid_ip(target):
    """Vérifie si la cible est une adresse IPv4 ou IPv6."""
    try:
        ipaddress.ip_address(target.strip())
        return True
    except ValueError:
        return False

_DOMAIN_RE = re.compile(
    r"^(?!-)[A-Za-z0-9-]{1,63}(?<!-)(\.(?!-)[A-Za-z0-9-]{1,63}(?<!-))*\.[A-Za-z]{2,63}$"
)

def is_valid_domain(target):
    """
    Vérifie si la cible ressemble à un nom de domaine (ex: example.com) -
    au moins deux labels, un TLD alphabétique, et pas déjà une IP (sinon
    is_valid_ip l'aurait reconnue en premier).
    """
    candidate = target.strip().rstrip(".")
    if not candidate or is_valid_ip(candidate):
        return False
    return bool(_DOMAIN_RE.match(candidate))

def detect_target_type(target):
    """
    Détecte le type probable de la cible : email, phone, ip, domain, ou
    username par défaut (si rien d'autre ne correspond). Utilisé pour
    pré-remplir le sélecteur de type côté UI - l'utilisateur peut toujours
    le corriger manuellement si la détection se trompe.
    """
    candidate = (target or "").strip()
    if not candidate:
        return "unknown"
    if is_valid_email(candidate):
        return "email"
    if is_valid_phone(candidate):
        return "phone"
    if is_valid_ip(candidate):
        return "ip"
    if is_valid_domain(candidate):
        return "domain"
    return "username"