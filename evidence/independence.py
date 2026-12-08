"""Which publishers are independent witnesses (docs/fact-checking.md, "Independence").

A Publisher row is a domain; an independent witness is an organization. science.nasa.gov and nasa.gov, un.org and
news.un.org, or european-union.europa.eu and ec.europa.eu are one witness each, so the witness key is the
registrable domain (the part an organization registers: `nasa.gov`, `bbc.co.uk`). Every Wikipedia edition is already
one publisher (`wikipedia.org`), so Wikipedia counts once however many articles are cited. Hosting platforms where
each subdomain is someone else (github.io, blogspot.com …) keep the full host.
"""

# Two-label public suffixes we see in citations (a full public-suffix list is overkill for a few hundred domains).
TWO_LABEL_SUFFIXES = {
    "co.uk", "ac.uk", "gov.uk", "org.uk", "nhs.uk", "com.au", "gov.au", "edu.au", "org.au", "net.au", "co.nz",
    "govt.nz", "ac.nz", "org.nz", "co.jp", "ac.jp", "go.jp", "or.jp", "com.br", "gov.br", "org.br", "co.za",
    "org.za", "ac.za", "gov.za", "com.cn", "gov.cn", "edu.cn", "gov.in", "ac.in", "nic.in", "co.in", "gov.sg",
    "edu.sg", "com.sg", "gouv.fr", "gob.mx", "com.mx", "gob.ar", "com.ar", "gov.il", "ac.il", "co.il", "go.kr",
    "ac.kr", "co.kr", "gov.tr", "edu.tr", "gov.ph", "edu.ph", "gov.pk", "edu.pk", "gov.ng", "gov.eg", "gov.ie",
    "gc.ca", "qc.ca", "gov.hk", "edu.hk", "gov.tw", "edu.tw", "ac.id", "go.id", "gov.my", "edu.my",
}
PLATFORMS = {"github.io", "blogspot.com", "wordpress.com", "substack.com", "medium.com", "tumblr.com", "wixsite.com", "weebly.com"}


def witness(domain: str, standing: str = "", state_of: str = "") -> str:
    """The independence key of a publisher's domain. Outlets of standing "state" are one witness per government
    (ADR 0054): VOA and RFE/RL are both "state:US", however many of their pages are cited."""
    if standing == "state" and state_of:
        return f"state:{state_of.upper()}"
    domain = (domain or "").lower().strip(".")
    if domain == "wikipedia.org" or domain.endswith(".wikipedia.org"):
        return "wikipedia.org"
    labels = domain.split(".")
    if len(labels) <= 2:
        return domain
    last2 = ".".join(labels[-2:])
    if last2 in PLATFORMS:
        return ".".join(labels[-3:])
    if last2 in TWO_LABEL_SUFFIXES:
        return ".".join(labels[-3:])
    return last2


def is_wikipedia(domain: str) -> bool:
    return witness(domain) == "wikipedia.org"


# Standings whose witness may be the one an entry rests on besides Wikipedia (ADR 0054). "" is a publisher not yet
# rated: it keeps the weight it had before standings existed. Every news outlet is rated when it is opened.
STANDS_ALONE = {"", "independent"}


def stands_alone(domain: str, standing: str = "") -> bool:
    """Wikipedia, an independent publisher, or one not yet rated."""
    return is_wikipedia(domain) or (standing or "") in STANDS_ALONE


def counts(standing: str = "") -> bool:
    """Whether a publisher's evidence counts at all: not for an unreliable one."""
    return (standing or "") != "unreliable"
