"""Page-type classifier and per-page visit limits."""

# ---------------------------------------------------------------------------
# Page classifier
# ---------------------------------------------------------------------------

def classify_page(url: str) -> str:
    if "signin.php" in url or "/user/login" in url:        return "login"
    if "verify_condition.php" in url:                      return "verify_condition"
    if "verify.php" in url:                                 return "verify"
    if "/queue" in url:                                     return "queue"
    if "zones.php" in url:                                  return "zones"
    if "fixed.php" in url:                                  return "fixed"
    if "paymentall.php" in url:                             return "payment"
    if "enroll.php" in url:                                 return "enroll"
    if "error.php" in url:                                  return "error"
    if "/performance/" in url or "/concert/" in url:        return "event"
    if "index.html" in url or url.rstrip("/").endswith((".com", ".com/")):
        return "home"
    return "unknown"


# Max visits per page type before triggering manual takeover
MAX_VISITS: dict[str, int] = {
    "login":            2,
    "verify_condition": 2,
    "verify":           3,
    "queue":            1,
    "zones":            3,
    "fixed":            5,
    "enroll":           2,
    "payment":          1,
    "error":            2,
    "home":             2,
    "event":            3,
    "unknown":          1,
}
