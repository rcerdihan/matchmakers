"""IP-based limits for authentication forms (NFR-11)."""
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address

limiter = Limiter(key_func=get_remote_address, default_limits=[])
reset_limit = limiter.shared_limit("5 per 10 minutes", scope="password-reset",
                                   methods=["POST"])
